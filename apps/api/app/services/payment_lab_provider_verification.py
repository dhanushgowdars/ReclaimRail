"""Provider API fallback for Payment Lab evidence when a webhook is delayed.

The fallback is deliberately server-side and records its source in the durable
provider event payload. It never accepts a browser callback as payment truth.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models.payment_lab import PaymentLabRun, PaymentLabRunStatus
from app.domain.payments import PROVIDER_API_EVIDENCE_LABEL
from app.integrations.razorpay.orders import RazorpayOrderProvider
from app.services.payment_check_service import answer_in_time
from app.services.payment_projector import PaymentMovedOnError
from app.services.payment_truth_reconciliation import project_provider_payment, versions_of_order
from app.services.payment_webhook_processor import PaymentWebhookDisposition

SessionFactory = async_sessionmaker[AsyncSession]
PROVIDER_API_EVIDENCE_SOURCE = PROVIDER_API_EVIDENCE_LABEL
VERIFY_AFTER = timedelta(seconds=15)
VERIFIABLE_RUN_STATUSES = (
    PaymentLabRunStatus.CHECKOUT_READY.value,
    PaymentLabRunStatus.PAYMENT_ATTEMPTED.value,
    PaymentLabRunStatus.RECOVERY_RUNNING.value,
)


@dataclass(frozen=True, slots=True)
class ProviderVerificationResult:
    checked: int
    projected: int
    no_payment_yet: int
    failures: int


async def _candidate_ids(
    session: AsyncSession,
    *,
    reference_time: datetime,
    batch_size: int,
) -> tuple[UUID, ...]:
    result = await session.execute(
        select(PaymentLabRun.id)
        .where(
            PaymentLabRun.status.in_(VERIFIABLE_RUN_STATUSES),
            PaymentLabRun.provider_order_id.is_not(None),
            # Before an attempt exists, an expired checkout cannot gain new
            # payment evidence. Once any attempt exists, keep reconciling it:
            # a later provider state may be missing from webhook delivery.
            or_(
                PaymentLabRun.payment_attempt_id.is_not(None),
                PaymentLabRun.checkout_expires_at > reference_time,
            ),
            or_(
                PaymentLabRun.provider_evidence_checked_at.is_(None),
                PaymentLabRun.provider_evidence_checked_at <= reference_time - VERIFY_AFTER,
            ),
        )
        .order_by(PaymentLabRun.created_at)
        .limit(batch_size),
    )
    return tuple(result.scalars())


async def _verify_one(
    session: AsyncSession,
    *,
    payment_lab_run_id: UUID,
    provider: RazorpayOrderProvider,
    reference_time: datetime,
    own_account_id: str | None = None,
) -> str:
    """Ask about one run. No lock is held while Razorpay is asked, and each payment is stored in a
    transaction of its own, so that its locks are taken in the order of the whole application."""
    result = await session.execute(
        select(PaymentLabRun).where(PaymentLabRun.id == payment_lab_run_id).with_for_update(),
    )
    run = result.scalar_one_or_none()
    if run is None or run.status not in VERIFIABLE_RUN_STATUSES or run.provider_order_id is None:
        return "skipped"
    if (
        run.provider_evidence_checked_at is not None
        and run.provider_evidence_checked_at > reference_time - VERIFY_AFTER
    ):
        # Another worker took this question while we waited for the run.
        return "skipped"
    order_id, amount_minor, currency = run.provider_order_id, run.amount_minor, run.currency
    versions = await versions_of_order(session, provider="razorpay", provider_order_id=order_id)
    # Stored before the question, so that two workers do not ask it together.
    run.provider_evidence_checked_at = reference_time
    await session.commit()
    session.expunge_all()

    payments = await answer_in_time(provider.fetch_order_payments(order_id))

    matching = tuple(
        payment
        for payment in payments
        if payment.order_id == order_id
        and payment.amount_minor == amount_minor
        and payment.currency == currency
    )
    if not matching:
        return "no_payment"

    # The customer may have tried more than once, so an older failure must not hide
    # a newer success, and a newer failure must not hide an older success.
    projected = False
    for payment in sorted(
        matching,
        key=lambda item: (item.provider_created_at, item.payment_id),
    ):
        try:
            async with session.begin():
                result_for_payment = await project_provider_payment(
                    session,
                    payment=payment,
                    observed_at=reference_time,
                    own_account_id=own_account_id,
                    asked_at_version=versions.get(payment.payment_id, 0),
                )
        except PaymentMovedOnError:
            # An event was stored meanwhile. The next question gets a newer answer.
            continue
        finally:
            session.expunge_all()
        if (
            result_for_payment is not None
            and result_for_payment.disposition is PaymentWebhookDisposition.PROJECTED
        ):
            projected = True

    return "projected" if projected else "already_current"


async def _remember_the_question(
    session_factory: SessionFactory, run_id: UUID, asked_at: datetime
) -> None:
    async with session_factory() as session:
        await session.execute(
            update(PaymentLabRun)
            .where(
                PaymentLabRun.id == run_id,
                or_(
                    PaymentLabRun.provider_evidence_checked_at.is_(None),
                    PaymentLabRun.provider_evidence_checked_at < asked_at,
                ),
            )
            .values(provider_evidence_checked_at=asked_at)
        )
        await session.commit()


async def verify_payment_lab_provider_evidence_batch(
    session_factory: SessionFactory,
    *,
    provider: RazorpayOrderProvider,
    reference_time: datetime,
    batch_size: int,
    own_account_id: str | None = None,
) -> ProviderVerificationResult:
    if reference_time.tzinfo is None or reference_time.utcoffset() is None:
        raise ValueError("Provider verification time must be timezone-aware")
    if not 1 <= batch_size <= 100:
        raise ValueError("Provider verification batch size must be between 1 and 100")

    async with session_factory() as session:
        candidate_ids = await _candidate_ids(
            session,
            reference_time=reference_time,
            batch_size=batch_size,
        )

    projected = no_payment_yet = failures = 0
    for run_id in candidate_ids:
        try:
            async with session_factory() as session:
                outcome = await _verify_one(
                    session,
                    payment_lab_run_id=run_id,
                    provider=provider,
                    reference_time=reference_time,
                    own_account_id=own_account_id,
                )
        except Exception:
            # A question that failed was asked too. Without its time the next round, a second later,
            # would ask again, also while Razorpay answers "too many requests" (T-176).
            failures += 1
            await _remember_the_question(session_factory, run_id, reference_time)
            continue
        if outcome == "projected":
            projected += 1
        elif outcome == "no_payment":
            no_payment_yet += 1

    return ProviderVerificationResult(
        checked=len(candidate_ids),
        projected=projected,
        no_payment_yet=no_payment_yet,
        failures=failures,
    )
