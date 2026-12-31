from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.payment import (
    PaymentAttempt,
    PaymentStateTransition,
)
from app.db.models.purchase import Purchase
from app.domain.payments import (
    PaymentLifecycleEvent,
    PaymentState,
    PaymentTransitionDecision,
    PaymentTransitionOutcome,
    PaymentTransitionReason,
    RefundPicture,
    classify_payment_event_reliability,
    decide_payment_transition,
    decide_settled_transition,
)
from app.domain.recovery.contracts import PaymentEvidenceSource, PaymentTruthState
from app.services.payment_locks import lock_payment_after_its_recovery
from app.services.payment_refund_service import hear_refunds
from app.services.payment_truth_service import record_webhook_transition_truth
from app.services.purchase_service import (
    PurchaseConflictError,
    lock_purchase_for_attempt,
    name_the_purchase,
)
from app.services.shop_identity_service import let_the_event_name_the_shop


class PaymentProjectionConflictError(ValueError):
    """Raised when events disagree about immutable payment identity."""


class PaymentMovedOnError(RuntimeError):
    """The payment is further now than this answer of Razorpay, which was asked for before."""


@dataclass(frozen=True, slots=True)
class PaymentProjectionResult:
    payment_attempt_id: UUID
    webhook_event_id: UUID
    state: PaymentState
    state_version: int
    outcome: PaymentTransitionOutcome
    reason: PaymentTransitionReason
    duplicate: bool
    truth_state: PaymentTruthState | None = None
    truth_version: int | None = None


def validate_payment_identity(
    attempt: PaymentAttempt,
    event: PaymentLifecycleEvent,
) -> None:
    if attempt.provider != event.provider:
        raise PaymentProjectionConflictError(
            "Payment provider does not match the existing projection",
        )

    if attempt.provider_payment_id != event.payment_id:
        raise PaymentProjectionConflictError(
            "Payment identifier does not match the existing projection",
        )

    if attempt.amount_minor != event.amount_minor:
        raise PaymentProjectionConflictError(
            "Payment amount does not match the existing projection",
        )

    if attempt.currency != event.currency:
        raise PaymentProjectionConflictError(
            "Payment currency does not match the existing projection",
        )

    if (
        attempt.account_id is not None
        and event.account_id is not None
        and attempt.account_id != event.account_id
    ):
        raise PaymentProjectionConflictError(
            "Payment account does not match the existing projection",
        )

    if (
        attempt.provider_order_id is not None
        and event.order_id is not None
        and attempt.provider_order_id != event.order_id
    ):
        raise PaymentProjectionConflictError(
            "Payment order does not match the existing projection",
        )


def determine_recovery_stop_reason(
    decision: PaymentTransitionDecision,
) -> str | None:
    if not decision.stop_recovery:
        return None

    if decision.late_authorization:
        return "late_authorization"

    return f"state_{decision.next_state.value}"


def apply_applied_transition(
    attempt: PaymentAttempt,
    event: PaymentLifecycleEvent,
    decision: PaymentTransitionDecision,
    *,
    processed_at: datetime,
) -> None:
    attempt.provider_order_id = event.order_id or attempt.provider_order_id
    attempt.method = event.method or attempt.method
    attempt.payment_created_at = min(
        attempt.payment_created_at,
        event.payment_created_at,
    )

    attempt.current_state = decision.next_state.value
    attempt.state_version += 1
    attempt.state_provider_event_id = event.provider_event_id
    attempt.state_webhook_event_id = event.webhook_event_id
    attempt.state_event_created_at = event.event_created_at
    attempt.updated_at = processed_at

    if decision.next_state is PaymentState.FAILED:
        attempt.error_code = event.error_code
        attempt.error_description = event.error_description
        attempt.error_source = event.error_source
        attempt.error_step = event.error_step
        attempt.error_reason = event.error_reason

        attempt.recovery_eligible = True
        attempt.recovery_stopped_at = None
        attempt.recovery_stop_reason = None
        return

    attempt.error_code = None
    attempt.error_description = None
    attempt.error_source = None
    attempt.error_step = None
    attempt.error_reason = None
    attempt.recovery_eligible = False

    if decision.stop_recovery:
        if attempt.recovery_stopped_at is None:
            attempt.recovery_stopped_at = processed_at

        if attempt.recovery_stop_reason is None or decision.late_authorization:
            attempt.recovery_stop_reason = determine_recovery_stop_reason(
                decision,
            )

    if decision.late_authorization:
        attempt.late_authorization_detected_at = event.event_created_at


def apply_refunds(
    attempt: PaymentAttempt,
    refunds: RefundPicture,
    *,
    new_notice: bool,
    processed_at: datetime,
) -> None:
    """Everything that is known about its refunds, worked out anew. It may go up and down."""
    found = (
        refunds.returned_minor,
        refunds.started_minor,
        refunds.unclear_minor,
        refunds.unclear_reason.value if refunds.unclear_reason is not None else None,
    )
    if new_notice or found != (
        attempt.amount_refunded_minor,
        attempt.refund_started_minor,
        attempt.refund_unclear_minor,
        attempt.refund_unclear_reason,
    ):
        attempt.refund_changed_at = processed_at
        attempt.updated_at = processed_at
    (
        attempt.amount_refunded_minor,
        attempt.refund_started_minor,
        attempt.refund_unclear_minor,
        attempt.refund_unclear_reason,
    ) = found
    attempt.refund_said_minor = refunds.said_minor
    attempt.refund_said_at = refunds.said_at


def apply_payment_event_to_projection(
    attempt: PaymentAttempt,
    event: PaymentLifecycleEvent,
    *,
    processed_at: datetime,
    evidence_source: PaymentEvidenceSource = PaymentEvidenceSource.VERIFIED_WEBHOOK,
    refunds: RefundPicture | None = None,
) -> PaymentStateTransition:
    """Apply one normalized event and return its immutable audit record.

    ``refunds`` is what all words about its refunds say together. None: there was never one.
    """
    validate_payment_identity(
        attempt,
        event,
    )

    try:
        current_state = PaymentState(attempt.current_state)
    except ValueError as error:
        raise PaymentProjectionConflictError(
            "Existing payment projection contains an invalid state",
        ) from error

    decision = (
        decide_payment_transition(current_state, event.state)
        if refunds is None
        else decide_settled_transition(current_state, event.state, is_refunded=refunds.is_refunded)
    )
    reliability = classify_payment_event_reliability(
        evidence_source=evidence_source.value,
        transition_reason=decision.reason,
        event_created_at=event.event_created_at,
        processed_at=processed_at,
    )

    # The shop's purchase number and our own marker are facts about the payment, not
    # about one event, so the first one seen is kept.
    attempt.merchant_reference = attempt.merchant_reference or event.merchant_reference
    attempt.recovery_action_id = attempt.recovery_action_id or event.recovery_action_id
    if evidence_source in (
        PaymentEvidenceSource.VERIFIED_WEBHOOK,
        PaymentEvidenceSource.PROVIDER_PAYMENT_API,
    ):
        # So is the shop, also when the event changes no state. A signed event names it. An answer
        # names it only where it is proven that it is about the account of our own key.
        attempt.account_id = attempt.account_id or event.account_id
    if refunds is not None:
        apply_refunds(
            attempt, refunds, new_notice=event.refund is not None, processed_at=processed_at
        )

    if decision.applied:
        apply_applied_transition(
            attempt,
            event,
            decision,
            processed_at=processed_at,
        )

    return PaymentStateTransition(
        payment_attempt_id=attempt.id,
        webhook_event_id=event.webhook_event_id,
        provider_event_id=event.provider_event_id,
        event_type=event.event_type,
        previous_state=decision.previous_state.value,
        incoming_state=event.state.value,
        resulting_state=decision.next_state.value,
        resulting_version=attempt.state_version,
        outcome=decision.outcome.value,
        reason=decision.reason.value,
        evidence_source=reliability.evidence_source,
        delivery_classification=reliability.classification.value,
        delivery_latency_ms=reliability.delivery_latency_ms,
        late_authorization=decision.late_authorization,
        stop_recovery=decision.stop_recovery,
        event_created_at=event.event_created_at,
        processed_at=processed_at,
    )


def result_from_transition(
    transition: PaymentStateTransition,
    *,
    duplicate: bool,
) -> PaymentProjectionResult:
    try:
        state = PaymentState(transition.resulting_state)
        outcome = PaymentTransitionOutcome(transition.outcome)
        reason = PaymentTransitionReason(transition.reason)
    except ValueError as error:
        raise PaymentProjectionConflictError(
            "Stored payment transition contains an invalid value",
        ) from error

    return PaymentProjectionResult(
        payment_attempt_id=transition.payment_attempt_id,
        webhook_event_id=transition.webhook_event_id,
        state=state,
        state_version=transition.resulting_version,
        outcome=outcome,
        reason=reason,
        duplicate=duplicate,
    )


async def find_existing_transition(
    session: AsyncSession,
    webhook_event_id: UUID,
) -> PaymentStateTransition | None:
    statement = select(PaymentStateTransition).where(
        PaymentStateTransition.webhook_event_id == webhook_event_id,
    )
    result = await session.execute(statement)
    return result.scalar_one_or_none()


async def create_payment_attempt_if_missing(
    session: AsyncSession,
    event: PaymentLifecycleEvent,
    *,
    processed_at: datetime,
) -> None:
    statement = (
        insert(PaymentAttempt)
        .values(
            id=uuid4(),
            provider=event.provider,
            provider_payment_id=event.payment_id,
            account_id=event.account_id,
            provider_order_id=event.order_id,
            amount_minor=event.amount_minor,
            currency=event.currency,
            method=event.method,
            payment_created_at=event.payment_created_at,
            current_state=PaymentState.UNKNOWN.value,
            state_version=0,
            state_provider_event_id=event.provider_event_id,
            state_webhook_event_id=event.webhook_event_id,
            state_event_created_at=event.event_created_at,
            error_code=None,
            error_description=None,
            error_source=None,
            error_step=None,
            error_reason=None,
            recovery_eligible=False,
            recovery_stopped_at=None,
            recovery_stop_reason=None,
            late_authorization_detected_at=None,
            created_at=processed_at,
            updated_at=processed_at,
        )
        .on_conflict_do_nothing(
            constraint="uq_payment_attempts_provider_payment_id",
        )
    )

    await session.execute(statement)


async def lock_payment_attempt(
    session: AsyncSession,
    event: PaymentLifecycleEvent,
) -> PaymentAttempt:
    statement = (
        select(PaymentAttempt)
        .where(
            PaymentAttempt.provider == event.provider,
            PaymentAttempt.provider_payment_id == event.payment_id,
        )
        .with_for_update()
        # The lock may have been given back and taken again in this session.
        .execution_options(populate_existing=True)
    )

    result = await session.execute(statement)
    return result.scalar_one()


async def _name_the_shop_of_the_purchase(
    session: AsyncSession,
    purchase: Purchase,
    account_id: str,
    *,
    first_named: bool,
    named_at: datetime,
) -> None:
    """An order that was joined before its shop was known: its purchase learns the shop as well.

    ``first_named``: this event is the first that names a shop for the payment. It is refused when
    the purchase belongs to another one.
    """
    while purchase.joined_into_id is not None:
        purchase = await session.get_one(
            Purchase, purchase.joined_into_id, with_for_update=True, populate_existing=True
        )
    if first_named and purchase.account_id not in (None, account_id):
        raise PaymentProjectionConflictError("Payment account does not match its purchase")
    await name_the_purchase(session, purchase, account_id, named_at=named_at)


async def learn_the_shop(
    session: AsyncSession, attempt: PaymentAttempt, account_id: str | None, *, learned_at: datetime
) -> None:
    """Put a stored payment into its purchase again, with the shop that is proven for it, if any.

    The caller holds the lock of the payment.
    """
    attempt.account_id = attempt.account_id or account_id
    purchase = await lock_purchase_for_attempt(session, attempt, observed_at=learned_at)
    if account_id is not None:
        await _name_the_shop_of_the_purchase(
            session, purchase, account_id, first_named=False, named_at=learned_at
        )


async def project_payment_lifecycle_event(
    session: AsyncSession,
    event: PaymentLifecycleEvent,
    *,
    processed_at: datetime,
    evidence_content_sha256: str | None = None,
    evidence_source: PaymentEvidenceSource = PaymentEvidenceSource.VERIFIED_WEBHOOK,
    asked_at_version: int | None = None,
) -> PaymentProjectionResult:
    """
    Persist one payment event exactly once.

    ``asked_at_version`` is for an answer of Razorpay: the version of the payment when the question
    left, 0 if it was not stored. If the payment moved on since and the answer is behind it,
    PaymentMovedOnError is raised. An answer that is ahead counts, whatever came first.

    The caller owns the surrounding transaction and must commit or roll back. After a
    PaymentProjectionConflictError it has to undo what was written here, for example with a
    savepoint: some refusals are only known after the payment was stored.
    """
    existing_transition = await find_existing_transition(
        session,
        event.webhook_event_id,
    )

    if existing_transition is not None:
        return result_from_transition(
            existing_transition,
            duplicate=True,
        )

    async def lock_payment() -> PaymentAttempt:
        if (
            event.account_id is not None
            and evidence_source is PaymentEvidenceSource.VERIFIED_WEBHOOK
        ):
            await let_the_event_name_the_shop(
                session,
                provider=event.provider,
                reference=event.order_id or event.payment_id,
                account_id=event.account_id,
                named_at=processed_at,
            )
        await create_payment_attempt_if_missing(session, event, processed_at=processed_at)
        return await lock_payment_attempt(session, event)

    attempt = await lock_payment_after_its_recovery(
        session,
        provider=event.provider,
        provider_payment_id=event.payment_id,
        provider_order_id=event.order_id,
        lock_payment=lock_payment,
    )
    assert attempt is not None

    existing_transition = await find_existing_transition(
        session,
        event.webhook_event_id,
    )

    if existing_transition is not None:
        return result_from_transition(
            existing_transition,
            duplicate=True,
        )

    if (
        asked_at_version is not None
        and attempt.state_version != asked_at_version
        and decide_payment_transition(PaymentState(attempt.current_state), event.state).reason
        in (PaymentTransitionReason.REGRESSION_BLOCKED, PaymentTransitionReason.TERMINAL_STATE)
    ):
        raise PaymentMovedOnError("The payment moved on while Razorpay was asked")

    # Before a refund is stored: one of another shop must leave nothing behind.
    validate_payment_identity(attempt, event)
    first_named = event.account_id is not None and (
        attempt.account_id is None or attempt.purchase_id is None
    )
    refunds = await hear_refunds(
        session, attempt, event, heard_at=processed_at, evidence_source=evidence_source
    )
    transition = apply_payment_event_to_projection(
        attempt,
        event,
        processed_at=processed_at,
        evidence_source=evidence_source,
        refunds=refunds,
    )

    session.add(transition)
    await session.flush()

    try:
        purchase = await lock_purchase_for_attempt(
            session,
            attempt,
            observed_at=processed_at,
        )
    except PurchaseConflictError as error:
        raise PaymentProjectionConflictError(str(error)) from error
    if attempt.account_id is not None and (
        first_named or purchase.account_id is None or purchase.joined_into_id is not None
    ):
        await _name_the_shop_of_the_purchase(
            session, purchase, attempt.account_id, first_named=first_named, named_at=processed_at
        )

    truth = await record_webhook_transition_truth(
        session,
        payment_attempt=attempt,
        event=event,
        transition=transition,
        observed_at=processed_at,
        content_sha256=evidence_content_sha256,
        evidence_source=evidence_source,
    )

    return replace(
        result_from_transition(
            transition,
            duplicate=False,
        ),
        truth_state=PaymentTruthState(truth.snapshot.state),
        truth_version=truth.snapshot.version,
    )
