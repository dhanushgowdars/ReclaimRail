"""The diagnosis of stored purchases, against PostgreSQL. Razorpay is a small stand-in."""

from datetime import timedelta
from typing import cast
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, select, text, update

from app.db.models.incident import RevenueIncident
from app.db.models.order_registration import OrderRegistration
from app.db.models.payment import PaymentAttempt
from app.db.models.webhook import WebhookEvent
from app.domain.incidents.downtime import (
    DowntimeSeverity,
    DowntimeStatus,
    Instrument,
    NoticeOrigin,
    ProviderDowntime,
    apply_notice,
)
from app.domain.incidents.fusion import OutageBasis, fuse
from app.domain.payments import PaymentState
from app.domain.payments.diagnosis import FailureCause, Gap
from app.domain.payments.failures import FailureClass
from app.domain.payments.sequence import Answer, AnswerReason, Fact, ProviderRead
from app.domain.purchase_investigation.facts import ForeignEvidenceError
from app.integrations.razorpay.orders import (
    RazorpayOrderPayment,
    RazorpayOrderProvider,
    RazorpayOrderProviderError,
    RazorpayProviderFailureKind,
)
from app.services.payment_diagnosis_service import (
    PaymentDiagnosis,
    diagnose_purchase_payments,
    load_payment_sequence,
)
from app.services.payment_truth_reconciliation import _reconcile_one
from app.services.provider_downtime_service import load_own_signals
from tests.test_purchase_recovery_integration import AMOUNT, FakeOrders, Shop, at, shop

__all__ = ["shop"]

NETBANKING: dict[str, object] = {
    "method": "netbanking",
    "bank": "HDFC",
    "error_code": "GATEWAY_ERROR",
    "error_reason": "payment_failed",
}


class SilentOrders(FakeOrders):
    async def fetch_order_payments(self, order_id: str) -> tuple[RazorpayOrderPayment, ...]:
        raise RazorpayOrderProviderError(
            "slow", retryable=True, kind=RazorpayProviderFailureKind.READ_TIMEOUT
        )


async def ask_razorpay(
    shop: Shop, name: str, reason: str | None, *, minute: float = 10, silent: bool = False
) -> None:
    answer = RazorpayOrderPayment.model_validate(
        {
            "id": shop.payment_id(name),
            "amount": AMOUNT,
            "currency": "INR",
            "status": "failed",
            "order_id": shop.order_id,
            "method": "upi",
            "created_at": int(at(0).timestamp()),
            "error_code": "BAD_REQUEST_ERROR",
            "error_reason": reason,
        }
    )
    attempt = await shop.attempt(name)
    async with shop.sessions() as session:
        await _reconcile_one(
            session,
            attempt_id=attempt.id,
            provider=cast(
                RazorpayOrderProvider, SilentOrders(()) if silent else FakeOrders((answer,))
            ),
            reference_time=at(minute),
        )


async def diagnose(
    shop: Shop, minute: float = 60, *downtimes: ProviderDowntime
) -> PaymentDiagnosis:
    purchase = await shop.purchase()
    async with shop.sessions() as session:
        return await diagnose_purchase_payments(
            session, purchase_id=purchase.id, as_of=at(minute), downtimes=downtimes
        )


async def report_order(shop: Shop, minute: float, *, read: float | None) -> str:
    purchase, order_id = await shop.purchase(), f"order_n{shop.order_id[-20:]}"
    async with shop.sessions.begin() as session:
        session.add(
            OrderRegistration(
                provider="razorpay",
                account_id=shop.account_id,
                provider_order_id=order_id,
                merchant_reference=f"A-{shop.order_id[-20:]}",
                amount_minor=AMOUNT,
                currency="INR",
                status="verified",
                purchase_id=purchase.id,
                registered_at=at(minute),
                verified_at=at(minute),
                payments_checked_at=at(read) if read is not None else None,
                checking_since=at(minute),
                updated_at=at(minute),
            )
        )
    return order_id


def down(bank: str = "hdfc", **changes: object) -> ProviderDowntime:
    values: dict[str, object] = {
        "downtime_id": "down_1",
        "method": "netbanking",
        "instrument": Instrument(bank=bank),
        "status": DowntimeStatus.STARTED,
        "severity": DowntimeSeverity.HIGH,
        "scheduled": False,
        "begins_at": at(-10),
        "ends_at": None,
        "updated_at": at(-10),
        "confirmed_at": at(5),
        "origin": NoticeOrigin.PROVIDER_TEST_MODE,
    }
    return ProviderDowntime(**(values | changes))  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_the_cause_is_still_known_after_a_late_success(shop: Shop) -> None:
    await shop.webhook("a", "failed", 0)
    await shop.webhook("a", "captured", 5)
    assert (await shop.attempt("a")).error_reason is None, "the attempt itself forgot it"

    found = await diagnose(shop)

    assert found.diagnosis.answer is Answer.KNOWN_CAUSE
    assert found.diagnosis.causes == (FailureCause.WRONG_DETAILS,)
    assert found.records["attempt-1"] == shop.payment_id("a")
    assert found.records["attempt-1/report-1"].startswith("evt_")
    assert found.diagnosis.purchase is not None and found.diagnosis.purchase.money is not None
    money = found.diagnosis.purchase.money
    assert money.state is PaymentState.CAPTURED and money.failure_class is None
    assert money.truth_version is not None


@pytest.mark.asyncio
async def test_made_up_payments_are_labelled(shop: Shop) -> None:
    await shop.webhook("a", "failed", 0)
    assert not (await diagnose(shop)).simulated
    async with shop.sessions.begin() as session:
        event = await session.scalar(
            select(WebhookEvent).where(WebhookEvent.account_id == shop.account_id)
        )
        assert event is not None
        event.payload = event.payload | {"reclaimrail_evidence_source": "controlled_synthetic"}
    assert (await diagnose(shop)).simulated


@pytest.mark.asyncio
async def test_the_money_beside_a_failed_try_is_copied_from_the_truth(shop: Shop) -> None:
    await shop.webhook("a", "failed", 0)
    purchase = (await diagnose(shop)).diagnosis.purchase
    assert purchase is not None and purchase.money is not None
    assert purchase.money.state is PaymentState.FAILED
    assert purchase.money.failure_class is FailureClass.DEFINITE


@pytest.mark.asyncio
async def test_a_later_answer_of_razorpay_brings_the_missing_reason(shop: Shop) -> None:
    await shop.webhook("a", "failed", 0, extra={"error_reason": None})
    before = (await diagnose(shop)).diagnosis
    assert before.reason is AnswerReason.REASON_NOT_ASKED_FOR

    await ask_razorpay(shop, "a", "insufficient_funds")

    after = (await diagnose(shop)).diagnosis
    assert after.causes == (FailureCause.INSUFFICIENT_FUNDS,)
    assert after.answer is Answer.KNOWN_CAUSE and Gap.REPORTS_DISAGREE not in after.gaps


@pytest.mark.asyncio
async def test_an_answer_that_contradicts_the_event_leaves_both_causes(shop: Shop) -> None:
    await shop.webhook("a", "failed", 0)
    await ask_razorpay(shop, "a", "insufficient_funds")

    found = (await diagnose(shop)).diagnosis

    assert found.reason is AnswerReason.REPORTS_DISAGREE
    assert set(found.causes) == {FailureCause.WRONG_DETAILS, FailureCause.INSUFFICIENT_FUNDS}
    assert {fact.value for fact in found.based_on} >= {"incorrect_pin", "insufficient_funds"}


@pytest.mark.asyncio
async def test_a_silent_razorpay_is_missing_evidence_and_not_an_answer(shop: Shop) -> None:
    await shop.webhook("a", "failed", 0, extra={"error_reason": None})
    await ask_razorpay(shop, "a", None, silent=True)

    found = (await diagnose(shop)).diagnosis
    assert (found.answer, found.reason) == (Answer.EVIDENCE_MISSING, AnswerReason.PROVIDER_SILENT)

    # The answer came, and it holds no reason. Now nobody can know it.
    await ask_razorpay(shop, "a", None, minute=300)
    assert (await diagnose(shop, 301)).diagnosis.reason is AnswerReason.PROVIDER_GAVE_NO_REASON


@pytest.mark.asyncio
async def test_a_newer_reported_order_must_be_read_first(shop: Shop) -> None:
    await shop.webhook("a", "failed", 0)
    order_id = await report_order(shop, 20, read=None)

    found = await diagnose(shop)
    assert found.diagnosis.reason is AnswerReason.NEWER_ORDER_NOT_READ
    assert found.diagnosis.based_on == (Fact("order-2", "payments_read", "no"),)
    assert found.records["order-2"] == order_id
    # We did not know of this order before minute 20.
    assert (await diagnose(shop, 19)).diagnosis.answer is Answer.KNOWN_CAUSE

    async with shop.sessions.begin() as session:
        await session.execute(
            update(OrderRegistration)
            .where(OrderRegistration.provider_order_id == order_id)
            .values(payments_checked_at=at(25))
        )
    assert (await diagnose(shop)).diagnosis.answer is Answer.KNOWN_CAUSE


@pytest.mark.asyncio
async def test_an_order_whose_question_is_closed_waits_for_nobody(shop: Shop) -> None:
    await shop.webhook("a", "failed", 0)
    order_id = await report_order(shop, 20, read=None)

    async def change(**values: object) -> None:
        async with shop.sessions.begin() as session:
            await session.execute(
                update(OrderRegistration)
                .where(OrderRegistration.provider_order_id == order_id)
                .values(**values)
            )

    # The checks ended without an answer, and a person closed the question.
    review = {"review_opened_at": at(30), "reviewed_at": at(40), "reviewed_by": "owner"}
    await change(review_reason="checks_ended", **review)
    found = (await diagnose(shop)).diagnosis
    assert found.answer is Answer.EVIDENCE_MISSING
    assert found.reason is AnswerReason.NEWER_ORDER_STAYS_UNREAD

    # Razorpay does not know this order, so nobody can have paid on it.
    await change(
        status="refused",
        verified_at=None,
        review_reason="order_not_found",
        reviewed_at=None,
        reviewed_by=None,
    )
    assert (await diagnose(shop)).diagnosis.answer is Answer.KNOWN_CAUSE


@pytest.mark.asyncio
async def test_an_order_that_is_reported_late_is_not_newer_than_its_payment(shop: Shop) -> None:
    await shop.webhook("a", "failed", 0)
    order_id = await report_order(shop, 20, read=None)
    await shop.webhook("b", "failed", 10, order_id=order_id, extra={"error_reason": "card_expired"})
    async with shop.sessions.begin() as session:
        await session.execute(
            update(PaymentAttempt)
            .where(PaymentAttempt.provider_payment_id == shop.payment_id("b"))
            .values(purchase_id=(await shop.purchase()).id)
        )
    found = (await diagnose(shop)).diagnosis
    assert found.about == "attempt-2" and found.causes == (FailureCause.INSTRUMENT_UNUSABLE,)


@pytest.mark.asyncio
async def test_a_notice_for_the_same_bank_at_that_time_is_a_hypothesis(shop: Shop) -> None:
    await shop.webhook("a", "failed", 0, extra=NETBANKING)
    await ask_razorpay(shop, "a", "payment_failed")

    assert (await diagnose(shop)).diagnosis.answer is Answer.CANNOT_BE_KNOWN
    found = await diagnose(shop, 60, down(), down("icic", downtime_id="down_2"))

    assert found.diagnosis.answer is Answer.HYPOTHESIS
    assert found.diagnosis.causes == (FailureCause.BANK_OR_APP_DOWN,)
    assert found.records["attempt-1/downtime-1"] == down().evidence_id
    for other in (
        down("icic"),
        down(begins_at=at(1), updated_at=at(1)),
        down(account_id="acc_of_another_shop"),
        down(origin=NoticeOrigin.REPLAY),
    ):
        found = await diagnose(shop, 60, other)
        assert found.diagnosis.answer is Answer.CANNOT_BE_KNOWN


@pytest.mark.asyncio
async def test_the_outage_counts_as_bad_as_it_was_then(shop: Shop) -> None:
    await shop.webhook("a", "failed", 0, extra=NETBANKING)
    await ask_razorpay(shop, "a", "payment_failed")
    low, high = DowntimeSeverity.LOW, DowntimeSeverity.HIGH

    better, _ = apply_notice(down(), down(severity=low, updated_at=at(20)))
    assert better.severity is low
    assert (await diagnose(shop, 60, better)).diagnosis.answer is Answer.HYPOTHESIS

    worse, _ = apply_notice(down(severity=low), down(severity=high, updated_at=at(20)))
    assert (await diagnose(shop, 60, worse)).diagnosis.answer is Answer.CANNOT_BE_KNOWN

    with pytest.raises(ValueError, match="once"):
        await diagnose(shop, 60, down(), down())


@pytest.mark.asyncio
async def test_no_contact_of_the_customer_gets_into_a_sequence(shop: Shop) -> None:
    await shop.webhook(
        "a",
        "failed",
        0,
        extra={
            "vpa": "private.name@oksbi",
            "email": "private@example.com",
            "contact": "+919876543210",
            "error_description": "private text",
        },
    )
    purchase = await shop.purchase()
    async with shop.sessions() as session:
        stored = await load_payment_sequence(session, purchase_id=purchase.id, as_of=at(60))
    shown = repr(stored)
    assert "private" not in shown and "9876543210" not in shown
    assert shop.payment_id("a") not in shown and shop.order_id not in shown
    assert stored.sequence.attempts[0].provider_read is ProviderRead.NOT_ASKED


@pytest.mark.asyncio
async def test_a_record_of_another_shop_gives_nothing_at_all(shop: Shop) -> None:
    await shop.webhook("a", "failed", 0)
    for table, column in ((PaymentAttempt, "account"), (WebhookEvent, "event")):
        where = (
            PaymentAttempt.provider_payment_id == shop.payment_id("a")
            if table is PaymentAttempt
            else WebhookEvent.account_id == shop.account_id
        )
        async with shop.sessions() as session:
            await session.execute(update(table).where(where).values(account_id="acc_other"))
            purchase_id = (await shop.purchase()).id
            with pytest.raises(ForeignEvidenceError, match=column if column == "event" else "shop"):
                await diagnose_purchase_payments(session, purchase_id=purchase_id, as_of=at(60))
            await session.rollback()


@pytest.mark.asyncio
async def test_reading_writes_nothing_and_needs_a_purchase(shop: Shop) -> None:
    await shop.webhook("a", "failed", 0)
    purchase = await shop.purchase()
    async with shop.sessions() as session:
        await session.execute(text("SET TRANSACTION READ ONLY"))
        await diagnose_purchase_payments(session, purchase_id=purchase.id, as_of=at(60))
        assert not session.new and not session.dirty and not session.deleted
        with pytest.raises(LookupError):
            await diagnose_purchase_payments(session, purchase_id=uuid4(), as_of=at(60))
        with pytest.raises(ValueError, match="time zone"):
            await diagnose_purchase_payments(
                session, purchase_id=purchase.id, as_of=at(60).replace(tzinfo=None)
            )


@pytest.mark.asyncio
async def test_our_own_outage_joins_the_notice_of_the_same_bank(shop: Shop) -> None:
    now, ids = at(20), [uuid4(), uuid4()]

    def measured(number: int, scope: str, dimension: str) -> RevenueIncident:
        return RevenueIncident(
            id=ids[number],
            fingerprint=f"diagnosis-{ids[number].hex}",
            scope=scope,
            dimension_value=dimension,
            account_id=shop.account_id,
            currency="INR",
            status="open",
            severity="high",
            evidence_kind="provider_events",
            total_attempts=40,
            failed_attempts=30,
            total_amount_minor=1000,
            revenue_at_risk_minor=500,
            failure_rate=0.75,
            baseline_failure_rate=0.05,
            absolute_uplift=0.7,
            robust_z_score=9,
            reason_codes=[],
            evidence={},
            confidence=0.9,
            occurrence_count=1,
            first_detected_at=now - timedelta(minutes=5),
            last_detected_at=now,
            current_window_start=now - timedelta(minutes=10),
            current_window_end=now,
        )

    async with shop.sessions.begin() as session:
        session.add(measured(0, "bank", "netbanking:hdfc"))
        session.add(measured(1, "error_signature", "netbanking:payment_failed"))
    try:
        async with shop.sessions() as session:
            own = await load_own_signals(session, now=now, account_id=shop.account_id)
            later = await load_own_signals(
                session, now=now + timedelta(hours=2), account_id=shop.account_id
            )
            count = await session.scalar(
                select(func.count())
                .select_from(RevenueIncident)
                .where(RevenueIncident.account_id == shop.account_id)
            )
        assert count == 2 and later == ()
        mine = [item for item in own if item.account_id == shop.account_id]
        assert [(item.method, item.bank) for item in mine] == [("netbanking", "hdfc")]
        (outage,) = fuse([down(confirmed_at=now)], mine, now=now)
        assert outage.basis is OutageBasis.BOTH
    finally:
        async with shop.sessions.begin() as session:
            await session.execute(delete(RevenueIncident).where(RevenueIncident.id.in_(ids)))
