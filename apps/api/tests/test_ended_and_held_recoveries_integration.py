"""What an independent review of A4 found, on the real records: a step that is already running when
the shop, the customer or another agent says something."""

from datetime import datetime
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, update

from app.db.models.guard_query import GuardQuery
from app.db.models.payment_promise import PaymentPromiseRecord
from app.db.models.purchase_ending import PurchaseStatusReport
from app.db.models.recovery import RecoveryAction, RecoveryCase
from app.domain.recovery.original_order import PageAnswer
from app.services.order_registration_service import judge_again_with_new_amount
from app.services.purchase_ending_effects import withdraw_reported_recoveries
from app.services.purchase_ending_service import PurchaseKey
from app.services.recovery_action_batch import run_recovery_action_batch
from app.services.recovery_compensation_batch import run_recovery_compensation_batch
from app.services.recovery_invariant_monitor import find_invariant_violations
from app.services.recovery_message_batch import run_recovery_message_batch
from tests.test_collect_guard_integration import ready as open_case
from tests.test_customer_message_integration import say
from tests.test_exceptions_and_endings_integration import dispute
from tests.test_order_registration_integration import Orders, number, orders, register, report
from tests.test_original_order_recovery_integration import World, ready, world
from tests.test_purchase_recovery_integration import AMOUNT, KEY, Shop, at, run_intake, shop

__all__ = ["orders", "ready", "shop", "world"]
DAYS = 24 * 60


async def tell(shop: Shop, status: str, minute: float, sequence: int = 1, **more: Any) -> None:
    async with shop.sessions.begin() as session:
        session.add(
            PurchaseStatusReport(
                **{
                    "account_id": shop.account_id,
                    "purchase_number": number(shop),
                    "event_id": uuid4(),
                    "sequence": sequence,
                    "status": status,
                    "occurred_at": at(minute),
                    "received_at": at(minute),
                    "contradicts": False,
                }
                | more
            )
        )


async def name_a_day(shop: Shop, minute: float, state: str) -> None:
    """The customer wrote "tomorrow". A person has confirmed the day, or still has to look."""
    message_id = (await say(shop, "I will pay tomorrow", minute)).message_id
    confirmed, end = state == "waiting", at(DAYS)
    purchase = await shop.purchase()
    async with shop.sessions.begin() as session:
        session.add(
            PaymentPromiseRecord(
                promise_id=uuid4(),
                account_id=shop.account_id,
                purchase_id=purchase.joined_into_id or purchase.id,
                message_id=message_id,
                state=state,
                reason="a_person_confirmed_the_day" if confirmed else "fewer_than_three_readings",
                sent_at=at(minute),
                created_at=at(minute),
                updated_at=at(minute),
                day=end.date(),
                due_at=end if confirmed else None,
                next_look_at=end if confirmed else None,
                looks=0,
                decided_by="asha" if confirmed else None,
                accepted_at=at(minute) if confirmed else None,
                call_ids=[],
                rules_version="test",
                version=1,
            )
        )


async def allow(shop: Shop, minute: float, count: int, action: str = "send_reminder") -> None:
    root = (await shop.purchase()).id
    async with shop.sessions.begin() as session:
        session.add(
            GuardQuery(
                record_id=uuid4(),
                account_id=shop.account_id,
                agent="voice",
                asked_order_id=shop.order_id,
                intended_action=action,
                channel=None if action == "charge" else "sms",
                verdict="allow",
                reason="nothing_known_against_it",
                details=[],
                truth_version=1,
                evidence_digest="0" * 64,
                answered_at=at(minute),
                valid_until=at(minute + 2),
                route_order_id=shop.order_id,
                purchase_id=root,
                allow_number=count,
                rules_version="collect-guard-v2",
                visibility="known_orders_only",
            )
        )


async def send_messages(shop: Shop, minute: float) -> None:
    """No provider is given: a message that reached one would fail this test."""
    await run_recovery_message_batch(
        shop.sessions,
        customer_provider=cast(Any, None),
        notification_provider=cast(Any, None),
        payment_providers=cast(Any, None),
        reference_time=at(minute),
        batch_size=100,
        contact_key=KEY,
    )


async def close_links(shop: Shop, minute: float) -> None:
    await run_recovery_compensation_batch(
        shop.sessions, provider=shop.links.provider, reference_time=at(minute)
    )


async def case_of(shop: Shop, name: str = "a") -> RecoveryCase | None:
    attempt = await shop.attempt(name)
    async with shop.sessions() as session:
        found: RecoveryCase | None = await session.scalar(
            select(RecoveryCase).where(RecoveryCase.payment_attempt_id == attempt.id)
        )
        return found


async def with_open_link(shop: Shop, orders: Orders) -> UUID:
    await register(shop, orders.create(shop.order_id), 0)
    await orders.check(0.5)
    await shop.webhook("a", "failed", 1)
    await shop.allow_contact(1)
    await run_intake(shop, 3)
    await run_recovery_action_batch(
        shop.sessions, provider=shop.links.provider, reference_time=at(3)
    )
    case = await case_of(shop)
    assert case is not None and case.active_payment_link_id is not None
    return case.id


# --- A day that the customer named ---------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["needs_person", "waiting"])
async def test_the_shop_is_not_asked_to_write_before_the_named_day(
    world: World, state: str
) -> None:
    await world.intake(2)
    await world.execute(3)
    await name_a_day(world.shop, 3.2, state)
    await world.deliver(4)
    assert world.server.messages == []


@pytest.mark.asyncio
async def test_a_customer_who_comes_before_the_named_day_may_pay(ready: World) -> None:
    await name_a_day(ready.shop, 4.5, "waiting")
    page = await ready.open(5)
    assert page.answer is PageAnswer.OPEN


# --- A link that is open when the recovery ends --------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("first", ["message", "withdrawal"])
@pytest.mark.parametrize("end", ["cancelled", "paid"])
async def test_no_order_of_the_workers_leaves_a_link_open(
    shop: Shop, orders: Orders, first: str, end: str
) -> None:
    case_id = await with_open_link(shop, orders)
    if end == "paid":
        await shop.webhook("b", "captured", 3.5)
    else:
        await tell(shop, end, 3.5)
    if first == "message":
        await send_messages(shop, 4)
        async with shop.sessions() as session:
            found = await find_invariant_violations(session, checked_at=at(5))
        assert case_id not in {item.subject_id for item in found}
    await withdraw_reported_recoveries(shop.sessions, now=at(5))
    await close_links(shop, 6)
    case = await shop.case(case_id)
    assert (case.status, case.active_payment_link_id) == ("cancelled", None)
    assert {link["status"] for link in shop.links.links.values()} == {"cancelled"}
    if end == "cancelled":
        assert case.close_reason == "purchase_ended_by_shop"


# --- What the shop hears --------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "amount", "reason"),
    [
        ("cancelled", {}, "purchase_ended"),
        ("amount_changed", {"amount_minor": AMOUNT - 100, "currency": "INR"}, "amount_changed"),
    ],
)
@pytest.mark.parametrize("paid_first", [True, False])
async def test_the_shop_never_hears_recovered_for_what_it_ended_or_changed(
    ready: World, status: str, amount: dict[str, Any], reason: str, paid_first: bool
) -> None:
    await ready.open(5)
    await tell(ready.shop, status, 6, purchase_number="A-1042", **amount)
    if not paid_first:
        await ready.look(7)
    await ready.shop.webhook("b", "captured", 5.5 if paid_first else 6.5)
    await ready.look(7.5)
    await ready.settle(8)
    await ready.result(9)
    said = ready.server.messages[-1]
    assert (said["type"], said["result"], said["reason"]) == (
        "purchase.result",
        "needs_attention",
        reason,
    )


# --- A person must hear of it although the case waits ---------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("held", ["day", "amount", "agent"])
async def test_a_dispute_reaches_a_person_while_the_case_is_held_back(
    shop: Shop, orders: Orders, held: str
) -> None:
    await register(shop, orders.create(shop.order_id), 0)
    await orders.check(0.5)
    case_id = await open_case(shop)
    await dispute(shop)
    if held == "day":
        await name_a_day(shop, 1.5, "waiting")
    elif held == "amount":
        await tell(shop, "amount_changed", 1.5, amount_minor=AMOUNT - 100, currency="INR")
    else:
        await allow(shop, 1.5, 1)
    await shop.replan(case_id, 2)
    assert (await shop.case(case_id)).status == "escalated"
    await withdraw_reported_recoveries(shop.sessions, now=at(4 * DAYS))
    assert (await shop.case(case_id)).status == "escalated"


@pytest.mark.asyncio
async def test_a_charge_of_another_agent_without_an_answer_goes_to_a_person_after_a_day(
    shop: Shop,
) -> None:
    case_id = await open_case(shop)
    await allow(shop, 1, 1, "charge")
    await shop.replan(case_id, 10)
    assert (await shop.case(case_id)).status == "waiting"
    await shop.replan(case_id, DAYS + 10)
    assert (await shop.case(case_id)).status == "escalated"


# --- Messages of other agents ---------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("own_route", ["order", "link"])
async def test_a_case_ends_when_other_agents_used_up_the_messages(
    world: World, own_route: str
) -> None:
    await allow(world.shop, 1, 1)
    await allow(world.shop, 301, 2)
    other = {} if own_route == "order" else {"original_order": None, "only_orders_of": None}
    for minute in (600, 616, 632):
        await world.intake(minute, **other)
    case = await case_of(world.shop)
    assert case is not None
    assert (case.status, case.close_reason) == ("cancelled", "bounded_plan_stop")
    async with world.shop.sessions() as session:
        assert not await session.scalar(
            select(func.count())
            .select_from(RecoveryAction)
            .where(RecoveryAction.recovery_case_id == case.id, RecoveryAction.status == "succeeded")
        )


# --- A new amount ---------------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("report_first", [True, False])
async def test_the_order_with_the_new_amount_is_accepted_in_both_orders(
    shop: Shop, orders: Orders, report_first: bool
) -> None:
    amount, second = AMOUNT - 100, "order_2" + shop.order_id[-20:]
    new: dict[str, Any] = {"amount_minor": amount, "currency": "INR"}
    await register(shop, orders.create(shop.order_id), 0)
    await orders.check(0.5)
    if report_first:
        await tell(shop, "amount_changed", 0.8, **new)
    await register(shop, orders.create(second, amount=amount, amount_due=amount), 1, amount=amount)
    await orders.check(1.5)
    if not report_first:
        assert (await report(shop, second)).status == "refused"
        async with shop.sessions.begin() as session:
            session.add(
                PurchaseStatusReport(
                    account_id=shop.account_id,
                    purchase_number=number(shop),
                    event_id=uuid4(),
                    sequence=1,
                    status="amount_changed",
                    occurred_at=at(1.8),
                    received_at=at(1.8),
                    contradicts=False,
                    **new,
                )
            )
            await session.flush()
            key = PurchaseKey(shop.account_id, number(shop))
            assert (
                await judge_again_with_new_amount(
                    session, key, amount_minor=1, currency="INR", now=at(1.8)
                ),
                await judge_again_with_new_amount(session, key, **new, now=at(1.8)),
                await judge_again_with_new_amount(session, key, **new, now=at(1.8)),
            ) == (0, 1, 0)
        await orders.check(2)
    assert (await report(shop, second)).status == "verified"


@pytest.mark.asyncio
async def test_a_failure_on_the_order_with_the_new_amount_is_recovered(
    shop: Shop, orders: Orders
) -> None:
    amount, second = AMOUNT - 100, "order_2" + shop.order_id[-20:]
    await register(shop, orders.create(shop.order_id), 0)
    await orders.check(0.5)
    await shop.webhook("a", "failed", 1)
    await shop.allow_contact(1)
    await run_intake(shop, 3)
    await tell(shop, "amount_changed", 4, amount_minor=amount, currency="INR")
    # Without a new order the old case only waits.
    await withdraw_reported_recoveries(shop.sessions, now=at(4.5))
    old = await case_of(shop)
    assert old is not None and old.link_withdrawal_reason is None
    await register(shop, orders.create(second, amount=amount, amount_due=amount), 5, amount=amount)
    await orders.check(5.5)
    await shop.webhook("b", "failed", 6, order_id=second, extra={"amount": amount})
    await withdraw_reported_recoveries(shop.sessions, now=at(7))
    await close_links(shop, 8)
    for minute in (45, 47):
        await run_intake(shop, minute)
    old, new = await case_of(shop), await case_of(shop, "b")
    assert old is not None and new is not None
    assert (old.status, old.close_reason) == ("cancelled", "purchase_amount_changed_by_shop")
    assert (new.amount_minor, new.purchase_id) == (amount, old.purchase_id)
    assert new.status != "cancelled"
    # One second case, never a third.
    for minute in (60, 90):
        await touch(shop, at(minute - 5))
        await run_intake(shop, minute)
    async with shop.sessions() as session:
        assert (
            await session.scalar(
                select(func.count())
                .select_from(RecoveryCase)
                .where(RecoveryCase.purchase_id == old.purchase_id)
            )
            == 2
        )


async def touch(shop: Shop, moment: datetime) -> None:
    async with shop.sessions.begin() as session:
        await session.execute(
            update(RecoveryCase)
            .where(RecoveryCase.payment_attempt_id == (await shop.attempt("b")).id)
            .values(updated_at=moment)
        )
