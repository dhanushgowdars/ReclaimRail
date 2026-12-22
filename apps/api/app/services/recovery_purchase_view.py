"""Everything a person needs to see about one purchase in recovery. Read only."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.payment import PaymentAttempt
from app.db.models.purchase import Purchase, PurchaseStatus
from app.db.models.recovery import (
    RecoveryAction,
    RecoveryActionStatus,
    RecoveryApproval,
    RecoveryApprovalStatus,
    RecoveryCase,
)
from app.domain.payments import PaymentState, payment_failure_is_uncertain
from app.domain.recovery import (
    DEFAULT_RECOVERY_POLICY,
    RecoveryActionProposal,
    RecoveryActionType,
    RecoveryPolicyDecision,
    evaluate_recovery_proposal,
)
from app.services.purchase_service import purchase_join_pending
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
    payment_method: str | None
    created_at: datetime
    failure_reason: str | None
    failure_kind: str | None
    started_recovery: bool
    made_on_recovery_link: bool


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
class RecoveryPurchaseView:
    purchase_id: UUID
    purchase_reference: str
    reference_type: str
    status: str
    amount_minor: int
    currency: str
    order_count: int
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
        join_pending=limits.join_pending or purchase_join_pending(purchase),
        paid_payment_id=purchase.paid_provider_payment_id,
        paid_source=purchase.paid_source,
        extra_payment_id=purchase.possible_double_payment_id,
        possible_double_payment=purchase.possible_double_payment_at is not None
        and not any(
            attempt.amount_refunded_minor >= attempt.amount_minor
            for attempt in attempts
            if attempt.provider_payment_id
            in {purchase.paid_provider_payment_id, purchase.possible_double_payment_id}
        ),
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
                payment_method=attempt.method,
                created_at=attempt.payment_created_at,
                failure_reason=attempt.error_reason or attempt.error_code,
                failure_kind=(
                    None
                    if attempt.current_state != PaymentState.FAILED.value
                    else "uncertain"
                    if payment_failure_is_uncertain(
                        error_code=attempt.error_code,
                        error_reason=attempt.error_reason,
                    )
                    else "clear"
                ),
                started_recovery=attempt.id == recovery_case.payment_attempt_id,
                made_on_recovery_link=(
                    attempt.recovery_action_id is not None
                    or attempt.provider_order_id in link_orders
                ),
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
    )
