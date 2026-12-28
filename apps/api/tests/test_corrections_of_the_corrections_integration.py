"""What a second independent read found in the corrections of A4 themselves (T-105 to T-109)."""

from typing import Any

import pytest
from sqlalchemy import select, text

from app.core.config import get_settings
from app.db.models.purchase_ending import LatePaymentRecord
from app.db.models.recovery import RecoveryAction, RecoveryCase
from app.services import purchase_ending_service
from app.services.purchase_ending_effects import withdraw_reported_recoveries
from app.services.recovery_stop_service import activate_recovery_stop
from app.services.shop_side_jobs import ShopSideJobs
from tests.test_collect_guard_integration import ready as open_case
from tests.test_ended_and_held_recoveries_integration import case_of, close_links, tell
from tests.test_exceptions_and_endings_integration import dispute
from tests.test_order_registration_integration import Orders, orders, register
from tests.test_original_order_recovery_integration import World, ready, world
from tests.test_purchase_recovery_integration import AMOUNT, Shop, at, run_intake, shop

__all__ = ["orders", "ready", "shop", "world"]


@pytest.mark.asyncio
@pytest.mark.parametrize("arrived", [True, False])
@pytest.mark.parametrize(
    ("status", "more", "reason"),
    [
        ("cancelled", {}, "purchase_ended"),
        ("amount_changed", {"amount_minor": AMOUNT - 100, "currency": "INR"}, "amount_changed"),
    ],
)
async def test_the_shop_hears_the_new_word_when_it_reports_after_our_result(
    ready: World, arrived: bool, status: str, more: dict[str, Any], reason: str
) -> None:
    await ready.open(5)
    await ready.shop.webhook("b", "captured", 6)
    await ready.look(7)
    await ready.settle(8)
    async with ready.shop.sessions.begin() as session:
        # The fixture gives it the real time, which is the future here: receipts then change.
        await session.execute(
            text(
                "UPDATE recovery_investigation_sessions AS i "
                "SET started_at = c.opened_at, completed_at = c.opened_at FROM recovery_cases AS c "
                "WHERE c.id = i.recovery_case_id AND c.id = :id"
            ),
            {"id": await ready.case_id()},
        )
    if not arrived:
        ready.server.mode = "wrong"
    for minute in (9, 10, 20, 31):
        await ready.result(minute)
    before, ready.server.mode = len(ready.server.messages), "confirm"
    assert before and ready.server.messages[-1]["result"] == "recovered"
    await tell(ready.shop, status, 32, purchase_number="A-1042", **more)
    for minute in (33, 60, 600, 3000):
        await ready.result(minute)
    said = [(item["result"], item["reason"]) for item in ready.server.messages[before:]]
    assert said == [("needs_attention", reason)], "once, and not again"


@pytest.mark.asyncio
@pytest.mark.parametrize("found", [True, False])
async def test_a_link_without_an_answer_is_searched_before_the_paid_case_closes(
    ready: World, found: bool
) -> None:
    await ready.open(60)
    await ready.look(64)
    links = ready.shop.links
    links.lose_next_create_answer = True
    await ready.intake(250, original_order=None, only_orders_of=None)
    await ready.execute(250.5)
    assert len(links.links) == 1
    if not found:
        links.links.clear()  # Razorpay never made it, or never shows it.
    await ready.shop.webhook("b", "captured", 251)
    await ready.report("b", 251.5)
    await ready.settle(252)
    assert (await ready.shop.case(await ready.case_id())).status != "recovered"
    for minute in (253, 254, 258, 270):
        await close_links(ready.shop, minute)
        await ready.settle(minute)
    assert [item["status"] for item in links.links.values()] == ["cancelled"] * found
    case = await ready.shop.case(await ready.case_id())
    # The payment does not wait a day for a link that no search shows.
    assert (case.status, case.close_reason) == ("recovered", "original_order_recovered")
    async with ready.shop.sessions() as session:
        states = await session.scalars(
            select(RecoveryAction.status).where(
                RecoveryAction.recovery_case_id == case.id,
                RecoveryAction.action_type == "create_payment_link",
            )
        )
        assert set(states) == {"succeeded" if found else "cancelled"}


@pytest.mark.asyncio
async def test_each_new_amount_allows_one_more_case_also_the_first_amount_again(
    shop: Shop, orders: Orders
) -> None:
    await register(shop, orders.create(shop.order_id), 0)
    await orders.check(0.5)
    await shop.webhook("a", "failed", 1)
    await shop.allow_contact(1)
    await run_intake(shop, 3)
    amounts, start = [AMOUNT], 4
    for sequence, (name, amount) in enumerate(
        [("b", AMOUNT - 100), ("c", AMOUNT), ("d", AMOUNT - 200)], 1
    ):
        order_id = f"order_{name}" + shop.order_id[-20:]
        await tell(
            shop, "amount_changed", start, sequence=sequence, amount_minor=amount, currency="INR"
        )
        created = orders.create(order_id, amount=amount, amount_due=amount)
        await register(shop, created, start + 1, amount=amount)
        await orders.check(start + 1.5)
        await shop.webhook(name, "failed", start + 2, order_id=order_id, extra={"amount": amount})
        await withdraw_reported_recoveries(shop.sessions, now=at(start + 3))
        await close_links(shop, start + 4)
        for minute in (start + 40, start + 44, start + 60):
            await run_intake(shop, minute)
        amounts.append(amount)
        newest = await case_of(shop, name)
        assert newest is not None and newest.amount_minor == amount
        async with shop.sessions() as session:
            cases = list(
                await session.scalars(
                    select(RecoveryCase)
                    .where(RecoveryCase.purchase_id == newest.purchase_id)
                    .order_by(RecoveryCase.opened_at)
                )
            )
        assert [item.amount_minor for item in cases] == amounts
        assert [item.closed_at is None for item in cases] == [False] * (len(cases) - 1) + [True]
        start += 100


@pytest.mark.asyncio
async def test_a_dispute_reaches_a_person_under_an_emergency_stop(shop: Shop) -> None:
    case_id = await open_case(shop)
    await dispute(shop)
    async with shop.sessions.begin() as session:
        await activate_recovery_stop(
            session,
            account_id=shop.account_id,
            reason="a test of the stop",
            activated_by="asha",
            activated_at=at(1.5),
        )
    await shop.replan(case_id, 2)
    assert (await shop.case(case_id)).status == "escalated"


@pytest.mark.asyncio
async def test_a_purchase_that_cannot_be_read_does_not_hide_the_ones_behind_it(
    shop: Shop, orders: Orders, monkeypatch: pytest.MonkeyPatch
) -> None:
    await register(shop, orders.create(shop.order_id), 0)
    await orders.check(0.5)
    await shop.webhook("a", "captured", 1)
    await tell(shop, "cancelled", 2)
    second = f"order_2{shop.order_id[-20:]}"
    await register(shop, orders.create(second), 2, purchase="!first")
    await orders.check(2.5)
    await shop.webhook("b", "captured", 3, order_id=second)
    await tell(shop, "cancelled", 4, purchase_number="!first")
    real = purchase_ending_service.load_payments

    async def broken(session: Any, key: Any) -> Any:
        if key.purchase_number == "!first":
            await session.execute(text("SELECT 1 / 0"))
        return await real(session, key)

    monkeypatch.setattr(purchase_ending_service, "load_payments", broken)
    counts = await ShopSideJobs(shop.sessions, get_settings(), lambda: at(5)).run()
    assert counts["late_payments_unread"] == 1
    async with shop.sessions() as session:
        stored = await session.scalars(
            select(LatePaymentRecord.payment_id).where(
                LatePaymentRecord.account_id == shop.account_id
            )
        )
        assert list(stored) == [shop.payment_id("a")]
