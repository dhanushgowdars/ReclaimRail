"""Amount A, then B, then A again, and nobody tried to pay B (T-107).

The real services against PostgreSQL. Razorpay is a stand-in in memory.
"""

import asyncio
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import select, update

from app.db.models.purchase_ending import PurchaseStatusReport
from app.db.models.recovery import RecoveryAction, RecoveryCase
from app.services.purchase_ending_effects import withdraw_reported_recoveries
from app.services.recovery_action_batch import run_recovery_action_batch
from app.services.recovery_limits import load_purchase_recovery_limits
from tests.test_customer_message_integration import say
from tests.test_ended_and_held_recoveries_integration import (
    allow,
    close_links,
    send_messages,
    tell,
    with_open_link,
)
from tests.test_exceptions_and_endings_integration import told_body
from tests.test_order_registration_integration import Orders, orders, register
from tests.test_purchase_recovery_integration import AMOUNT, START, Shop, at, run_intake, shop
from tests.test_safe_core_integration import ledger
from tests.test_shop_runtime_integration import Runtime, runtime

__all__ = ["orders", "runtime", "shop"]
A: dict[str, Any] = {"amount_minor": AMOUNT, "currency": "INR"}
B: dict[str, Any] = {"amount_minor": AMOUNT - 100, "currency": "INR"}


async def cases(shop: Shop) -> list[RecoveryCase]:
    attempt = await shop.attempt("a")
    async with shop.sessions() as session:
        return list(
            await session.scalars(
                select(RecoveryCase)
                .where(RecoveryCase.purchase_id == attempt.purchase_id)
                .order_by(RecoveryCase.opened_at)
            )
        )


async def ended_by_another_amount(shop: Shop, orders: Orders, *, consent: bool = True) -> None:
    """Payment A fails and is recovered with a link. Then the shop says B, and the case ends."""
    if consent:
        await with_open_link(shop, orders)
    else:
        await register(shop, orders.create(shop.order_id), 0)
        await orders.check(0.5)
        await shop.webhook("a", "failed", 1)
        await run_intake(shop, 3)
    await tell(shop, "amount_changed", 4, **B)
    second = orders.create(
        f"order_b{shop.order_id[-20:]}", amount=AMOUNT - 100, amount_due=AMOUNT - 100
    )
    await register(shop, second, 5, amount=AMOUNT - 100)
    await orders.check(5.5)
    await withdraw_reported_recoveries(shop.sessions, now=at(6))
    await close_links(shop, 7)
    (case,) = await cases(shop)
    assert (case.status, case.close_reason) == ("cancelled", "purchase_amount_changed_by_shop")
    assert {link["status"] for link in shop.links.links.values()} <= {"cancelled"}
    shop.links.calls.clear()


async def rounds(shop: Shop, *minutes: float) -> None:
    for minute in minutes:
        await withdraw_reported_recoveries(shop.sessions, now=at(minute))
        await close_links(shop, minute)
        async with shop.sessions.begin() as session:
            # PostgreSQL stamps changes with the real clock.
            await session.execute(
                update(RecoveryCase)
                .where(RecoveryCase.id.in_([case.id for case in await cases(shop)]))
                .values(updated_at=at(minute - 2))
            )
        await run_intake(shop, minute)


# --- What now works. ----------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("order", ["the first order", "a new order"])
async def test_the_shop_names_the_first_amount_again_and_the_next_failure_is_recovered(
    shop: Shop, orders: Orders, order: str
) -> None:
    await ended_by_another_amount(shop, orders)
    await tell(shop, "amount_changed", 100, sequence=2, **A)
    order_id = shop.order_id
    if order == "a new order":
        order_id = orders.create(f"order_c{shop.order_id[-20:]}")
        await register(shop, order_id, 101)
        await orders.check(101.5)
    await shop.webhook("c", "failed", 102, order_id=order_id)
    await rounds(shop, 142, 146)
    first, second = await cases(shop)
    assert second.payment_attempt_id == (await shop.attempt("c")).id
    assert (second.amount_minor, second.status) == (AMOUNT, "ready")
    assert first.status == "cancelled"
    # The shop says A once more. Without a new failure nothing opens, and never a third.
    for sequence, minute in ((3, 150), (4, 200), (5, 250)):
        await tell(shop, "amount_changed", minute, sequence=sequence, **A)
        await rounds(shop, minute + 40)
    assert [case.id for case in await cases(shop)] == [first.id, second.id]


# --- What still opens nothing. ------------------------------------------------------------------

NOTHING_NEW: dict[str, list[dict[str, Any]]] = {
    "no newer report": [],
    "the newest report names B": [
        {"minute": 50, "sequence": 2, **A},
        {"minute": 60, "sequence": 3, **B},
    ],
    "the report with the highest number names B, and A came later": [
        {"minute": 50, "sequence": 3, **B},
        {"minute": 60, "sequence": 2, **A},
    ],
    "another currency": [{"minute": 50, "sequence": 2, **A, "currency": "USD"}],
    "two amounts with one number": [
        {"minute": 50, "sequence": 2, **A},
        {"minute": 51, "sequence": 2, **B},
    ],
    "it came before the last case was opened": [{"minute": 2.5, "sequence": 2, **A}],
    "the payment failed before the report": [{"minute": 102.5, "sequence": 2, **A}],
    "the report of another shop": [
        {"minute": 50, "sequence": 2, **A, "account_id": "acc_of_somebody_else"}
    ],
    "a report about another purchase": [
        {"minute": 50, "sequence": 2, **A, "purchase_number": "P-another"}
    ],
}


@pytest.mark.asyncio
@pytest.mark.parametrize("told", NOTHING_NEW.values(), ids=NOTHING_NEW.keys())
async def test_a_failure_of_the_first_amount_opens_nothing_without_the_word_of_the_shop(
    shop: Shop, orders: Orders, told: list[dict[str, Any]]
) -> None:
    await ended_by_another_amount(shop, orders)
    for item in told:
        said = dict(item)
        await tell(shop, "amount_changed", said.pop("minute"), **said)
    await shop.webhook("c", "failed", 102)
    await rounds(shop, 142, 146, 190)
    assert len(await cases(shop)) == 1
    # The same purchase and one good report before the failure: now it opens.
    await tell(shop, "amount_changed", 200, sequence=9, **A)
    await shop.webhook("d", "failed", 201)
    await rounds(shop, 241)
    assert [case.amount_minor for case in await cases(shop)] == [AMOUNT, AMOUNT]


@pytest.mark.asyncio
@pytest.mark.parametrize("over", ["cancelled", "expired", "paid", "too many reports"])
async def test_a_purchase_that_is_over_opens_nothing_although_the_shop_names_the_amount(
    shop: Shop, orders: Orders, over: str
) -> None:
    await ended_by_another_amount(shop, orders)
    await tell(shop, "amount_changed", 50, sequence=2, **A)
    if over == "paid":
        await shop.webhook("p", "captured", 60)
    elif over == "too many reports":
        for sequence in range(3, 51):
            await tell(shop, "amount_changed", 60, sequence=sequence, **A)
    else:
        # The end has a lower number than the amount. It counts all the same.
        await tell(shop, over, 60, sequence=1)
    await shop.webhook("c", "failed", 102)
    await rounds(shop, 142, 146, 190)
    assert len(await cases(shop)) == 1


@pytest.mark.asyncio
async def test_only_a_report_with_a_checked_signature_opens_a_case(
    runtime: Runtime, orders: Orders
) -> None:
    shop = runtime.shop
    await ended_by_another_amount(shop, orders)
    body = told_body(shop, 2, "amount_changed", **A)
    path = "/merchant/purchase-status"
    assert (await runtime.signed(path, body, secret="w" * 40)).status_code == 401
    assert (await runtime.web.post(path, content=body)).status_code in {401, 422}
    async with shop.sessions() as session:
        stored = await session.scalars(
            select(PurchaseStatusReport.sequence).where(
                PurchaseStatusReport.account_id == shop.account_id
            )
        )
        assert list(stored) == [1]
    await shop.webhook("c", "failed", 102)
    await rounds(shop, 142)
    assert len(await cases(shop)) == 1

    assert (await runtime.signed(path, body)).status_code == 202
    # The route stamps the real time, so the next payment has to fail after it.
    now = (datetime.now(UTC) - START).total_seconds() / 60
    await shop.webhook("d", "failed", now + 1)
    await rounds(shop, now + 41)
    assert len(await cases(shop)) == 2


# --- What the second case takes over from the first. --------------------------------------------


async def second_case(shop: Shop, *more: float) -> RecoveryCase:
    await tell(shop, "amount_changed", 100, sequence=2, **A)
    await shop.webhook("c", "failed", 102)
    await rounds(shop, 142, *more)
    _, second = await cases(shop)
    return second


@pytest.mark.asyncio
async def test_the_attempts_of_the_first_case_count(shop: Shop, orders: Orders) -> None:
    await ended_by_another_amount(shop, orders)
    (first,) = await cases(shop)
    async with shop.sessions.begin() as session:
        (await session.get_one(RecoveryCase, first.id)).recovery_attempt_count = 3
    second = await second_case(shop)
    assert (second.status, second.recovery_attempt_count) == ("escalated", 0)
    await run_recovery_action_batch(
        shop.sessions, provider=shop.links.provider, reference_time=at(150)
    )
    assert shop.links.calls == []


@pytest.mark.asyncio
async def test_the_messages_and_the_last_contact_of_the_first_case_count(
    shop: Shop, orders: Orders
) -> None:
    await ended_by_another_amount(shop, orders)
    (first,) = await cases(shop)
    async with shop.sessions.begin() as session:
        for action in await session.scalars(
            select(RecoveryAction).where(
                RecoveryAction.recovery_case_id == first.id,
                RecoveryAction.action_type.in_(["offer_alternate_method", "send_recovery_message"]),
            )
        ):
            action.status, action.delivery_started_at = "succeeded", at(3.5)
        (await session.get_one(RecoveryCase, first.id)).last_customer_contact_at = at(3.5)
    # Another agent of the shop used the rest: two together, and neither alone.
    await allow(shop, 4, 1)
    second = await second_case(shop)
    async with shop.sessions() as session:
        limits = await load_purchase_recovery_limits(
            session, purchase_id=second.purchase_id, account_id=shop.account_id
        )
    assert limits.customer_message_count == 2
    assert limits.last_customer_contact_at is not None
    await nobody_is_contacted(shop, second)
    assert shop.links.calls == []


async def nobody_is_contacted(shop: Shop, case: RecoveryCase) -> None:
    for minute in (150, 200, 24 * 60 + 200):
        await rounds(shop, minute)
        await run_recovery_action_batch(
            shop.sessions, provider=shop.links.provider, reference_time=at(minute)
        )
        await send_messages(shop, minute)
    async with shop.sessions() as session:
        started = await session.scalars(
            select(RecoveryAction.id).where(
                RecoveryAction.recovery_case_id == case.id,
                RecoveryAction.delivery_started_at.is_not(None),
            )
        )
        assert list(started) == []
    assert (await shop.case(case.id)).last_customer_contact_at is None


@pytest.mark.asyncio
async def test_a_stop_of_the_customer_counts_for_the_second_case(
    shop: Shop, orders: Orders
) -> None:
    await ended_by_another_amount(shop, orders)
    assert (await say(shop, "Please stop messaging me", 20)).contact_stopped
    second = await second_case(shop)
    await nobody_is_contacted(shop, second)
    assert shop.links.calls == []


@pytest.mark.asyncio
async def test_a_missing_permission_is_missing_for_the_second_case(
    shop: Shop, orders: Orders
) -> None:
    await ended_by_another_amount(shop, orders, consent=False)
    second = await second_case(shop)
    assert (second.status, second.customer_contact_allowed) == ("waiting", False)
    await nobody_is_contacted(shop, second)
    assert shop.links.calls == []


@pytest.mark.asyncio
async def test_two_workers_open_one_case_and_the_purchase_is_credited_once(
    shop: Shop, orders: Orders
) -> None:
    await ended_by_another_amount(shop, orders)
    await tell(shop, "amount_changed", 100, sequence=2, **A)
    await shop.webhook("c", "failed", 102)
    await shop.webhook("d", "failed", 103)
    await asyncio.gather(*(run_intake(shop, 143) for _ in range(4)))
    first, second = await cases(shop)
    assert (first.closed_at is None, second.closed_at is None) == (False, True)

    await rounds(shop, 146)
    await run_recovery_action_batch(
        shop.sessions, provider=shop.links.provider, reference_time=at(147)
    )
    assert shop.links.calls.count("create") == 1
    link_id = (await shop.case(second.id)).active_payment_link_id
    assert link_id is not None
    link = shop.links.links[link_id]
    assert link["amount"] == AMOUNT
    link |= {
        "status": "paid",
        "amount_paid": AMOUNT,
        "payments": [{"payment_id": shop.payment_id("link"), "status": "captured"}],
    }
    await shop.webhook(
        "link", "captured", 150, order_id=f"order_link{shop.order_id[-20:]}",
        extra={"notes": {"recovery_action_id": link["reference_id"]}},
    )  # fmt: skip
    async with shop.sessions() as session:
        action_id = await session.scalar(
            select(RecoveryAction.id).where(
                RecoveryAction.recovery_case_id == second.id,
                RecoveryAction.action_type == "create_payment_link",
            )
        )
    assert action_id is not None
    for minute in (151, 152):
        assert await shop.reconcile(second.id, action_id, minute) == "recovered"
    await tell(shop, "amount_changed", 160, sequence=3, **A)
    await shop.webhook("e", "failed", 161)
    await rounds(shop, 201)
    assert [case.status for case in await cases(shop)] == ["cancelled", "recovered"]
    assert await ledger(shop) == {"recovered": AMOUNT}
