"""A refund is only money that was returned when it was processed, and it can still fail.

The real services against PostgreSQL with a simulated Razorpay, so nothing here is evidence about
Razorpay itself. The first tests are the reproduction of the audit
(docs/product/research/a4-audit-2026-12-28/) and the consequences that were found beside it.
"""

import asyncio
from collections.abc import Sequence
from itertools import permutations
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError

from app.db.models.contact_permission import ContactPermission
from app.db.models.original_order import MerchantDelivery, RecoveryCredit
from app.db.models.payment import PaymentAttempt, PaymentStateTransition
from app.db.models.payment_refund import PaymentRefundNotice
from app.db.models.purchase_ending import LatePaymentRecord
from app.db.models.recovery import RecoveryAction, RecoveryApproval, RecoveryCase
from app.db.models.recovery_outcome import RecoveryOutcome
from app.db.models.webhook import WebhookEvent
from app.domain.guard.verdict import IntendedAction, Verdict
from app.integrations.razorpay.orders import RazorpayOrderPayment
from app.services.payment_truth_reconciliation import payment_is_stored, project_provider_payment
from app.services.payment_webhook_processor import (
    PaymentWebhookDisposition,
    process_canonical_payment_webhook,
)
from app.services.purchase_ending_service import look_for_late_payments
from app.services.purchase_report_store import (
    StoredReports,
    close_late_payment,
    list_late_payments,
)
from app.services.recovery_outcome_batch import record_double_payments, settle_recovery_refunds
from app.services.recovery_purchase_view import load_recovery_purchase_view
from tests.test_collect_guard_integration import ask
from tests.test_ended_and_held_recoveries_integration import tell, with_open_link
from tests.test_learning_shadow_integration import DAY, assigned, hour, parts, results
from tests.test_order_registration_integration import Orders, orders
from tests.test_original_order_recovery_integration import World, ready, world
from tests.test_purchase_recovery_integration import AMOUNT, Shop, at, shop
from tests.test_safe_core_integration import events_of, ledger

__all__ = ["orders", "parts", "ready", "shop", "world"]
TWICE, RECOVERED = {"possible_double_payment": AMOUNT}, {"recovered": AMOUNT}


def link_order(shop: Shop) -> str:
    return f"order_link_{shop.order_id[-20:]}"


async def store_refund(
    shop: Shop,
    name: str,
    kind: str,
    minute: float,
    *,
    amount: int = AMOUNT,
    refund_id: str = "r1",
    made: float = 6,
    told: int | None = None,
    order_id: str | None = None,
    account_id: str | None = None,
    changes: dict[str, object] | None = None,
    payment_changes: dict[str, object] | None = None,
) -> UUID:
    """One signed refund event as Razorpay sends it: the refund and beside it the payment.

    ``told`` is the total on the payment. Whether Razorpay raises it when a refund is made or only
    when it is processed is not documented, so the tests try both.
    """
    total = told if told is not None else (0 if kind == "failed" else amount)
    status = {"created": "pending"}.get(kind, kind)
    payment = {
        "id": shop.payment_id(name),
        "entity": "payment",
        "amount": AMOUNT,
        "currency": "INR",
        "status": "refunded" if total == AMOUNT else "captured",
        "amount_refunded": total,
        "order_id": order_id or shop.order_id,
        "method": "upi",
        "created_at": int(at(5).timestamp()),
    } | (payment_changes or {})
    refund = {
        "id": f"rfnd_{refund_id}_{shop.order_id[-20:]}",
        "entity": "refund",
        "amount": amount,
        "currency": "INR",
        "payment_id": payment["id"],
        "status": status,
        "created_at": int(at(made).timestamp()),
    } | (changes or {})
    event_id, account = uuid4(), account_id or shop.account_id
    async with shop.sessions.begin() as session:
        session.add(
            WebhookEvent(
                id=event_id,
                provider="razorpay",
                provider_event_id=f"evt_{event_id.hex}_{shop.order_id[-20:]}",
                event_type=f"refund.{kind}",
                account_id=account,
                provider_created_at=at(minute),
                payload={
                    "entity": "event",
                    "account_id": account,
                    "event": f"refund.{kind}",
                    "contains": ["refund", "payment"],
                    "payload": {"refund": {"entity": refund}, "payment": {"entity": payment}},
                    "created_at": int(at(minute).timestamp()),
                },
                payload_sha256=uuid4().hex * 2,
                processing_status="received",
                delivery_count=1,
                first_received_at=at(minute),
                last_received_at=at(minute),
            )
        )
    return event_id


async def process(shop: Shop, event_id: UUID, minute: float) -> PaymentWebhookDisposition:
    async with shop.sessions.begin() as session:
        done = await process_canonical_payment_webhook(session, event_id, processed_at=at(minute))
    return done.disposition


async def refund(shop: Shop, name: str, kind: str, minute: float, **more: Any) -> None:
    event_id = await store_refund(shop, name, kind, minute, **more)
    assert await process(shop, event_id, minute) is PaymentWebhookDisposition.PROJECTED


async def one_round(shop: Shop, minute: float) -> int:
    """What the outcome worker does with the ledger and the history. Nobody outside is asked."""
    settled = await settle_recovery_refunds(
        shop.sessions, reference_time=at(minute), batch_size=100
    )
    return settled + await record_double_payments(
        shop.sessions, reference_time=at(minute), batch_size=100
    )


async def paid_twice(shop: Shop, *, second: bool = True) -> UUID:
    """The recovery link was paid, and then the original order too. ``b`` is the second one."""
    case_id, action_id = await shop.case_with_link()
    shop.links.pay(shop.payment_id("link"))
    assert await shop.reconcile(case_id, action_id, 4) == "recovered"
    await shop.webhook("link", "captured", 4.5, order_id=link_order(shop))
    if second:
        await shop.webhook("b", "captured", 5)
        await one_round(shop, 5.5)
        assert await ledger(shop) == TWICE
    return case_id


async def money(shop: Shop, name: str = "b") -> tuple[str, int, int, int]:
    """State, returned, only started, unclear."""
    found = await shop.attempt(name)
    return (
        found.current_state,
        found.amount_refunded_minor,
        found.refund_started_minor,
        found.refund_unclear_minor,
    )


def answer_of(shop: Shop, name: str, total: int) -> RazorpayOrderPayment:
    return RazorpayOrderPayment.model_validate(
        {
            "id": shop.payment_id(name),
            "order_id": shop.order_id,
            "amount": AMOUNT,
            "currency": "INR",
            "status": "refunded" if total == AMOUNT else "captured",
            "amount_refunded": total,
            "method": "upi",
            "created_at": int(at(5).timestamp()),
        }
    )


async def told_by_api(shop: Shop, name: str, total: int, minute: float) -> bool:
    """Razorpay's answer when we ask about the payment. True: it was new to us."""
    payment = answer_of(shop, name, total)
    async with shop.sessions.begin() as session:
        if await payment_is_stored(session, payment):
            return False
        done = await project_provider_payment(session, payment=payment, observed_at=at(minute))
        return done is not None


# --- The reproduction of the audit, in both forms. ---------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["refund.failed", "only_a_lower_total"])
@pytest.mark.parametrize("form", ["payment.refunded", "captured_with_a_total", "refund.processed"])
async def test_a_refund_that_failed_brings_the_double_payment_back(
    shop: Shop, form: str, failure: str
) -> None:
    await paid_twice(shop)
    if form == "payment.refunded":
        await shop.webhook("b", "refunded", 6)
    elif form == "captured_with_a_total":
        await shop.webhook("b", "captured", 6, extra={"amount_refunded": AMOUNT})
    else:
        await refund(shop, "b", "processed", 6)
    await one_round(shop, 7)
    assert await ledger(shop) == RECOVERED

    if failure == "refund.failed":
        await refund(shop, "b", "failed", 60)
    else:
        await shop.webhook("b", "captured", 60, extra={"amount_refunded": 0})
    await one_round(shop, 61)
    assert await ledger(shop) == TWICE
    unclear = 0 if failure == "refund.failed" else AMOUNT
    assert await money(shop) == ("captured", 0, 0, unclear)
    assert (await shop.purchase()).status == "paid"


# --- Six consequences that the audit did not name. Each was tried before it was corrected. ------


@pytest.mark.asyncio
@pytest.mark.parametrize("form", ["payment.refunded", "refund.processed"])
async def test_1_a_second_payment_first_seen_as_refunded_gets_its_warning(
    shop: Shop, form: str
) -> None:
    await paid_twice(shop, second=False)
    if form == "payment.refunded":
        await shop.webhook("b", "refunded", 6)
    else:
        await refund(shop, "b", "processed", 6)
    await one_round(shop, 7)
    assert await ledger(shop) == RECOVERED
    await refund(shop, "b", "failed", 60)
    await one_round(shop, 61)
    assert await ledger(shop) == TWICE
    assert (await shop.purchase()).possible_double_payment_id == shop.payment_id("b")


@pytest.mark.asyncio
async def test_2_the_history_of_the_case_tells_every_turn_once(shop: Shop) -> None:
    case_id = await paid_twice(shop)
    turns = []
    for number, minute in ((1, 6), (2, 200)):
        await refund(shop, "b", "processed", minute, refund_id=f"r{number}", made=minute)
        assert (await one_round(shop, minute + 1), await one_round(shop, minute + 2)) == (1, 0)
        await refund(shop, "b", "failed", minute + 60, refund_id=f"r{number}", made=minute)
        assert (await one_round(shop, minute + 61), await one_round(shop, minute + 62)) == (1, 0)
        turns += ["purchase.double_payment_returned", "purchase.double_payment_open_again"]
    found = [name for name in await events_of(shop, case_id) if "double_payment" in name]
    assert found == ["purchase.double_payment_found", *turns]


@pytest.mark.asyncio
async def test_3_a_lower_total_from_razorpays_own_answer_is_not_dropped(shop: Shop) -> None:
    await paid_twice(shop)
    assert await told_by_api(shop, "b", 0, 5.6) is False, "nothing new"
    assert await told_by_api(shop, "b", 100_000, 6) is True
    assert await told_by_api(shop, "b", AMOUNT, 7) is True
    await one_round(shop, 7.5)
    assert await ledger(shop) == RECOVERED
    # The same answer as before the refund. Asked again and again it is stored only once.
    news = [await told_by_api(shop, "b", 100_000, minute) for minute in (60, 61, 62)]
    assert news == [True, False, False]
    await one_round(shop, 63)
    assert await ledger(shop) == TWICE
    assert await money(shop) == ("captured", 100_000, 0, AMOUNT - 100_000)


@pytest.mark.asyncio
async def test_4_a_late_payment_that_was_closed_as_refunded_opens_again(
    shop: Shop, orders: Orders
) -> None:
    async def look(minute: float) -> list[LatePaymentRecord]:
        async with shop.sessions.begin() as session:
            await look_for_late_payments(session, store=StoredReports(session), now=at(minute))
        async with shop.sessions() as session:
            found = await list_late_payments(session, open_only=False, limit=1000)
        return [item for item in found if item.account_id == shop.account_id]

    async def close(found: LatePaymentRecord, said: str, minute: float) -> None:
        async with shop.sessions.begin() as session:
            await close_late_payment(
                session, found.id, operator_id="asha", resolution=said, now=at(minute)
            )

    await with_open_link(shop, orders)
    await tell(shop, "cancelled", 5)
    await shop.webhook("b", "captured", 5.5)
    (first,) = await look(6)
    await refund(shop, "b", "created", 7, told=0)
    await close(first, "money sent back", 8)
    await refund(shop, "b", "processed", 9)
    assert len(await look(10)) == 1
    await refund(shop, "b", "failed", 60)
    old, new = await look(61)
    assert (old.id, old.resolution, old.resolved_at) == (first.id, "money sent back", at(8))
    assert (new.payment_id, new.reason, new.resolved_at) == (first.payment_id, first.reason, None)
    assert len(await look(62)) == 2
    # Closed once more after the failure was known: it stays closed.
    await close(new, "paid out by hand", 70)
    assert len(await look(71)) == 2
    # A second try that also fails is new.
    await refund(shop, "b", "failed", 90, refund_id="r2", made=80)
    assert [item.resolved_at for item in await look(91)] == [at(8), at(70), None]


async def recovered_and_told(ready: World) -> None:
    await ready.open(5)
    await ready.report("b", 6)
    await ready.shop.webhook("b", "captured", 6)
    await ready.settle(7)
    await ready.result(8)
    assert ready.server.messages[-1]["result"] == "recovered"


async def case_ended_at(ready: World, minute: float) -> None:
    # PostgreSQL stamps changes with the real clock. These tests have their own.
    async with ready.shop.sessions.begin() as session:
        await session.execute(
            update(RecoveryCase)
            .where(RecoveryCase.id == await ready.case_id())
            .values(updated_at=at(minute))
        )


async def round_and_result(ready: World, minute: float) -> list[tuple[str, str | None]]:
    """One round of the workers. What the shop has heard so far, without the first message."""
    await one_round(ready.shop, minute)
    await case_ended_at(ready, 8)
    await ready.result(minute + 0.5)
    return [(item["result"], item["reason"]) for item in ready.server.messages[1:]]


TEN_DAYS = 10 * 24 * 60


@pytest.mark.asyncio
async def test_5_the_shop_hears_of_a_failed_refund_ten_days_after_the_end(ready: World) -> None:
    shop = ready.shop
    await recovered_and_told(ready)
    await refund(shop, "b", "processed", TEN_DAYS)
    told = [("recovered", None), ("needs_attention", "payment_returned")]
    assert await round_and_result(ready, TEN_DAYS + 1) == told
    assert await ledger(shop) == {}
    await refund(shop, "b", "failed", TEN_DAYS + 60)
    told.append(("recovered", None))
    assert await round_and_result(ready, TEN_DAYS + 61) == told
    assert await round_and_result(ready, TEN_DAYS + 62) == told
    assert await ledger(shop) == RECOVERED
    sequences = [item["sequence"] for item in ready.server.messages]
    assert sequences == sorted(set(sequences))


@pytest.mark.asyncio
async def test_6_the_outcome_for_learning_takes_a_failed_return_back(shop: Shop) -> None:
    await assigned(shop)
    await shop.webhook("b", "captured", DAY)
    await hour(shop, 8)
    await refund(shop, "b", "processed", 9 * DAY, made=9 * DAY)
    await hour(shop, 10)
    await refund(shop, "b", "failed", 11 * DAY, made=9 * DAY)
    await hour(shop, 12)
    await hour(shop, 13)
    assert await results(shop) == [(1, "paid", AMOUNT), (2, "returned", 0), (3, "paid", AMOUNT)]


# --- One answer for every order of the events. --------------------------------------------------

STORY = {"created": 6.0, "processed": 7.0, "failed": 60.0}


@pytest.mark.asyncio
@pytest.mark.parametrize("raised_when_made", [True, False])
@pytest.mark.parametrize("order", list(permutations(STORY)), ids="-".join)
async def test_every_order_of_the_events_gives_the_same_money(
    shop: Shop, order: Sequence[str], raised_when_made: bool
) -> None:
    await paid_twice(shop)
    for number, kind in enumerate((*order, order[0])):
        told = None if kind != "created" or raised_when_made else 0
        event_id = await store_refund(shop, "b", kind, STORY[kind], told=told)
        await process(shop, event_id, 61 + number)
        # The same event again adds nothing.
        assert await process(shop, event_id, 62) is PaymentWebhookDisposition.DUPLICATE
        await one_round(shop, 61.5 + number)
    assert await money(shop) == ("captured", 0, 0, 0)
    assert await ledger(shop) == TWICE


@pytest.mark.asyncio
async def test_workers_that_take_the_events_at_once_agree(shop: Shop) -> None:
    await paid_twice(shop)
    stored = [
        await store_refund(shop, "b", kind, minute)
        for kind, minute in (*STORY.items(), ("processed", 7.5))
    ]
    await asyncio.gather(*(process(shop, event_id, 61) for event_id in stored * 2))
    await asyncio.gather(*(one_round(shop, 62) for _ in range(3)))
    assert await money(shop) == ("captured", 0, 0, 0)
    assert await ledger(shop) == TWICE
    async with shop.sessions() as session:
        notices = await session.scalar(
            select(func.count())
            .select_from(PaymentRefundNotice)
            .where(PaymentRefundNotice.webhook_event_id.in_(stored))
        )
    assert notices == len(stored)


# --- What counts. -------------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("told", [0, AMOUNT])
async def test_a_refund_that_is_only_started_returns_nothing(shop: Shop, told: int) -> None:
    case_id = await paid_twice(shop)
    await refund(shop, "b", "created", 6, told=told)
    assert await one_round(shop, 7) == 0
    assert await money(shop) == ("captured", 0, AMOUNT, 0)
    assert await ledger(shop) == TWICE
    async with shop.sessions() as session:
        view = await load_recovery_purchase_view(session, recovery_case_id=case_id, viewed_at=at(8))
    assert view is not None and view.possible_double_payment
    (second,) = [item for item in view.attempts if item.provider_payment_id == shop.payment_id("b")]
    assert (second.refunded_minor, second.refund_started_minor) == (0, AMOUNT)

    await refund(shop, "b", "processed", 9)
    await one_round(shop, 10)
    assert await money(shop) == ("refunded", AMOUNT, 0, 0)
    assert await ledger(shop) == RECOVERED


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["b", "link"])
@pytest.mark.parametrize(
    "contradiction",
    ["processed_after_failed", "same_second", "larger_than_the_payment", "another_currency"],
)
async def test_a_contradiction_goes_to_a_person_and_counts_as_nothing(
    shop: Shop, name: str, contradiction: str
) -> None:
    await paid_twice(shop, second=name == "b")
    order: dict[str, Any] = {"order_id": link_order(shop) if name == "link" else None}
    if contradiction == "processed_after_failed":
        await refund(shop, name, "failed", 6, **order)
        await refund(shop, name, "processed", 7, **order)
    elif contradiction == "same_second":
        await refund(shop, name, "processed", 6, **order)
        await refund(shop, name, "failed", 6, **order)
    else:
        wrong: dict[str, object] = (
            {"amount": AMOUNT + 1}
            if contradiction == "larger_than_the_payment"
            else {"currency": "USD"}
        )
        await refund(shop, name, "processed", 6, changes=wrong, told=0, **order)
    await one_round(shop, 8)
    assert await money(shop, name) == ("captured", 0, 0, AMOUNT)
    # The second payment: the warning stays. The recovered one: its money is not claimed.
    assert await ledger(shop) == (TWICE if name == "b" else {})
    assert (await shop.attempt(name)).refund_unclear_reason is not None


@pytest.mark.asyncio
async def test_parts_and_two_refunds_of_the_recovered_payment(shop: Shop) -> None:
    case_id = await paid_twice(shop, second=False)
    order = {"order_id": link_order(shop)}
    await refund(shop, "link", "processed", 6, amount=100_000, **order)
    await one_round(shop, 7)
    assert await ledger(shop) == {"recovered": AMOUNT - 100_000}
    second: dict[str, Any] = {"amount": 50_000, "refund_id": "r2", "made": 8} | order
    await refund(shop, "link", "created", 8, told=150_000, **second)
    await one_round(shop, 9)
    assert await money(shop, "link") == ("captured", 100_000, 50_000, 0)
    await refund(shop, "link", "processed", 10, told=150_000, **second)
    await one_round(shop, 11)
    assert await ledger(shop) == {"recovered": AMOUNT - 150_000}
    # Only the first one fails. The second stays returned.
    await refund(shop, "link", "failed", 60, amount=100_000, told=50_000, **order)
    await one_round(shop, 61)
    assert await ledger(shop) == {"recovered": AMOUNT - 50_000}
    await refund(shop, "link", "failed", 62, told=0, **second)
    assert (await one_round(shop, 63), await one_round(shop, 64)) == (1, 0)
    assert await ledger(shop) == RECOVERED
    names = [name for name in await events_of(shop, case_id) if name.startswith("outcome.")]
    assert names.count("outcome.recovery_refunded") == 2
    assert names.count("outcome.recovery_refund_failed") == 2
    async with shop.sessions() as session:
        (outcome,) = await session.scalars(
            select(RecoveryOutcome).where(RecoveryOutcome.recovery_case_id == case_id)
        )
    assert (outcome.status, outcome.reversed_minor) == ("recovered", 0)


@pytest.mark.asyncio
async def test_a_total_that_no_refund_explains_counts_as_today(shop: Shop) -> None:
    await paid_twice(shop, second=False)
    order = {"order_id": link_order(shop)}
    # Somebody gave back Rs 1,000 and we never heard of that refund.
    await shop.webhook("link", "captured", 6, extra={"amount_refunded": 100_000}, **order)
    await refund(shop, "link", "created", 8, amount=50_000, made=8, told=150_000, **order)
    assert await money(shop, "link") == ("captured", 100_000, 50_000, 0)
    await refund(shop, "link", "failed", 60, amount=50_000, made=8, told=100_000, **order)
    await one_round(shop, 61)
    assert await money(shop, "link") == ("captured", 100_000, 0, 0)
    assert await ledger(shop) == {"recovered": AMOUNT - 100_000}


@pytest.mark.asyncio
async def test_a_refund_of_an_unknown_payment_brings_the_payment(shop: Shop) -> None:
    await paid_twice(shop, second=False)
    await refund(shop, "b", "created", 6)
    await one_round(shop, 7)
    assert await money(shop) == ("captured", 0, AMOUNT, 0)
    assert await ledger(shop) == TWICE


@pytest.mark.asyncio
@pytest.mark.parametrize("wrong", ["account", "payment", "no_refund"])
async def test_a_refund_that_belongs_elsewhere_changes_nothing(shop: Shop, wrong: str) -> None:
    await paid_twice(shop)
    more: dict[str, Any] = {
        "account": {"account_id": "acc_of_somebody_else"},
        "payment": {"changes": {"payment_id": "pay_of_somebody_else"}},
        "no_refund": {"changes": {"id": None}},
    }[wrong]
    event_id = await store_refund(shop, "b", "failed", 6, **more)
    assert await process(shop, event_id, 6) is PaymentWebhookDisposition.FAILED
    assert await money(shop) == ("captured", 0, 0, 0)
    async with shop.sessions.begin() as session:
        kept = await session.scalars(
            select(PaymentRefundNotice.id).where(PaymentRefundNotice.webhook_event_id == event_id)
        )
        assert kept.all() == []
        # Not of this shop's account, so its cleanup would leave it.
        event = await session.get_one(WebhookEvent, event_id)
        assert event.processing_status == "failed"
        await session.delete(event)


@pytest.mark.asyncio
async def test_a_stored_notice_can_neither_be_changed_nor_taken_out(shop: Shop) -> None:
    await paid_twice(shop)
    await refund(shop, "b", "processed", 6)
    for statement in (
        "UPDATE payment_refund_notices SET kind = 'failed'",
        "DELETE FROM payment_refund_notices",
    ):
        with pytest.raises(IntegrityError, match="payment_refund_notices"):
            async with shop.sessions.begin() as session:
                await session.execute(text(statement))


# --- The shop. ----------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_result_waits_while_the_whole_return_is_only_started(ready: World) -> None:
    shop = ready.shop
    await ready.open(5)
    await ready.report("b", 6)
    await shop.webhook("b", "captured", 6)
    await ready.settle(7)
    await refund(shop, "b", "created", 7.5, made=7.5)
    assert await round_and_result(ready, 8) == []
    await refund(shop, "b", "failed", 30, made=7.5)
    assert await round_and_result(ready, 31) == [("recovered", None)]


@pytest.mark.asyncio
async def test_a_result_that_did_not_leave_yet_is_held_back(ready: World) -> None:
    shop = ready.shop
    await ready.open(5)
    await ready.report("b", 6)
    await shop.webhook("b", "captured", 6)
    await ready.settle(7)
    ready.server.mode = "wrong"
    await ready.result(8)
    tries = len(ready.server.got)
    await refund(shop, "b", "created", 9, made=9)
    ready.server.mode = "confirm"
    for minute in (20, 60, 180):
        await ready.deliver(minute)
    assert len(ready.server.got) == tries
    await refund(shop, "b", "processed", 200, made=9)
    await one_round(shop, 201)
    await ready.result(202)
    await ready.deliver(300)
    last = ready.server.messages[tries:]
    assert [(item["result"], item["reason"]) for item in last] == [
        ("needs_attention", "payment_returned")
    ]


@pytest.mark.asyncio
async def test_the_shop_is_told_when_razorpay_contradicts_itself(ready: World) -> None:
    shop = ready.shop
    await recovered_and_told(ready)
    await refund(shop, "b", "failed", 30)
    await refund(shop, "b", "processed", 31)
    unclear = [("recovered", None), ("needs_attention", "conflicting_evidence")]
    assert await round_and_result(ready, 32) == unclear
    assert await ledger(shop) == {}


@pytest.mark.asyncio
async def test_a_double_payment_comes_back_for_the_shop_too(ready: World) -> None:
    shop = ready.shop
    await recovered_and_told(ready)
    await shop.webhook("a", "captured", 9)
    twice = ("needs_attention", "possible_double_payment")
    assert (await round_and_result(ready, 10))[-1] == twice
    await refund(shop, "a", "processed", TEN_DAYS)
    assert (await round_and_result(ready, TEN_DAYS + 1))[-1] == ("recovered", None)
    await refund(shop, "a", "failed", TEN_DAYS + 60)
    assert (await round_and_result(ready, TEN_DAYS + 61))[-1] == twice
    assert await ledger(shop) == TWICE


# --- What never follows from a refund. ----------------------------------------------------------


async def everything_that_acts(shop: Shop) -> dict[str, int]:
    """Rows of anything that asks for money, allows it or credits it."""
    async with shop.sessions() as session:
        cases = list(
            await session.scalars(
                select(RecoveryCase.id)
                .join(PaymentAttempt, PaymentAttempt.id == RecoveryCase.payment_attempt_id)
                .where(PaymentAttempt.provider_payment_id.like(f"pay_%_{shop.order_id[-20:]}"))
            )
        )
        found = {"cases": len(cases), "calls": len(shop.links.calls)}
        for model in (RecoveryAction, RecoveryApproval, RecoveryCredit):
            found[model.__tablename__] = (
                await session.scalar(
                    select(func.count()).select_from(model).where(model.recovery_case_id.in_(cases))
                )
                or 0
            )
        found["permissions"] = (
            await session.scalar(
                select(func.count())
                .select_from(ContactPermission)
                .where(ContactPermission.account_id == shop.account_id)
            )
            or 0
        )
        found["addresses"] = (
            await session.scalar(
                select(func.count())
                .select_from(MerchantDelivery)
                .where(
                    MerchantDelivery.account_id == shop.account_id,
                    MerchantDelivery.kind == "intent",
                )
            )
            or 0
        )
        return found


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["b", "a"])
async def test_nothing_is_asked_opened_or_allowed_because_of_a_refund(
    ready: World, name: str
) -> None:
    """The recovered payment and a second one: made, processed, failed, and contradicted."""
    shop = ready.shop
    await recovered_and_told(ready)
    if name == "a":
        await shop.webhook("a", "captured", 9)
    before, reads = await everything_that_acts(shop), ready.razorpay.reads
    steps = (("created", 10), ("processed", 11), ("failed", 60), ("processed", 70))
    for kind, minute in steps:
        await refund(shop, name, kind, minute, made=10)
        await round_and_result(ready, minute + 0.2)
        for later in (1, 3000):
            await ready.intake(minute + later)
            await ready.execute(minute + later)
        assert await everything_that_acts(shop) == before
        for action in IntendedAction:
            answer = await ask(shop, minute + 0.5, action)
            assert answer.verdict is not Verdict.ALLOW
        assert (await shop.purchase()).status == "paid"
        attempt = await shop.attempt(name)
        assert not attempt.recovery_eligible and attempt.recovery_stopped_at is not None
    assert ready.razorpay.reads == reads, "Razorpay was asked nothing"


@pytest.mark.asyncio
async def test_a_payment_without_any_refund_keeps_an_empty_record(shop: Shop) -> None:
    await paid_twice(shop)
    await shop.webhook("b", "captured", 6)
    attempt = await shop.attempt("b")
    assert (attempt.refund_said_minor, attempt.refund_changed_at) == (None, None)
    async with shop.sessions() as session:
        states = await session.scalars(
            select(PaymentStateTransition.resulting_state).where(
                PaymentStateTransition.payment_attempt_id == attempt.id
            )
        )
    assert set(states) == {"captured"}


# --- Found by the independent read. ------------------------------------------------------------

HALF = AMOUNT // 2


@pytest.mark.asyncio
async def test_a_refund_made_while_we_were_asking_is_counted_once(shop: Shop) -> None:
    await paid_twice(shop)
    # The round began at 5.9, and its answer already contains the refund of 6.
    assert await told_by_api(shop, "b", HALF, 5.9)
    await refund(shop, "b", "processed", 6.1, amount=HALF, told=HALF)
    await one_round(shop, 7)
    assert await money(shop) == ("captured", HALF, 0, 0)
    assert await ledger(shop) == TWICE


@pytest.mark.asyncio
async def test_a_first_failure_does_not_explain_the_second_one(shop: Shop) -> None:
    await paid_twice(shop)
    await refund(shop, "b", "processed", 6)
    await refund(shop, "b", "failed", 7)
    await refund(shop, "b", "processed", 20, refund_id="r2", made=19)
    await one_round(shop, 21)
    assert await ledger(shop) == RECOVERED
    # Its failure never reached us. Only the total says that the money is not back.
    assert await told_by_api(shop, "b", 0, 60)
    await one_round(shop, 61)
    assert await money(shop) == ("captured", 0, 0, AMOUNT)
    assert await ledger(shop) == TWICE


@pytest.mark.asyncio
async def test_a_total_that_never_shows_the_refund_is_no_return(shop: Shop) -> None:
    await paid_twice(shop)
    await refund(shop, "b", "processed", 6, told=0)
    assert await money(shop) == ("captured", AMOUNT, 0, 0)
    asked = [await told_by_api(shop, "b", 0, minute) for minute in (60, 61, 62, 90)]
    assert asked == [True, False, False, False], "asking again adds nothing"
    assert await money(shop) == ("captured", 0, 0, AMOUNT)


@pytest.mark.asyncio
async def test_a_payment_refunded_before_refunds_were_read_is_corrected_too(shop: Shop) -> None:
    await paid_twice(shop)
    # As polls leave it: the answer "captured" is known, then the refund came.
    async with shop.sessions.begin() as session:
        await project_provider_payment(session, payment=answer_of(shop, "b", 0), observed_at=at(5))
    await shop.webhook("b", "refunded", 6)
    async with shop.sessions.begin() as session:
        await session.execute(
            update(PaymentAttempt)
            .where(PaymentAttempt.provider_payment_id == shop.payment_id("b"))
            .values(refund_said_minor=None, refund_said_at=None, refund_changed_at=None)
        )
    await one_round(shop, 7)
    assert await ledger(shop) == RECOVERED
    asked = [await told_by_api(shop, "b", 0, minute) for minute in (60, 61, 62)]
    assert asked == [True, False, False]
    await one_round(shop, 63)
    assert await money(shop) == ("captured", 0, 0, AMOUNT)
    assert await ledger(shop) == TWICE


@pytest.mark.asyncio
async def test_a_return_after_a_failed_one_leaves_the_ledger(shop: Shop) -> None:
    await paid_twice(shop, second=False)
    await refund(shop, "link", "processed", 6, order_id=link_order(shop))
    await refund(shop, "link", "failed", 7, order_id=link_order(shop))
    await one_round(shop, 8)
    assert await ledger(shop) == RECOVERED
    # Nobody told us about the second refund, only about its total.
    await shop.webhook("link", "refunded", 50, order_id=link_order(shop))
    await one_round(shop, 51)
    assert await money(shop, "link") == ("refunded", AMOUNT, 0, 0)
    assert await ledger(shop) == {}


@pytest.mark.asyncio
async def test_the_history_says_when_a_return_becomes_unclear(shop: Shop) -> None:
    case_id = await paid_twice(shop, second=False)
    order = link_order(shop)
    await refund(shop, "link", "processed", 6, order_id=order)
    await one_round(shop, 7)
    # The same amount is not recovered either way, but what we know is another thing.
    await shop.webhook("link", "captured", 20, order_id=order, extra={"amount_refunded": 0})
    for minute in (21, 22):
        await one_round(shop, minute)
    await shop.webhook("link", "refunded", 30, order_id=order)
    for minute in (31, 32):
        await one_round(shop, minute)
    found = [name for name in await events_of(shop, case_id) if "recovery_refund" in name]
    assert found == [
        "outcome.recovery_refunded",
        "outcome.recovery_refund_unclear",
        "outcome.recovery_refunded",
    ]


@pytest.mark.asyncio
async def test_the_second_payment_keeps_its_own_time(shop: Shop) -> None:
    await paid_twice(shop, second=False)
    await refund(shop, "b", "processed", 6)
    await refund(shop, "b", "failed", 4 * 24 * 60)
    assert (await shop.purchase()).possible_double_payment_at == at(5)


@pytest.mark.asyncio
async def test_an_answer_that_comes_too_early_does_not_take_the_place_of_the_next(
    shop: Shop,
) -> None:
    await paid_twice(shop)
    async with shop.sessions.begin() as session:
        await project_provider_payment(session, payment=answer_of(shop, "b", 0), observed_at=at(5))
    await refund(shop, "b", "processed", 20)
    # The round began before the refund, and its answer is stored after it.
    asked = [await told_by_api(shop, "b", 0, minute) for minute in (19.9, 19.95, 24, 26, 600)]
    assert asked == [True, False, True, False, False]
    await one_round(shop, 601)
    assert await money(shop) == ("captured", 0, 0, AMOUNT)
    assert await ledger(shop) == TWICE


@pytest.mark.asyncio
async def test_a_clock_that_is_behind_adds_no_row_at_every_look(shop: Shop) -> None:
    await paid_twice(shop)
    await refund(shop, "b", "processed", 60, payment_changes={"amount_refunded": None})
    asked = [await told_by_api(shop, "b", 0, minute) for minute in (20, 25, 30, 40, 61, 62, 63)]
    assert asked.count(True) <= 3, "once from before the refund and once after it"
    assert await money(shop) == ("captured", 0, 0, AMOUNT)


@pytest.mark.asyncio
@pytest.mark.parametrize("total", [None, 0, AMOUNT])
async def test_a_look_in_the_second_of_the_refund_neither_denies_it_nor_hides_the_next(
    shop: Shop, total: int | None
) -> None:
    """The event says 20:00 and our look began at 20:00.41, before the money went (T-128)."""
    await paid_twice(shop)
    await refund(shop, "b", "processed", 20, payment_changes={"amount_refunded": total})
    second = 1 / 60
    for part in (0.41, 0.6, 0.99):
        await told_by_api(shop, "b", 0, 20 + part * second)
    await one_round(shop, 20.5)
    assert (await money(shop))[1:] == (AMOUNT, 0, 0)
    assert await ledger(shop) == RECOVERED
    # Later it is still not in the total. That look counts, once.
    asked = [await told_by_api(shop, "b", 0, minute) for minute in (21, 22, 600)]
    assert asked == [True, False, False]
    await one_round(shop, 601)
    assert (await money(shop))[1:] == (0, 0, AMOUNT)
    assert await ledger(shop) == TWICE
    # And as soon as a total contains it, the money is back with the customer.
    assert await told_by_api(shop, "b", AMOUNT, 602)
    await one_round(shop, 603)
    assert (await money(shop))[1:] == (AMOUNT, 0, 0)
    assert await ledger(shop) == RECOVERED
