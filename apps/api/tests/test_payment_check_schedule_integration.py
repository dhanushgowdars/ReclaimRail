"""Checking a payment ends when its answer cannot change any more. Against PostgreSQL."""

from dataclasses import dataclass, field
from typing import cast

import pytest
from sqlalchemy import func, select

from app.db.models.payment_truth import (
    PaymentEvidenceRecord,
    PaymentTruthReconciliationState,
    PaymentTruthSnapshotRecord,
)
from app.db.models.recovery import RecoveryCase
from app.domain.recovery import RecoveryChannel
from app.integrations.razorpay.orders import RazorpayOrderPayment, RazorpayOrderProviderError
from app.services.contact_permission_service import purchase_channels
from app.services.payment_check_service import check_purchase_payments_now
from app.services.payment_truth_reconciliation import (
    PaymentTruthReconciliationResult,
    reconcile_payment_truth_batch,
)
from tests.test_purchase_recovery_integration import AMOUNT, KEY, FakeOrders, Shop, at, shop

__all__ = ["shop"]

HOUR = 60
DAY = 24 * HOUR


@dataclass
class Orders(FakeOrders):
    payments: tuple[RazorpayOrderPayment, ...] = ()
    reads: list[float] = field(default_factory=list)
    down: bool = False

    async def fetch_order_payments(self, order_id: str) -> tuple[RazorpayOrderPayment, ...]:
        self.reads.append(0)
        if self.down:
            raise RazorpayOrderProviderError("unavailable", retryable=True)
        return self.payments


def listed(shop: Shop, name: str = "a", status: str = "failed") -> RazorpayOrderPayment:  # noqa: F811
    return RazorpayOrderPayment.model_validate(
        {
            "id": shop.payment_id(name),
            "amount": AMOUNT,
            "currency": "INR",
            "status": status,
            "order_id": shop.order_id,
            "method": "upi",
            "created_at": int(at(0).timestamp()),
            "error_code": "BAD_REQUEST_ERROR" if status == "failed" else None,
            "error_reason": "payment_failed" if status == "failed" else None,
        }
    )


async def check(shop: Shop, orders: Orders, minute: float) -> PaymentTruthReconciliationResult:  # noqa: F811
    attempt = await shop.attempt("a")
    return await reconcile_payment_truth_batch(
        shop.sessions,
        provider=cast("object", orders),  # type: ignore[arg-type]
        reference_time=at(minute),
        batch_size=100,
        payment_attempt_ids=[attempt.id],
    )


async def control(shop: Shop) -> PaymentTruthReconciliationState:  # noqa: F811
    attempt = await shop.attempt("a")
    async with shop.sessions() as session:
        return await session.get_one(PaymentTruthReconciliationState, attempt.id)


async def count(shop: Shop, model: type) -> int:  # noqa: F811
    attempt = await shop.attempt("a")
    async with shop.sessions() as session:
        return (
            await session.scalar(
                select(func.count())
                .select_from(model)
                .where(model.payment_attempt_id == attempt.id)
            )
            or 0
        )


@pytest.mark.asyncio
async def test_checks_get_rarer_and_end_with_the_answer_known(shop: Shop) -> None:  # noqa: F811
    await shop.webhook("a", "failed", 0)
    orders = Orders(payments=(listed(shop),))
    await check(shop, orders, 1)
    assert (await control(shop)).next_retry_at == at(3)
    await check(shop, orders, 2 * HOUR)
    assert (await control(shop)).next_retry_at == at(2 * HOUR + 10)
    await check(shop, orders, 3 * DAY)
    assert (await control(shop)).next_retry_at == at(3 * DAY + 3 * HOUR)

    await check(shop, orders, 7 * DAY)
    ended = await control(shop)
    assert (ended.blocked_reason, ended.next_retry_at) == ("checks_complete", None)
    reads = len(orders.reads)
    for day in (8, 30, 400):
        await check(shop, orders, day * DAY)
    assert len(orders.reads) == reads

    # A new message from Razorpay starts the checks again.
    await shop.webhook("a", "captured", 7 * DAY + 5)
    await check(shop, orders, 7 * DAY + 10)
    assert len(orders.reads) == reads + 1


@pytest.mark.asyncio
async def test_a_payment_nobody_can_explain_ends_as_undecided(shop: Shop) -> None:  # noqa: F811
    await shop.webhook("a", "failed", 0)
    orders = Orders()
    result = await check(shop, orders, 7 * DAY)
    assert (await control(shop)).blocked_reason == "undecided_after_checks"
    assert result.undecided_controls >= 1


@pytest.mark.asyncio
async def test_open_recovery_keeps_the_checks_going(shop: Shop) -> None:  # noqa: F811
    case_id = await shop.failed_case()
    orders = Orders(payments=(listed(shop),))
    await check(shop, orders, 3 * DAY)
    assert (await control(shop)).next_retry_at == at(3 * DAY + 2)
    await check(shop, orders, 8 * DAY)
    assert (await control(shop)).exhausted_at is None

    async with shop.sessions.begin() as session:
        case = await session.get_one(RecoveryCase, case_id)
        case.status, case.closed_at, case.close_reason = "cancelled", at(8 * DAY), "test"
    await check(shop, orders, 9 * DAY)
    assert (await control(shop)).blocked_reason == "checks_complete"


@pytest.mark.asyncio
async def test_a_longer_razorpay_outage_does_not_end_the_checks(shop: Shop) -> None:  # noqa: F811
    """It used to: after five quick failures the payment was never looked at again."""
    await shop.webhook("a", "failed", 0)
    orders = Orders(down=True)
    minute = 1.0
    while (await count(shop, PaymentTruthReconciliationState)) == 0 or (
        await control(shop)
    ).exhausted_at is None:
        await check(shop, orders, minute)
        minute += 5
        assert minute < HOUR * 3
    state = await control(shop)
    assert state.blocked_reason == "retry_budget_exhausted"
    assert state.next_retry_at is not None

    reads = len(orders.reads)
    await check(shop, orders, minute)
    assert len(orders.reads) == reads  # Not hammered while it is down.

    orders.down, orders.payments = False, (listed(shop, status="captured"),)
    await check(shop, orders, minute + 2 * HOUR)
    assert (await shop.purchase()).status == "paid"


@pytest.mark.asyncio
async def test_the_same_missing_answer_is_evidence_once(shop: Shop) -> None:  # noqa: F811
    """Every check used to add evidence, and new evidence cancels a planned recovery."""
    await shop.webhook("a", "failed", 0)
    orders = Orders()
    await check(shop, orders, 5)
    before = (
        await count(shop, PaymentEvidenceRecord),
        await count(shop, PaymentTruthSnapshotRecord),
    )
    for minute in (10, 20, 30, 60):
        await check(shop, orders, minute)
    assert before == (
        await count(shop, PaymentEvidenceRecord),
        await count(shop, PaymentTruthSnapshotRecord),
    )

    async def truth() -> str | None:
        attempt = await shop.attempt("a")
        async with shop.sessions() as session:
            return await session.scalar(
                select(PaymentTruthSnapshotRecord.state)
                .where(PaymentTruthSnapshotRecord.payment_attempt_id == attempt.id)
                .order_by(PaymentTruthSnapshotRecord.version.desc())
                .limit(1)
            )

    missing = await truth()
    orders.payments = (listed(shop),)
    await check(shop, orders, 90)
    assert await truth() != missing
    orders.payments = ()
    await check(shop, orders, 120)
    assert await truth() == missing


@pytest.mark.asyncio
async def test_a_reminder_can_bring_the_next_check_forward(shop: Shop) -> None:  # noqa: F811
    await shop.webhook("a", "failed", 0)
    orders = Orders(payments=(listed(shop),))
    await check(shop, orders, 7 * DAY)
    purchase = await shop.purchase()
    async with shop.sessions.begin() as session:
        await check_purchase_payments_now(session, purchase_id=purchase.id, now=at(8 * DAY))
    await check(shop, orders, 8 * DAY)
    assert len(orders.reads) == 2

    orders.down = True
    async with shop.sessions.begin() as session:
        await check_purchase_payments_now(session, purchase_id=purchase.id, now=at(9 * DAY))
    await check(shop, orders, 9 * DAY)
    async with shop.sessions.begin() as session:
        await check_purchase_payments_now(session, purchase_id=purchase.id, now=at(9 * DAY))
    assert (await control(shop)).next_retry_at != at(9 * DAY)  # A pause after errors is kept.


@pytest.mark.asyncio
async def test_the_shops_yes_is_read_from_the_order_once(shop: Shop) -> None:  # noqa: F811
    # Notes on the payment are written by the browser, so they do not count.
    await shop.webhook("a", "failed", 0, extra={"notes": {"recovery_contact": "sms"}})
    purchase = await shop.purchase()

    async def channels() -> tuple[RecoveryChannel, ...]:
        async with shop.sessions() as session:
            return await purchase_channels(session, purchase_id=purchase.id, key=KEY)

    assert await channels() == ()
    orders = Orders(payments=(listed(shop),), notes={"recovery_contact": "sms", "name": "Asha"})
    await check(shop, orders, 0.1)  # A new order is read at once.
    assert await channels() == (RecoveryChannel.SMS,)
    await check(shop, orders, 10)
    assert orders.order_reads == 1


@pytest.mark.asyncio
async def test_an_order_without_the_note_gives_no_permission(shop: Shop) -> None:  # noqa: F811
    await shop.webhook("a", "failed", 0)
    await check(shop, Orders(payments=(listed(shop),), notes={"name": "Asha"}), 1)
    purchase = await shop.purchase()
    async with shop.sessions() as session:
        assert await purchase_channels(session, purchase_id=purchase.id, key=KEY) == ()
