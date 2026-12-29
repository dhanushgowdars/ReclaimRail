from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Final
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models.payment import PaymentAttempt
from app.db.models.purchase import PurchasePaidSource
from app.db.models.recovery import (
    RecoveryAction,
    RecoveryActionStatus,
    RecoveryApproval,
    RecoveryApprovalStatus,
    RecoveryAuditActor,
    RecoveryAuditEvent,
    RecoveryCase,
)
from app.domain.payments import STOP_RECOVERY_STATES, PaymentState
from app.domain.recovery import RecoveryActionType, RecoveryCaseStatus
from app.integrations.razorpay.payment_links import (
    RazorpayPaymentLink,
    RazorpayPaymentLinkProvider,
    RazorpayPaymentLinkProviderError,
    RazorpayPaymentLinkStatus,
)
from app.services.link_withdrawal import (
    DEADLINE_EVENT,
    LINK_SEARCH_DELAYS,
    SAID_BY_THE_SHOP,
    action_of_unrecorded_link,
    lost_link_is_searched,
)
from app.services.purchase_service import (
    DEADLINE_REASONS,
    attach_recovery_link_order,
    lock_purchase_for_attempt,
    name_double_payment,
    purchase_blocks_recovery,
    purchase_paid_by_other_payment,
    record_purchase_success,
)
from app.services.recovery_action_executor import (
    DEFAULT_ACTION_CLAIM_TIMEOUT,
    DEFAULT_PAYMENT_LINK_LIFETIME,
    LINK_CONFIRMED_ABSENT_BY_PERSON,
    payment_link_reference,
)
from app.services.recovery_approval_service import RecoveryApprovalInvalidation
from app.services.recovery_audit_store import (
    RecoveryAuditAppendRequest,
    append_recovery_audit_event,
)

SessionFactory = async_sessionmaker[AsyncSession]

DEFAULT_COMPENSATION_RETRY_DELAY = timedelta(minutes=1)
# After the quick searches, an unconfirmed link is looked for until it would have expired.
UNCONFIRMED_LINK_SEARCH_INTERVAL = timedelta(hours=1)
CANCELLATION_FAILED_EVENT: Final = "action.payment_link.cancellation_failed"
POSSIBLE_DOUBLE_PAYMENT_REASON = "possible_duplicate_payment_requires_review"

PENDING_RECOVERY_ACTION_STATUSES = frozenset(
    {
        RecoveryActionStatus.APPROVAL_REQUIRED.value,
        RecoveryActionStatus.ALLOWED.value,
        RecoveryActionStatus.SCHEDULED.value,
        RecoveryActionStatus.EXECUTING.value,
        RecoveryActionStatus.NEEDS_CHECK.value,
        RecoveryActionStatus.FAILED.value,
    },
)


OPEN_APPROVAL_STATUSES = (
    RecoveryApprovalStatus.PENDING.value,
    RecoveryApprovalStatus.APPROVED.value,
)


class RecoveryCompensationDisposition(StrEnum):
    CANCELLED = "cancelled"
    ALREADY_CANCELLED = "already_cancelled"
    ESCALATED = "escalated"
    # A link request is still in flight; the guard looks again when it settles.
    DEFERRED = "deferred"
    # The successful payment was made on the recovery link itself.
    RECOVERY_PAYMENT = "recovery_payment"


class RecoveryCompensationCaseNotFoundError(LookupError):
    pass


class RecoveryCompensationPaymentNotFoundError(LookupError):
    pass


class RecoveryCompensationPaymentLinkActionNotFoundError(LookupError):
    pass


class RecoveryCompensationNotRequiredError(ValueError):
    pass


class RecoveryCompensationProviderFailure(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        retryable: bool,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class PreparedRecoveryCompensation:
    recovery_case_id: UUID
    payment_attempt_id: UUID
    payment_link_action_id: UUID
    # None when a link request was sent but its answer was never stored.
    payment_link_id: str | None
    reference_id: str


@dataclass(frozen=True, slots=True)
class RecoveryCompensationResult:
    recovery_case_id: UUID
    disposition: RecoveryCompensationDisposition
    payment_link_id: str | None
    provider_status: RazorpayPaymentLinkStatus | None


@dataclass(frozen=True, slots=True)
class RecoveryCompensationPreparation:
    prepared: PreparedRecoveryCompensation | None = None
    terminal_result: RecoveryCompensationResult | None = None

    def __post_init__(self) -> None:
        if (self.prepared is None) == (self.terminal_result is None):
            raise ValueError(
                "Compensation preparation requires exactly one result",
            )


def _require_timezone_aware(value: datetime) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(
            "Recovery compensation time must be timezone-aware",
        )


def _payment_requires_recovery_stop(
    payment_attempt: PaymentAttempt,
) -> bool:
    try:
        payment_state = PaymentState(
            payment_attempt.current_state,
        )
    except ValueError as error:
        raise RecoveryCompensationNotRequiredError(
            "Payment projection contains an invalid state",
        ) from error

    return (
        payment_state in STOP_RECOVERY_STATES
        or payment_attempt.late_authorization_detected_at is not None
    )


async def lock_actions_before_case(session: AsyncSession, recovery_case_id: UUID) -> None:
    """Take locks in the application-wide order: approval, action, then case."""
    await session.execute(
        select(RecoveryApproval.id)
        .where(
            RecoveryApproval.recovery_case_id == recovery_case_id,
            RecoveryApproval.status.in_(OPEN_APPROVAL_STATUSES),
        )
        .order_by(RecoveryApproval.id)
        .with_for_update(),
    )
    await session.execute(
        select(RecoveryAction.id)
        .where(RecoveryAction.recovery_case_id == recovery_case_id)
        .order_by(RecoveryAction.id)
        .with_for_update(),
    )


def _closed_without_link_reason(recovery_case: RecoveryCase) -> str:
    if recovery_case.late_authorization_detected_at is None and (
        recovery_case.link_withdrawal_reason is not None
    ):
        return recovery_case.link_withdrawal_reason
    return "payment_completed_without_active_recovery_link"


def _next_link_search_at(
    action: RecoveryAction,
    *,
    searched_at: datetime,
    payment_link_lifetime: timedelta,
) -> datetime | None:
    """When to look again for a link that no search has shown, or None to stop.

    Empty searches are not proof. While the answer to the request is unknown, a link
    could still take a second payment, so the search ends only when it must have expired.
    """
    if action.provider_lookup_count < len(LINK_SEARCH_DELAYS):
        return searched_at + LINK_SEARCH_DELAYS[action.provider_lookup_count]
    if action.unconfirmed_since is None:
        return None
    expired_at = (action.started_at or action.unconfirmed_since) + payment_link_lifetime
    if searched_at >= expired_at:
        return None
    return min(searched_at + UNCONFIRMED_LINK_SEARCH_INTERVAL, expired_at)


async def cancel_pending_actions(
    session: AsyncSession,
    *,
    actions: tuple[RecoveryAction, ...],
    keep_action_id: UUID | None,
    recovery_case_id: UUID,
    cancelled_at: datetime,
    purchase_paid: bool,
    withdrawal_reason: str | None = None,
) -> list[str]:
    cancelled_action_ids: list[str] = []
    for action in actions:
        if action.id == keep_action_id or action.status not in PENDING_RECOVERY_ACTION_STATUSES:
            continue
        action.status = RecoveryActionStatus.CANCELLED.value
        action.completed_at = cancelled_at
        action.last_error = None
        cancelled_action_ids.append(str(action.id))

    reason = (
        RecoveryApprovalInvalidation.PURCHASE_PAID
        if purchase_paid
        else RecoveryApprovalInvalidation.FACTS_CHANGED
    )
    change = (
        {"fact": "purchase.status", "before": "unpaid", "after": "paid"}
        if purchase_paid
        else {"fact": "purchase.standing", "before": "open", "after": withdrawal_reason}
        if withdrawal_reason in SAID_BY_THE_SHOP
        else {"fact": "purchase.id", "before": "separate order", "after": "joined purchase"}
    )
    # A used approval stays as it was; only decisions that never ran are ended.
    await session.execute(
        update(RecoveryApproval)
        .where(
            RecoveryApproval.recovery_case_id == recovery_case_id,
            RecoveryApproval.status.in_(OPEN_APPROVAL_STATUSES),
            RecoveryApproval.recovery_action_id.in_(
                [action.id for action in actions if str(action.id) in cancelled_action_ids],
            ),
        )
        .values(
            status=RecoveryApprovalStatus.INVALIDATED.value,
            invalidated_at=cancelled_at,
            invalidation_reason=reason.value,
            invalidation_changes=[change],
            version=RecoveryApproval.version + 1,
        ),
    )
    return cancelled_action_ids


async def prepare_late_authorization_compensation(
    session: AsyncSession,
    *,
    recovery_case_id: UUID,
    detected_at: datetime,
) -> RecoveryCompensationPreparation:
    _require_timezone_aware(detected_at)

    await lock_actions_before_case(session, recovery_case_id)
    case_result = await session.execute(
        select(RecoveryCase)
        .where(
            RecoveryCase.id == recovery_case_id,
        )
        .with_for_update(),
    )
    recovery_case = case_result.scalar_one_or_none()

    if recovery_case is None:
        raise RecoveryCompensationCaseNotFoundError(
            f"Recovery case {recovery_case_id} does not exist",
        )

    if (
        recovery_case.status == RecoveryCaseStatus.CANCELLED.value
        and recovery_case.active_payment_link_id is None
    ):
        return RecoveryCompensationPreparation(
            terminal_result=RecoveryCompensationResult(
                recovery_case_id=recovery_case.id,
                disposition=(RecoveryCompensationDisposition.ALREADY_CANCELLED),
                payment_link_id=None,
                provider_status=(RazorpayPaymentLinkStatus.CANCELLED),
            ),
        )

    payment_result = await session.execute(
        select(PaymentAttempt)
        .where(
            PaymentAttempt.id == recovery_case.payment_attempt_id,
        )
        .with_for_update(),
    )
    payment_attempt = payment_result.scalar_one_or_none()

    if payment_attempt is None:
        raise RecoveryCompensationPaymentNotFoundError(
            f"Payment attempt {recovery_case.payment_attempt_id} does not exist",
        )

    if recovery_case.status in {
        RecoveryCaseStatus.RECOVERED.value,
        RecoveryCaseStatus.EXHAUSTED.value,
    }:
        raise RecoveryCompensationNotRequiredError(
            f"Recovery case {recovery_case.id} is already closed",
        )

    purchase = await lock_purchase_for_attempt(
        session,
        payment_attempt,
        observed_at=detected_at,
    )

    payment_succeeded = (
        _payment_requires_recovery_stop(payment_attempt)
        or purchase_blocks_recovery(purchase, recovery_case_id=recovery_case.id)
        # The case's own address was paid, but a link of it is open beside it, or may be.
        or (
            purchase.paid_source == PurchasePaidSource.RESUMED_ORDER.value
            and (
                recovery_case.active_payment_link_id is not None
                or await session.scalar(
                    select(RecoveryCase.id).where(
                        RecoveryCase.id == recovery_case.id, lost_link_is_searched()
                    )
                )
                is not None
            )
        )
    )
    if not payment_succeeded and recovery_case.link_withdrawal_reason is None:
        raise RecoveryCompensationNotRequiredError(
            f"Payment {payment_attempt.id} does not require recovery compensation",
        )

    actions_result = await session.execute(
        select(RecoveryAction)
        .where(
            RecoveryAction.recovery_case_id == recovery_case.id,
        )
        .order_by(RecoveryAction.id)
        .with_for_update(),
    )
    actions = tuple(
        actions_result.scalars().all(),
    )
    payment_link_id = recovery_case.active_payment_link_id
    payment_link_action: RecoveryAction | None

    if payment_link_id is not None:
        payment_link_action = next(
            (
                action
                for action in actions
                if action.action_type == RecoveryActionType.CREATE_PAYMENT_LINK.value
                and action.status == RecoveryActionStatus.SUCCEEDED.value
                and action.provider_action_id == payment_link_id
            ),
            None,
        )
        if payment_link_action is None:
            raise RecoveryCompensationPaymentLinkActionNotFoundError(
                f"Active Payment Link {payment_link_id} has no successful recovery action",
            )
    else:
        payment_link_action = action_of_unrecorded_link(actions)

    cancelled_action_ids = await cancel_pending_actions(
        session,
        actions=actions,
        keep_action_id=payment_link_action.id if payment_link_action is not None else None,
        recovery_case_id=recovery_case.id,
        cancelled_at=detected_at,
        purchase_paid=payment_succeeded,
        withdrawal_reason=recovery_case.link_withdrawal_reason,
    )
    first_detection = payment_succeeded and recovery_case.late_authorization_detected_at is None
    if payment_succeeded:
        recovery_case.late_authorization_detected_at = (
            recovery_case.late_authorization_detected_at
            or payment_attempt.late_authorization_detected_at
            or detected_at
        )
    detection_evidence: dict[str, object] = {
        "payment_attempt_id": str(payment_attempt.id),
        "payment_state": payment_attempt.current_state,
        "purchase_id": str(purchase.id),
        "successful_payment_id": purchase.paid_provider_payment_id,
        "cancelled_action_ids": cancelled_action_ids,
        "withdrawal_reason": recovery_case.link_withdrawal_reason,
    }

    stays_with_person = (
        recovery_case.link_withdrawal_reason in DEADLINE_REASONS
        and recovery_case.status == RecoveryCaseStatus.ESCALATED.value
    )
    if payment_link_action is None and stays_with_person and not payment_succeeded:
        raise RecoveryCompensationNotRequiredError(
            f"The link of case {recovery_case.id} is over, and a person has the case",
        )
    if payment_link_action is None:
        recovery_case.status = RecoveryCaseStatus.CANCELLED.value
        recovery_case.closed_at = detected_at
        recovery_case.close_reason = _closed_without_link_reason(recovery_case)
        recovery_case.next_action_at = None
        recovery_case.version += 1

        await append_recovery_audit_event(
            session,
            recovery_case_id=recovery_case.id,
            request=RecoveryAuditAppendRequest(
                event_type=(
                    "recovery.late_authorization.closed_without_link"
                    if payment_succeeded
                    else "recovery.purchase_ending.closed_without_link"
                    if recovery_case.link_withdrawal_reason in SAID_BY_THE_SHOP
                    else "recovery.joined_purchase.closed_without_link"
                ),
                actor_type=RecoveryAuditActor.SYSTEM,
                event_data=detection_evidence,
                occurred_at=detected_at,
            ),
        )

        return RecoveryCompensationPreparation(
            terminal_result=RecoveryCompensationResult(
                recovery_case_id=recovery_case.id,
                disposition=(RecoveryCompensationDisposition.CANCELLED),
                payment_link_id=None,
                provider_status=None,
            ),
        )

    if first_detection:
        await append_recovery_audit_event(
            session,
            recovery_case_id=recovery_case.id,
            request=RecoveryAuditAppendRequest(
                event_type=("recovery.late_authorization.detected"),
                actor_type=RecoveryAuditActor.SYSTEM,
                recovery_action_id=(payment_link_action.id),
                agent_run_id=(payment_link_action.agent_run_id),
                event_data={**detection_evidence, "payment_link_id": payment_link_id},
                occurred_at=detected_at,
            ),
        )

    if not stays_with_person:
        recovery_case.status = RecoveryCaseStatus.EXECUTING.value
    recovery_case.closed_at = None
    recovery_case.close_reason = None
    recovery_case.version += 1

    claim_ends_at = (
        payment_link_action.started_at + DEFAULT_ACTION_CLAIM_TIMEOUT
        if payment_link_action.started_at is not None
        else detected_at
    )
    if (
        payment_link_id is None
        and payment_link_action.status == RecoveryActionStatus.EXECUTING.value
        and claim_ends_at > detected_at
    ):
        # The request may still be on its way to Razorpay. Looking for the link now
        # could find nothing and miss it. Its completion makes the case due at once.
        recovery_case.next_action_at = claim_ends_at
        return RecoveryCompensationPreparation(
            terminal_result=RecoveryCompensationResult(
                recovery_case_id=recovery_case.id,
                disposition=RecoveryCompensationDisposition.DEFERRED,
                payment_link_id=None,
                provider_status=None,
            ),
        )

    recovery_case.next_action_at = detected_at
    refused_by_razorpay = (
        payment_link_action.status == RecoveryActionStatus.FAILED.value
        and payment_link_action.last_error != LINK_CONFIRMED_ABSENT_BY_PERSON
    )
    if payment_link_id is None and not refused_by_razorpay:
        payment_link_action.unconfirmed_since = payment_link_action.unconfirmed_since or detected_at

    return RecoveryCompensationPreparation(
        prepared=PreparedRecoveryCompensation(
            recovery_case_id=recovery_case.id,
            payment_attempt_id=payment_attempt.id,
            payment_link_action_id=(payment_link_action.id),
            payment_link_id=payment_link_id,
            reference_id=payment_link_reference(payment_link_action),
        ),
    )


def _validate_provider_link(
    prepared: PreparedRecoveryCompensation,
    payment_link: RazorpayPaymentLink,
) -> None:
    if (
        prepared.payment_link_id is not None
        and payment_link.payment_link_id != prepared.payment_link_id
    ):
        raise RazorpayPaymentLinkProviderError(
            "Razorpay Payment Link ID did not match the active recovery link",
            retryable=False,
        )

    if payment_link.reference_id != prepared.reference_id:
        raise RazorpayPaymentLinkProviderError(
            "Razorpay Payment Link reference did not match the recovery action",
            retryable=False,
        )


async def complete_late_authorization_compensation(
    session: AsyncSession,
    *,
    prepared: PreparedRecoveryCompensation,
    payment_link: RazorpayPaymentLink | None,
    completed_at: datetime,
    payment_link_lifetime: timedelta = DEFAULT_PAYMENT_LINK_LIFETIME,
) -> RecoveryCompensationResult:
    """Record what the provider says about the link. None means none was found."""
    _require_timezone_aware(completed_at)
    if payment_link is not None:
        _validate_provider_link(
            prepared,
            payment_link,
        )
    elif prepared.payment_link_id is not None:
        raise ValueError("A recorded Payment Link cannot be reported as never created")

    await lock_actions_before_case(session, prepared.recovery_case_id)
    case_result = await session.execute(
        select(RecoveryCase)
        .where(
            RecoveryCase.id == prepared.recovery_case_id,
        )
        .with_for_update(),
    )
    recovery_case = case_result.scalar_one_or_none()

    if recovery_case is None:
        raise RecoveryCompensationCaseNotFoundError(
            f"Recovery case {prepared.recovery_case_id} does not exist",
        )

    if (
        recovery_case.status == RecoveryCaseStatus.CANCELLED.value
        and recovery_case.active_payment_link_id is None
    ):
        return RecoveryCompensationResult(
            recovery_case_id=recovery_case.id,
            disposition=(RecoveryCompensationDisposition.ALREADY_CANCELLED),
            payment_link_id=payment_link.payment_link_id if payment_link is not None else None,
            provider_status=payment_link.status if payment_link is not None else None,
        )

    action_result = await session.execute(
        select(RecoveryAction)
        .where(
            RecoveryAction.id == prepared.payment_link_action_id,
        )
        .with_for_update(),
    )
    payment_link_action = action_result.scalar_one_or_none()

    if payment_link_action is None:
        raise (
            RecoveryCompensationPaymentLinkActionNotFoundError(
                f"Recovery action {prepared.payment_link_action_id} does not exist",
            )
        )

    if payment_link is None:
        payment_link_action.provider_lookup_count += 1
        next_search_at = _next_link_search_at(
            payment_link_action,
            searched_at=completed_at,
            payment_link_lifetime=payment_link_lifetime,
        )
        if next_search_at is not None:
            if payment_link_action.unconfirmed_since is not None:
                payment_link_action.status = RecoveryActionStatus.NEEDS_CHECK.value
            # Otherwise Razorpay clearly refused the request. It stays "failed": the few
            # searches only make sure, and nothing about the answer is unknown.
            payment_link_action.execute_after = next_search_at
            recovery_case.next_action_at = next_search_at
            recovery_case.version += 1
            await append_recovery_audit_event(
                session,
                recovery_case_id=recovery_case.id,
                request=RecoveryAuditAppendRequest(
                    event_type="action.payment_link.searched",
                    actor_type=RecoveryAuditActor.RAZORPAY,
                    recovery_action_id=payment_link_action.id,
                    agent_run_id=payment_link_action.agent_run_id,
                    event_data={
                        "reference_id": prepared.reference_id,
                        "empty_searches": payment_link_action.provider_lookup_count,
                        "next_search_at": next_search_at.isoformat(),
                    },
                    occurred_at=completed_at,
                ),
            )
            return RecoveryCompensationResult(
                recovery_case_id=recovery_case.id,
                disposition=RecoveryCompensationDisposition.DEFERRED,
                payment_link_id=None,
                provider_status=None,
            )
        payment_link_action.status = RecoveryActionStatus.CANCELLED.value
        payment_link_action.completed_at = completed_at
        recovery_case.status = RecoveryCaseStatus.CANCELLED.value
        recovery_case.next_action_at = None
        recovery_case.closed_at = completed_at
        recovery_case.close_reason = _closed_without_link_reason(recovery_case)
        recovery_case.version += 1
        await append_recovery_audit_event(
            session,
            recovery_case_id=recovery_case.id,
            request=RecoveryAuditAppendRequest(
                event_type="recovery.late_authorization.closed_without_link",
                actor_type=RecoveryAuditActor.RAZORPAY,
                recovery_action_id=payment_link_action.id,
                agent_run_id=payment_link_action.agent_run_id,
                event_data={
                    "reference_id": prepared.reference_id,
                    "reason": "provider_has_no_link_for_reference",
                    "empty_searches": payment_link_action.provider_lookup_count,
                },
                occurred_at=completed_at,
            ),
        )
        return RecoveryCompensationResult(
            recovery_case_id=recovery_case.id,
            disposition=RecoveryCompensationDisposition.CANCELLED,
            payment_link_id=None,
            provider_status=None,
        )

    if payment_link_action.provider_order_id is None:
        await attach_recovery_link_order(
            session,
            action=payment_link_action,
            recovery_case=recovery_case,
            provider="razorpay",
            order_id=payment_link.order_id,
            observed_at=completed_at,
        )

    if payment_link_action.provider_action_id is None:
        # Store the link the lost answer was about, so the ledger can follow it.
        payment_link_action.provider_action_id = payment_link.payment_link_id
        payment_link_action.provider_action_url = payment_link.short_url
        payment_link_action.provider_action_expires_at = payment_link.provider_expires_at
        payment_link_action.status = RecoveryActionStatus.SUCCEEDED.value
        payment_link_action.completed_at = completed_at
        payment_link_action.unconfirmed_since = None
        recovery_case.active_payment_link_id = payment_link.payment_link_id
        recovery_case.recovery_attempt_count += 1

    if payment_link.status is RazorpayPaymentLinkStatus.PAID:
        payment_attempt = (
            await session.execute(
                select(PaymentAttempt)
                .where(PaymentAttempt.id == prepared.payment_attempt_id)
                .with_for_update(),
            )
        ).scalar_one()
        purchase = await lock_purchase_for_attempt(
            session,
            payment_attempt,
            observed_at=completed_at,
        )
        if (
            payment_link.payment_ids or recovery_case.late_authorization_detected_at is None
        ) and not purchase_paid_by_other_payment(
            purchase,
            recovery_payment_ids=payment_link.payment_ids,
            recovery_case_id=recovery_case.id,
        ):
            record_purchase_success(
                purchase,
                source=PurchasePaidSource.RECOVERY_LINK,
                provider_payment_ids=payment_link.payment_ids,
                paid_at=completed_at,
                recovery_case_id=recovery_case.id,
            )
            payment_link_action.provider_action_status = payment_link.status.value
            recovery_case.status = RecoveryCaseStatus.READY.value
            recovery_case.late_authorization_detected_at = None
            recovery_case.next_action_at = completed_at
            recovery_case.version += 1
            await append_recovery_audit_event(
                session,
                recovery_case_id=recovery_case.id,
                request=RecoveryAuditAppendRequest(
                    event_type="recovery.late_authorization.dismissed",
                    actor_type=RecoveryAuditActor.RAZORPAY,
                    recovery_action_id=payment_link_action.id,
                    agent_run_id=payment_link_action.agent_run_id,
                    event_data={
                        "payment_link_id": payment_link.payment_link_id,
                        "successful_payment_id": purchase.paid_provider_payment_id,
                        "reason": "payment_was_made_on_the_recovery_link",
                    },
                    occurred_at=completed_at,
                ),
            )
            return RecoveryCompensationResult(
                recovery_case_id=recovery_case.id,
                disposition=RecoveryCompensationDisposition.RECOVERY_PAYMENT,
                payment_link_id=payment_link.payment_link_id,
                provider_status=payment_link.status,
            )
        if not record_purchase_success(
            purchase,
            source=PurchasePaidSource.RECOVERY_LINK,
            provider_payment_ids=payment_link.payment_ids,
            paid_at=completed_at,
            recovery_case_id=recovery_case.id,
        ):
            # Perhaps a third payment, after one of the first two went back.
            await name_double_payment(
                session,
                purchase,
                told_payment_ids=payment_link.payment_ids,
                told_at=completed_at,
            )

    if payment_link.status in {
        RazorpayPaymentLinkStatus.PAID,
        RazorpayPaymentLinkStatus.PARTIALLY_PAID,
    }:
        recovery_case.status = RecoveryCaseStatus.ESCALATED.value
        recovery_case.next_action_at = None
        recovery_case.closed_at = None
        recovery_case.close_reason = POSSIBLE_DOUBLE_PAYMENT_REASON
        recovery_case.version += 1

        payment_link_action.provider_action_status = payment_link.status.value

        await append_recovery_audit_event(
            session,
            recovery_case_id=recovery_case.id,
            request=RecoveryAuditAppendRequest(
                event_type=("action.payment_link.cancellation_escalated"),
                actor_type=RecoveryAuditActor.RAZORPAY,
                recovery_action_id=(payment_link_action.id),
                agent_run_id=(payment_link_action.agent_run_id),
                event_data={
                    "payment_link_id": (payment_link.payment_link_id),
                    "provider_status": (payment_link.status.value),
                    "reason": ("payment_link_already_received_payment"),
                },
                occurred_at=completed_at,
            ),
        )

        return RecoveryCompensationResult(
            recovery_case_id=recovery_case.id,
            disposition=(RecoveryCompensationDisposition.ESCALATED),
            payment_link_id=(payment_link.payment_link_id),
            provider_status=payment_link.status,
        )

    if payment_link.status not in {
        RazorpayPaymentLinkStatus.CANCELLED,
        RazorpayPaymentLinkStatus.EXPIRED,
    }:
        raise RazorpayPaymentLinkProviderError(
            "Razorpay Payment Link was not cancelled",
            retryable=True,
        )

    payment_link_action.provider_action_status = payment_link.status.value
    payment_link_action.last_error = None

    recovery_case.active_payment_link_id = None
    recovery_case.next_action_at = None
    if (
        recovery_case.late_authorization_detected_at is None
        and recovery_case.status == RecoveryCaseStatus.ESCALATED.value
        and await _a_person_had_it_before(session, recovery_case)
    ):
        # The link is over. What the person has to decide, such as a dispute, is not.
        recovery_case.closed_at = None
        recovery_case.close_reason = None
    else:
        recovery_case.status = RecoveryCaseStatus.CANCELLED.value
        recovery_case.closed_at = completed_at
        recovery_case.close_reason = (
            recovery_case.link_withdrawal_reason
            if recovery_case.late_authorization_detected_at is None
            and recovery_case.link_withdrawal_reason is not None
            else "late_authorization_payment_link_cancelled"
        )
    recovery_case.version += 1

    await append_recovery_audit_event(
        session,
        recovery_case_id=recovery_case.id,
        request=RecoveryAuditAppendRequest(
            event_type=("action.payment_link.cancelled"),
            actor_type=RecoveryAuditActor.RAZORPAY,
            recovery_action_id=(payment_link_action.id),
            agent_run_id=(payment_link_action.agent_run_id),
            event_data={
                "payment_link_id": (payment_link.payment_link_id),
                "provider_status": (payment_link.status.value),
                "reason": (
                    "late_authorization"
                    if recovery_case.late_authorization_detected_at is not None
                    else recovery_case.link_withdrawal_reason
                ),
            },
            occurred_at=completed_at,
        ),
    )

    return RecoveryCompensationResult(
        recovery_case_id=recovery_case.id,
        disposition=(RecoveryCompensationDisposition.CANCELLED),
        payment_link_id=payment_link.payment_link_id,
        provider_status=payment_link.status,
    )


async def _a_person_had_it_before(session: AsyncSession, recovery_case: RecoveryCase) -> bool:
    noted = await session.scalar(
        select(RecoveryAuditEvent.event_data["with_a_person"].astext)
        .where(
            RecoveryAuditEvent.recovery_case_id == recovery_case.id,
            RecoveryAuditEvent.event_type == DEADLINE_EVENT,
        )
        .order_by(RecoveryAuditEvent.sequence_number.desc())
        .limit(1)
    )
    return noted == "true"


async def record_late_authorization_compensation_failure(
    session: AsyncSession,
    *,
    prepared: PreparedRecoveryCompensation,
    error: RazorpayPaymentLinkProviderError,
    failed_at: datetime,
    retry_delay: timedelta = (DEFAULT_COMPENSATION_RETRY_DELAY),
) -> None:
    _require_timezone_aware(failed_at)

    if retry_delay.total_seconds() <= 0:
        raise ValueError(
            "Recovery compensation retry delay must be positive",
        )

    await lock_actions_before_case(session, prepared.recovery_case_id)
    case_result = await session.execute(
        select(RecoveryCase)
        .where(
            RecoveryCase.id == prepared.recovery_case_id,
        )
        .with_for_update(),
    )
    recovery_case = case_result.scalar_one_or_none()

    if recovery_case is None:
        raise RecoveryCompensationCaseNotFoundError(
            f"Recovery case {prepared.recovery_case_id} does not exist",
        )

    action_result = await session.execute(
        select(RecoveryAction)
        .where(
            RecoveryAction.id == prepared.payment_link_action_id,
        )
        .with_for_update(),
    )
    payment_link_action = action_result.scalar_one_or_none()

    if payment_link_action is None:
        raise (
            RecoveryCompensationPaymentLinkActionNotFoundError(
                f"Recovery action {prepared.payment_link_action_id} does not exist",
            )
        )

    safe_error = (
        "RazorpayPaymentLinkProviderError"
        f"(retryable={error.retryable}, "
        f"status_code={error.status_code})"
    )

    payment_link_action.last_error = safe_error
    if recovery_case.link_withdrawal_reason in DEADLINE_REASONS:
        # Such a link never ends by itself, so trying again must not go on unseen for ever.
        failures = await session.scalar(
            select(func.count())
            .select_from(RecoveryAuditEvent)
            .where(
                RecoveryAuditEvent.recovery_action_id == payment_link_action.id,
                RecoveryAuditEvent.event_type == CANCELLATION_FAILED_EVENT,
            )
        )
        soon = (failures or 0) < len(LINK_SEARCH_DELAYS)
        retry_delay = (
            LINK_SEARCH_DELAYS[failures or 0] if soon else UNCONFIRMED_LINK_SEARCH_INTERVAL
        )
        if not soon:
            recovery_case.status = RecoveryCaseStatus.ESCALATED.value
        elif recovery_case.status != RecoveryCaseStatus.ESCALATED.value:
            recovery_case.status = RecoveryCaseStatus.EXECUTING.value
    else:
        recovery_case.status = RecoveryCaseStatus.EXECUTING.value
    recovery_case.next_action_at = failed_at + retry_delay
    recovery_case.version += 1

    await append_recovery_audit_event(
        session,
        recovery_case_id=recovery_case.id,
        request=RecoveryAuditAppendRequest(
            event_type=CANCELLATION_FAILED_EVENT,
            actor_type=RecoveryAuditActor.RAZORPAY,
            recovery_action_id=(payment_link_action.id),
            agent_run_id=(payment_link_action.agent_run_id),
            event_data={
                "payment_link_id": (prepared.payment_link_id),
                "retryable": error.retryable,
                "status_code": error.status_code,
                "retry_at": (recovery_case.next_action_at),
            },
            occurred_at=failed_at,
        ),
    )


async def compensate_late_authorized_recovery(
    session_factory: SessionFactory,
    *,
    recovery_case_id: UUID,
    provider: RazorpayPaymentLinkProvider,
    compensated_at: datetime,
    retry_delay: timedelta = (DEFAULT_COMPENSATION_RETRY_DELAY),
    payment_link_lifetime: timedelta = DEFAULT_PAYMENT_LINK_LIFETIME,
) -> RecoveryCompensationResult:
    _require_timezone_aware(compensated_at)

    async with session_factory.begin() as session:
        preparation = await prepare_late_authorization_compensation(
            session,
            recovery_case_id=recovery_case_id,
            detected_at=compensated_at,
        )

    if preparation.terminal_result is not None:
        return preparation.terminal_result

    prepared = preparation.prepared

    if prepared is None:
        raise RuntimeError(
            "Recovery compensation preparation was empty",
        )

    try:
        payment_link = await provider.find_payment_link_by_reference(
            prepared.reference_id,
        )

        if payment_link is None and prepared.payment_link_id is not None:
            payment_link = await provider.cancel_payment_link(
                prepared.payment_link_id,
            )
        elif payment_link is not None:
            _validate_provider_link(
                prepared,
                payment_link,
            )

            if payment_link.status is RazorpayPaymentLinkStatus.CREATED:
                payment_link = await provider.cancel_payment_link(
                    payment_link.payment_link_id,
                )

    except RazorpayPaymentLinkProviderError as error:
        async with session_factory.begin() as session:
            await record_late_authorization_compensation_failure(
                session,
                prepared=prepared,
                error=error,
                failed_at=compensated_at,
                retry_delay=retry_delay,
            )

        raise RecoveryCompensationProviderFailure(
            "Razorpay Payment Link compensation failed",
            retryable=error.retryable,
            status_code=error.status_code,
        ) from error

    async with session_factory.begin() as session:
        return await complete_late_authorization_compensation(
            session,
            prepared=prepared,
            payment_link=payment_link,
            completed_at=compensated_at,
            payment_link_lifetime=payment_link_lifetime,
        )
