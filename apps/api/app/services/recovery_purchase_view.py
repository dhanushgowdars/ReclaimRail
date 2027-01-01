"""Everything a person needs to see about one purchase in recovery. Read only."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import TypedDict
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.payment import PaymentAttempt
from app.db.models.payment_truth import PaymentTruthReconciliationState
from app.db.models.purchase import Purchase, PurchaseStatus
from app.db.models.recovery import (
    RecoveryAction,
    RecoveryActionStatus,
    RecoveryApproval,
    RecoveryApprovalStatus,
    RecoveryCase,
)
from app.domain.payments import PaymentState
from app.domain.recovery import (
    DEFAULT_RECOVERY_POLICY,
    RecoveryActionProposal,
    RecoveryActionType,
    RecoveryCaseStatus,
    RecoveryPolicyDecision,
    evaluate_recovery_proposal,
)
from app.services.contact_permission_service import (
    PERMISSION_WAIT,
    belongs_to_payment_lab,
    permission_history,
)
from app.services.order_registration_facts import RegisteredOrder, load_registered_orders
from app.services.pre_contact_check import VISIBILITY
from app.services.purchase_service import (
    load_kept_payments,
    purchase_is_paid_twice,
    purchase_join_pending,
    two_payments_to_show,
)
from app.services.recovery_approval_service import approval_refusal, load_approval_facts
from app.services.recovery_incident_context import load_active_recovery_incident_context
from app.services.recovery_limits import (
    PurchaseRecoveryLimits,
    build_recovery_case_snapshot,
    load_purchase_recovery_limits,
)


class RecoveryPurchaseNotFoundError(LookupError):
    pass


@dataclass(frozen=True, slots=True)
class PurchaseAttemptView:
    provider_payment_id: str
    provider_order_id: str | None
    state: str
    amount_minor: int
    refunded_minor: int
    # A refund was made and has no end yet, or nobody can say whether it was returned.
    refund_started_minor: int
    refund_unclear_minor: int
    payment_method: str | None
    created_at: datetime
    failure_reason: str | None
    failure_kind: str | None
    started_recovery: bool
    made_on_recovery_link: bool
    # How Razorpay is asked about this payment: active, retrying, finished, undecided,
    # not_stored, controlled_synthetic, or None before the first check.
    checks: str | None
    last_checked_at: datetime | None
    next_check_at: datetime | None


class _Checks(TypedDict):
    checks: str | None
    last_checked_at: datetime | None
    next_check_at: datetime | None


def _checks_of(control: PaymentTruthReconciliationState | None) -> _Checks:
    if control is None:
        return {"checks": None, "last_checked_at": None, "next_check_at": None}
    names = {
        "checks_complete": "finished",
        "undecided_after_checks": "undecided",
        "retry_budget_exhausted": "retrying" if control.next_retry_at else "undecided",
        "controlled_synthetic": "controlled_synthetic",
        "answer_not_stored": "not_stored",
    }
    return {
        "checks": (
            names.get(control.blocked_reason or "", "active")
            if control.exhausted_at is not None
            else "retrying"
            if control.consecutive_failures
            else "active"
        ),
        "last_checked_at": control.last_success_at,
        "next_check_at": control.next_retry_at,
    }


@dataclass(frozen=True, slots=True)
class PurchaseApprovalView:
    approval_id: UUID
    recovery_action_id: UUID
    status: str
    usable: bool
    not_usable_reason: str | None
    changes: list[dict[str, object]]
    valid_until: datetime
    decided_by: str | None
    decided_at: datetime | None
    decision_reason: str | None


@dataclass(frozen=True, slots=True)
class UnconfirmedLinkView:
    recovery_action_id: UUID
    unconfirmed_since: datetime | None
    empty_searches: int
    next_search_at: datetime | None
    needs_person: bool


@dataclass(frozen=True, slots=True)
class LinkRetryView:
    """Razorpay answered "too many requests" when we last asked for a link."""

    recovery_action_id: UUID
    refusals: int
    since: datetime
    next_try_at: datetime | None
    needs_person: bool


@dataclass(frozen=True, slots=True)
class ReminderView:
    status: str
    due_at: datetime | None
    reason: str | None
    sent_at: datetime | None


@dataclass(frozen=True, slots=True)
class ContactAnswerView:
    decision: str
    channel: str | None
    source: str
    evidence: str
    recorded_by: str
    recorded_at: datetime


@dataclass(frozen=True, slots=True)
class ContactView:
    """Whether the customer may be contacted, by whose word, and the one reminder."""

    allowed: bool
    # Payment Lab runs carry their own consent and are not changed here.
    payment_lab: bool
    waiting_for_permission_until: datetime | None
    messages_sent: int
    messages_allowed: int
    answers: tuple[ContactAnswerView, ...]
    reminder: ReminderView | None


@dataclass(frozen=True, slots=True)
class RecoveryPurchaseView:
    purchase_id: UUID
    purchase_reference: str
    reference_type: str
    status: str
    amount_minor: int
    currency: str
    order_count: int
    # Orders with a payment try that the shop did not register. Only the shop can tell about more.
    unregistered_order_count: int
    # Always "known_orders_only": nobody can prove that every order was reported.
    order_visibility: str
    registered_orders: tuple[RegisteredOrder, ...]
    new_order_until: datetime | None
    join_pending: bool
    paid_payment_id: str | None
    paid_source: str | None
    extra_payment_id: str | None
    # Open until one of the two payments is returned in full.
    possible_double_payment: bool
    recovery_attempts_used: int
    recovery_attempts_allowed: int
    stop_reasons: tuple[str, ...]
    uncertain_failure_until: datetime | None
    link_withdrawal_reason: str | None
    attempts: tuple[PurchaseAttemptView, ...]
    approvals: tuple[PurchaseApprovalView, ...]
    unconfirmed_link: UnconfirmedLinkView | None
    link_retry: LinkRetryView | None
    contact: ContactView


async def _contact_view(
    session: AsyncSession,
    *,
    recovery_case: RecoveryCase,
    case_attempt: PaymentAttempt,
    actions: Sequence[RecoveryAction],
    messages_sent: int,
) -> ContactView:
    answers = (
        await permission_history(session, purchase_id=recovery_case.purchase_id)
        if recovery_case.purchase_id is not None
        else []
    )
    reminder = next((item for item in actions if item.reminder_of_action_id is not None), None)
    waiting = (
        recovery_case.status == RecoveryCaseStatus.WAITING.value
        and recovery_case.next_action_at is None
        and not recovery_case.customer_contact_allowed
        and recovery_case.last_customer_contact_at is None
        and recovery_case.active_payment_link_id is None
    )
    payment_lab = await belongs_to_payment_lab(session, case_attempt)
    return ContactView(
        allowed=recovery_case.customer_contact_allowed,
        payment_lab=payment_lab,
        waiting_for_permission_until=(
            recovery_case.opened_at + PERMISSION_WAIT if waiting and not payment_lab else None
        ),
        messages_sent=messages_sent,
        messages_allowed=DEFAULT_RECOVERY_POLICY.maximum_customer_messages,
        answers=tuple(
            ContactAnswerView(
                decision=item.decision,
                channel=item.channel,
                source=item.source,
                evidence=item.evidence,
                recorded_by=item.recorded_by,
                recorded_at=item.recorded_at,
            )
            for item in answers
        ),
        reminder=(
            ReminderView(
                status=recovery_case.reminder_status,
                due_at=recovery_case.reminder_due_at,
                reason=recovery_case.reminder_reason,
                sent_at=(
                    reminder.completed_at
                    if reminder is not None and recovery_case.reminder_status == "sent"
                    else None
                ),
            )
            if recovery_case.reminder_status is not None
            else None
        ),
    )


async def load_recovery_purchase_view(
    session: AsyncSession,
    *,
    recovery_case_id: UUID,
    viewed_at: datetime,
) -> RecoveryPurchaseView:
    row = (
        await session.execute(
            select(RecoveryCase, PaymentAttempt, Purchase)
            .join(PaymentAttempt, PaymentAttempt.id == RecoveryCase.payment_attempt_id)
            .join(Purchase, Purchase.id == RecoveryCase.purchase_id)
            .where(RecoveryCase.id == recovery_case_id),
        )
    ).first()
    if row is None:
        raise RecoveryPurchaseNotFoundError(f"Recovery case {recovery_case_id} has no purchase")
    recovery_case, case_attempt, purchase = row

    limits: PurchaseRecoveryLimits = await load_purchase_recovery_limits(
        session,
        purchase_id=purchase.id,
        account_id=case_attempt.account_id or purchase.account_id,
    )
    incident = await load_active_recovery_incident_context(
        session,
        source_incident_id=recovery_case.source_incident_id,
        currency=recovery_case.currency,
        payment_method=recovery_case.payment_method,
        payment_attempt_id=recovery_case.payment_attempt_id,
        as_of=viewed_at,
    )
    snapshot = build_recovery_case_snapshot(
        recovery_case,
        case_attempt,
        incident_severity=incident.severity if incident is not None else None,
        purchase_paid=purchase.status == PurchaseStatus.PAID.value,
        limits=limits,
    )
    # The same rules that guard a real link, asked about a new link right now.
    decision: RecoveryPolicyDecision = evaluate_recovery_proposal(
        snapshot,
        RecoveryActionProposal(
            action_type=RecoveryActionType.CREATE_PAYMENT_LINK,
            reason="Explain what stops a new link",
            amount_minor=recovery_case.amount_minor,
            currency=recovery_case.currency,
        ),
        evaluated_at=viewed_at,
    )

    attempts = (
        await session.scalars(
            select(PaymentAttempt)
            .where(PaymentAttempt.purchase_id == purchase.id)
            .order_by(PaymentAttempt.payment_created_at, PaymentAttempt.provider_payment_id),
        )
    ).all()
    controls = {
        item.payment_attempt_id: item
        for item in await session.scalars(
            select(PaymentTruthReconciliationState).where(
                PaymentTruthReconciliationState.payment_attempt_id.in_(
                    [item.id for item in attempts],
                ),
            ),
        )
    }
    actions = (
        await session.scalars(
            select(RecoveryAction)
            .join(RecoveryCase, RecoveryCase.id == RecoveryAction.recovery_case_id)
            .where(RecoveryCase.purchase_id == purchase.id),
        )
    ).all()
    link_orders = {action.provider_order_id for action in actions if action.provider_order_id}
    order_count = await session.scalar(
        select(func.count()).where(
            or_(Purchase.id == purchase.id, Purchase.joined_into_id == purchase.id),
            Purchase.reference_type == "order",
        ),
    )
    registered = await load_registered_orders(session, purchase_id=purchase.id)
    unregistered = {
        attempt.provider_order_id for attempt in attempts if attempt.provider_order_id is not None
    } - {
        *link_orders,
        *(item.provider_order_id for item in registered),
    }
    case_actions = {
        action.id: action for action in actions if action.recovery_case_id == recovery_case.id
    }

    approvals = []
    for approval in await session.scalars(
        select(RecoveryApproval)
        .where(RecoveryApproval.recovery_case_id == recovery_case.id)
        .order_by(RecoveryApproval.requested_at.desc()),
    ):
        reason, changes = approval.invalidation_reason, list(approval.invalidation_changes or [])
        usable = approval.status == RecoveryApprovalStatus.APPROVED.value
        if approval.status in {
            RecoveryApprovalStatus.PENDING.value,
            RecoveryApprovalStatus.APPROVED.value,
        } and case_actions[approval.recovery_action_id].status in {
            RecoveryActionStatus.ALLOWED.value,
            RecoveryActionStatus.APPROVAL_REQUIRED.value,
            RecoveryActionStatus.SCHEDULED.value,
        }:
            refusal = approval_refusal(
                approval,
                current_facts=await load_approval_facts(
                    session,
                    recovery_case=recovery_case,
                    action=case_actions[approval.recovery_action_id],
                    purchase=purchase,
                    snapshot=snapshot,
                ),
                evaluated_at=viewed_at,
            )
            if refusal is not None:
                usable, reason, changes = False, refusal[0].value, refusal[1]
        approvals.append(
            PurchaseApprovalView(
                approval_id=approval.id,
                recovery_action_id=approval.recovery_action_id,
                status=approval.status,
                usable=usable,
                not_usable_reason=reason,
                changes=changes,
                valid_until=approval.expires_at,
                decided_by=approval.decided_by,
                decided_at=approval.decided_at,
                decision_reason=approval.decision_reason,
            ),
        )

    unconfirmed = next(
        (
            action
            for action in case_actions.values()
            if action.status == RecoveryActionStatus.NEEDS_CHECK.value
        ),
        None,
    )
    paid_id, extra_id = purchase.paid_provider_payment_id, purchase.possible_double_payment_id
    paid_twice = await purchase_is_paid_twice(session, purchase)
    if paid_twice:
        kept = await load_kept_payments(session, [purchase.id])
        paid_id, extra_id = two_payments_to_show(purchase, kept[purchase.id])
    return RecoveryPurchaseView(
        purchase_id=purchase.id,
        purchase_reference=purchase.provider_reference.partition(":")[2]
        if purchase.reference_type == "merchant"
        else purchase.provider_reference,
        reference_type=purchase.reference_type,
        status=purchase.status,
        amount_minor=purchase.amount_minor,
        currency=purchase.currency,
        order_count=(order_count or 0) - len(link_orders),
        unregistered_order_count=len(unregistered),
        order_visibility=VISIBILITY,
        registered_orders=registered,
        new_order_until=limits.new_order_until,
        join_pending=limits.join_pending or purchase_join_pending(purchase),
        paid_payment_id=paid_id,
        paid_source=purchase.paid_source,
        extra_payment_id=extra_id,
        possible_double_payment=paid_twice,
        recovery_attempts_used=snapshot.recovery_attempt_count,
        recovery_attempts_allowed=DEFAULT_RECOVERY_POLICY.maximum_recovery_attempts,
        stop_reasons=tuple(guardrail.value for guardrail in decision.guardrails),
        uncertain_failure_until=limits.uncertain_failure_until,
        link_withdrawal_reason=recovery_case.link_withdrawal_reason,
        attempts=tuple(
            PurchaseAttemptView(
                provider_payment_id=attempt.provider_payment_id,
                provider_order_id=attempt.provider_order_id,
                state=attempt.current_state,
                amount_minor=attempt.amount_minor,
                refunded_minor=attempt.amount_refunded_minor,
                refund_started_minor=attempt.refund_started_minor,
                refund_unclear_minor=attempt.refund_unclear_minor,
                payment_method=attempt.method,
                created_at=attempt.payment_created_at,
                failure_reason=attempt.error_reason or attempt.error_code,
                failure_kind=(
                    None
                    if attempt.current_state != PaymentState.FAILED.value
                    else limits.failure_policy.classify(
                        error_code=attempt.error_code,
                        error_reason=attempt.error_reason,
                        error_source=attempt.error_source,
                        method=attempt.method,
                    ).value
                ),
                started_recovery=attempt.id == recovery_case.payment_attempt_id,
                made_on_recovery_link=(
                    attempt.recovery_action_id is not None
                    or attempt.provider_order_id in link_orders
                ),
                **_checks_of(controls.get(attempt.id)),
            )
            for attempt in attempts
        ),
        approvals=tuple(approvals),
        unconfirmed_link=(
            UnconfirmedLinkView(
                recovery_action_id=unconfirmed.id,
                unconfirmed_since=unconfirmed.unconfirmed_since,
                empty_searches=unconfirmed.provider_lookup_count,
                next_search_at=unconfirmed.execute_after,
                needs_person=unconfirmed.execute_after is None,
            )
            if unconfirmed is not None
            else None
        ),
        link_retry=next(
            (
                LinkRetryView(
                    recovery_action_id=action.id,
                    refusals=action.rate_limit_count,
                    since=action.rate_limited_since,
                    next_try_at=action.execute_after,
                    needs_person=action.execute_after is None,
                )
                for action in case_actions.values()
                if action.status == RecoveryActionStatus.FAILED.value
                and action.rate_limited_since is not None
                and recovery_case.status
                in {RecoveryCaseStatus.READY.value, RecoveryCaseStatus.ESCALATED.value}
            ),
            None,
        ),
        contact=await _contact_view(
            session,
            recovery_case=recovery_case,
            case_attempt=case_attempt,
            actions=[item for item in actions if item.recovery_case_id == recovery_case.id],
            messages_sent=limits.customer_message_count,
        ),
    )
