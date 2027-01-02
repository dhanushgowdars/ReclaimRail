from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.payment import PaymentAttempt
from app.db.models.payment_truth import PaymentTruthSnapshotRecord
from app.db.models.purchase import Purchase, PurchaseStatus
from app.db.models.recovery import (
    RecoveryAction,
    RecoveryActionStatus,
    RecoveryApproval,
    RecoveryApprovalStatus,
    RecoveryAuditActor,
    RecoveryCase,
)
from app.domain.incidents import IncidentSeverity
from app.domain.payments import PaymentState
from app.domain.payments.failures import FailedPayment
from app.domain.purchase_endings.reports import NOTHING_REPORTED
from app.domain.recovery import (
    DEFAULT_RECOVERY_POLICY,
    MONEY_REQUEST_ACTIONS,
    TEMPORARY_GUARDRAILS,
    RecoveryActionProposal,
    RecoveryActionType,
    RecoveryCaseSnapshot,
    RecoveryCaseStatus,
    RecoveryChannel,
    RecoveryPolicyOutcome,
    evaluate_recovery_proposal,
)
from app.services.link_withdrawal import (
    APPROVAL_INVALIDATED,
    RETURNED_FOR_APPROVAL,
    may_have_unrecorded_link,
    stop_case,
)
from app.services.order_registration_facts import load_registered_orders
from app.services.outage_holds import HoldPlace, note_refusal
from app.services.payment_truth_service import canonical_sha256
from app.services.purchase_report_store import load_shop_standing
from app.services.purchase_service import TERMINAL_CASE_STATUS_VALUES, lock_purchase_for_attempt
from app.services.recovery_audit_store import (
    RecoveryAuditAppendRequest,
    append_recovery_audit_event,
)
from app.services.recovery_incident_context import load_active_recovery_incident_context
from app.services.recovery_limits import (
    build_recovery_case_snapshot,
    failure_policy_of,
    load_purchase_recovery_limits,
)

DEFAULT_APPROVAL_THRESHOLD_MINOR = 1_000_000
# The approved rule (OPEN-007), the same as the setting. The workers always pass the setting.
DEFAULT_APPROVAL_WINDOW = timedelta(hours=24)
APPROVAL_BOUNDARY_CHECK = "human_approval_boundary"
# Counted by RETURNED_FOR_APPROVAL at the beginning of ``last_error``. Planning asks for a person
# by the same rule, so a step comes back once. When it comes back this often in one case, both
# sides disagree, and a person takes the case instead of a new plan.
MAXIMUM_RETURNS_FOR_APPROVAL = 3


class RecoveryApprovalReason(StrEnum):
    """Explain why a policy-allowed action still requires a human decision."""

    AMOUNT_THRESHOLD = "amount_threshold"
    ACTIVE_INCIDENT_UNCERTAINTY = "active_incident_uncertainty"
    NEAR_MAXIMUM_ATTEMPTS = "near_maximum_attempts"
    PARTIAL_RECOVERY = "partial_recovery"
    PROVIDER_STATE_CONFLICT = "provider_state_conflict"
    POLICY_REQUIRES_REVIEW = "policy_requires_review"
    # The hold ended without an answer from the bank, so a person decides.
    UNCERTAIN_FAILURE = "uncertain_failure"


class RecoveryApprovalInvalidation(StrEnum):
    """Why an approval can no longer be used."""

    FACTS_CHANGED = "facts_changed"
    FACTS_NOT_RECORDED = "facts_not_recorded"
    APPROVAL_EXPIRED = "approval_expired"
    POLICY_REFUSED = "policy_refused"
    PURCHASE_PAID = "purchase_paid"
    PAYMENT_EVIDENCE_CHANGED = "payment_evidence_changed"


@dataclass(frozen=True, slots=True)
class RecoveryApprovalRequirement:
    """A durable, PII-safe explanation of why an operator must review."""

    reasons: tuple[RecoveryApprovalReason, ...]
    threshold_minor: int | None
    context: dict[str, object]

    @property
    def primary_reason(self) -> str:
        return self.reasons[0].value


class RecoveryApprovalDecision(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"


class RecoveryApprovalDecisionDisposition(StrEnum):
    DECIDED = "decided"
    ALREADY_DECIDED = "already_decided"
    EXPIRED = "expired"
    INVALIDATED = "invalidated"


class RecoveryApprovalNotFoundError(LookupError):
    pass


class RecoveryApprovalConflictError(RuntimeError):
    pass


class RecoveryApprovalStateError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class RecoveryApprovalDecisionResult:
    approval: RecoveryApproval
    disposition: RecoveryApprovalDecisionDisposition


def _require_timezone_aware(value: datetime, *, field_name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field_name} must be timezone-aware")


def _normalize_required_text(
    value: str,
    *,
    field_name: str,
    maximum_length: int,
) -> str:
    normalized = " ".join(value.split())
    if not normalized:
        raise ValueError(f"{field_name} cannot be empty")
    if len(normalized) > maximum_length:
        raise ValueError(f"{field_name} cannot exceed {maximum_length} characters")
    return normalized


def reasons_for_a_person(
    *, amount_minor: int, threshold_minor: int, uncertain_failure: bool
) -> tuple[RecoveryApprovalReason, ...]:
    """Why a person must decide before the customer is asked for this money, from current facts.

    Planning and the moment before the request both use it. It knows nothing about the state of
    the action, so a repeated or a scheduled one is judged like a new one (invariant 30).
    """
    if threshold_minor < 1:
        raise ValueError("Approval threshold must be positive")
    reasons: list[RecoveryApprovalReason] = []
    if amount_minor >= threshold_minor:
        reasons.append(RecoveryApprovalReason.AMOUNT_THRESHOLD)
    if uncertain_failure:
        reasons.append(RecoveryApprovalReason.UNCERTAIN_FAILURE)
    return tuple(reasons)


def approval_boundary_check(
    action: RecoveryAction,
    *,
    reasons: Sequence[RecoveryApprovalReason],
    threshold_minor: int | None = None,
) -> dict[str, str]:
    """The human-review boundary as it is stored beside the policy checks."""
    actual_value, result = "No recorded approval trigger", "passed"
    rule = (
        f"Review is required at {threshold_minor} minor units or when "
        "a recorded risk trigger applies"
    )
    if action.action_type not in MONEY_REQUEST_ACTIONS and reasons:
        actual_value, result = "Required: " + ", ".join(reasons), "requires_review"
        rule = "A message about a link asks for its money again, so an unclear failure needs a yes"
    elif action.action_type not in MONEY_REQUEST_ACTIONS:
        actual_value, result = "Not applicable to this action", "not_applicable"
        rule = "Actions that ask for money are assessed against approval triggers"
    elif action.policy_outcome == RecoveryPolicyOutcome.ESCALATE.value:
        actual_value, result = "Policy escalation required", "requires_review"
        rule = "An escalated action cannot execute automatically"
    elif reasons:
        actual_value, result = "Required: " + ", ".join(reasons), "requires_review"
    return {
        "code": APPROVAL_BOUNDARY_CHECK,
        "label": "Human approval boundary",
        "actual_value": actual_value,
        "rule": rule,
        "result": result,
    }


async def unclear_failure_without_a_yes(
    session: AsyncSession, *, recovery_case_id: UUID, purchase_id: UUID, at: datetime
) -> bool:
    """A payment of the purchase failed unclearly, and nobody who knew of it said yes.

    It is asked before a message, a reminder and an address repeat a request that was right when
    it was made. A yes counts for the failures the person saw. One that was never used counts
    until it expires; one whose link or address was made counts for that link or address.
    """
    policy = failure_policy_of(session)
    failures = await session.execute(
        select(
            PaymentAttempt.provider_payment_id,
            PaymentAttempt.error_code,
            PaymentAttempt.error_reason,
            PaymentAttempt.state_event_created_at,
            PaymentAttempt.error_source,
            PaymentAttempt.method,
        ).where(
            PaymentAttempt.purchase_id == purchase_id,
            PaymentAttempt.current_state == PaymentState.FAILED.value,
        ),
    )
    unclear = {
        payment_id
        for payment_id, code, reason, failed_at, source, method in failures.tuples()
        if policy.hold_end([FailedPayment(code, reason, failed_at, source, method)]) is not None
    }
    if not unclear:
        return False
    approved = await session.scalars(
        select(RecoveryApproval.approved_facts)
        .join(RecoveryAction, RecoveryAction.id == RecoveryApproval.recovery_action_id)
        .where(
            RecoveryApproval.recovery_case_id == recovery_case_id,
            RecoveryApproval.status == RecoveryApprovalStatus.APPROVED.value,
            or_(
                RecoveryAction.status == RecoveryActionStatus.SUCCEEDED.value,
                RecoveryApproval.expires_at > at,
            ),
        ),
    )
    return not any(
        all(
            (facts or {}).get(f"payment.{payment_id}.state") == PaymentState.FAILED.value
            for payment_id in unclear
        )
        for facts in approved
    )


def build_recovery_approval_requirement(
    action: RecoveryAction,
    *,
    threshold_minor: int,
    recovery_attempt_count: int = 0,
    active_incident_severity: IncidentSeverity | None = None,
    partial_recovery: bool = False,
    provider_state_conflict: bool = False,
    policy_requires_review: bool = False,
    uncertain_failure: bool = False,
    message_needs_a_yes: bool = False,
) -> RecoveryApprovalRequirement | None:
    """Return the review gate for a policy-allowed provider action.

    ``message_needs_a_yes``: the plan holds only a message about a link that exists, and
    ``unclear_failure_without_a_yes`` is true for the purchase.

    Hard policy stops are intentionally excluded here: they remain blocked and
    an approval can never turn them into an executable action.  Confidence is
    advisory model confidence is intentionally excluded from this authorization
    boundary. Only deterministic, persisted business conditions may pause money
    movement for a human decision.
    """
    if recovery_attempt_count < 0:
        raise ValueError("Recovery attempt count cannot be negative")
    if action.status not in {
        RecoveryActionStatus.ALLOWED.value,
        RecoveryActionStatus.APPROVAL_REQUIRED.value,
    }:
        return None

    reasons: tuple[RecoveryApprovalReason, ...] = ()
    # An address on the original order asks for the same money as a link (T-41).
    if action.action_type in MONEY_REQUEST_ACTIONS and action.amount_minor is not None:
        reasons = reasons_for_a_person(
            amount_minor=action.amount_minor,
            threshold_minor=threshold_minor,
            uncertain_failure=uncertain_failure,
        )
    elif action.action_type == RecoveryActionType.SEND_RECOVERY_MESSAGE and message_needs_a_yes:
        reasons = (RecoveryApprovalReason.UNCERTAIN_FAILURE,)
    if not reasons:
        return None

    return RecoveryApprovalRequirement(
        reasons=reasons,
        threshold_minor=(
            threshold_minor if RecoveryApprovalReason.AMOUNT_THRESHOLD in reasons else None
        ),
        context={
            "reason_codes": [reason.value for reason in reasons],
            "recovery_attempt_count": recovery_attempt_count,
            "maximum_recovery_attempts": DEFAULT_RECOVERY_POLICY.maximum_recovery_attempts,
            "active_incident_severity": (
                active_incident_severity.value if active_incident_severity is not None else None
            ),
            "partial_recovery": partial_recovery,
            "provider_state_conflict": provider_state_conflict,
            "policy_requires_review": policy_requires_review,
            "uncertain_failure": uncertain_failure,
        },
    )


def action_requires_human_approval(
    action: RecoveryAction,
    *,
    threshold_minor: int,
) -> bool:
    """Compatibility helper for existing callers and focused policy tests."""
    return (
        build_recovery_approval_requirement(
            action,
            threshold_minor=threshold_minor,
        )
        is not None
    )


async def create_recovery_approval_request(
    session: AsyncSession,
    *,
    recovery_case: RecoveryCase,
    action: RecoveryAction,
    requirement: RecoveryApprovalRequirement,
    requested_at: datetime,
    approval_window: timedelta,
    facts: dict[str, object],
) -> RecoveryApproval:
    _require_timezone_aware(requested_at, field_name="Approval request time")
    if approval_window <= timedelta(0):
        raise ValueError("Approval window must be positive")
    if not requirement.reasons:
        raise RecoveryApprovalStateError(
            f"Recovery action {action.id} does not require approval",
        )
    amount_minor, currency = action.amount_minor, action.currency
    if action.action_type == RecoveryActionType.SEND_RECOVERY_MESSAGE:
        # A message names no amount. It asks for the money of its link, which is the case's.
        amount_minor, currency = recovery_case.amount_minor, recovery_case.currency
    if amount_minor is None or currency is None:
        raise RecoveryApprovalStateError(
            f"Recovery action {action.id} has no monetary approval input",
        )

    approval = RecoveryApproval(
        id=uuid4(),
        recovery_case_id=recovery_case.id,
        recovery_action_id=action.id,
        status=RecoveryApprovalStatus.PENDING.value,
        request_reason=requirement.primary_reason,
        amount_minor=amount_minor,
        currency=currency,
        threshold_minor=requirement.threshold_minor,
        request_context=requirement.context,
        approved_facts=facts,
        facts_sha256=canonical_sha256(facts),
        requested_at=requested_at,
        expires_at=requested_at + approval_window,
        version=0,
    )
    action.status = RecoveryActionStatus.APPROVAL_REQUIRED.value
    session.add(approval)
    await session.flush()

    await append_recovery_audit_event(
        session,
        recovery_case_id=recovery_case.id,
        request=RecoveryAuditAppendRequest(
            event_type="approval.requested",
            actor_type=RecoveryAuditActor.POLICY,
            recovery_action_id=action.id,
            agent_run_id=action.agent_run_id,
            event_data={
                "approval_id": str(approval.id),
                "request_reason": approval.request_reason,
                "amount_minor": approval.amount_minor,
                "currency": approval.currency,
                "threshold_minor": approval.threshold_minor,
                "request_context": approval.request_context,
                "facts_sha256": approval.facts_sha256,
                "expires_at": approval.expires_at.isoformat(),
            },
            occurred_at=requested_at,
        ),
    )
    return approval


async def _load_approval_graph_for_update(
    session: AsyncSession,
    *,
    approval_id: UUID,
) -> tuple[RecoveryApproval, RecoveryAction, RecoveryCase]:
    approval_result = await session.execute(
        select(RecoveryApproval).where(RecoveryApproval.id == approval_id).with_for_update(),
    )
    approval = approval_result.scalar_one_or_none()
    if approval is None:
        raise RecoveryApprovalNotFoundError(
            f"Recovery approval {approval_id} does not exist",
        )

    action_result = await session.execute(
        select(RecoveryAction)
        .where(RecoveryAction.id == approval.recovery_action_id)
        .with_for_update(),
    )
    action = action_result.scalar_one_or_none()
    case_result = await session.execute(
        select(RecoveryCase).where(RecoveryCase.id == approval.recovery_case_id).with_for_update(),
    )
    recovery_case = case_result.scalar_one_or_none()
    if action is None or recovery_case is None:
        raise RecoveryApprovalStateError(
            f"Recovery approval {approval_id} has incomplete execution state",
        )
    return approval, action, recovery_case


async def load_approval_facts(
    session: AsyncSession,
    *,
    recovery_case: RecoveryCase,
    action: RecoveryAction,
    purchase: Purchase,
    snapshot: RecoveryCaseSnapshot,
) -> dict[str, object]:
    """Everything a reviewer's decision depends on, as one flat, comparable record.

    It holds identifiers, amounts and states only, never customer details. Facts that
    end by themselves (a quiet period, an emergency stop) are checked by policy and
    are left out, so they do not cancel a decision that is still right.
    """
    facts: dict[str, object] = {
        "action.id": str(action.id),
        "action.type": action.action_type,
        "action.amount_minor": action.amount_minor,
        "action.currency": action.currency,
        "action.channel": action.channel,
        "action.payment_method": action.target_payment_method,
        "case.id": str(recovery_case.id),
        "case.amount_minor": recovery_case.amount_minor,
        "case.currency": recovery_case.currency,
        "case.contact_consent": recovery_case.customer_contact_allowed,
        "case.active_payment_link": recovery_case.active_payment_link_id,
        "case.late_success_detected": snapshot.late_authorization_detected_at is not None,
        "case.incident_severity": (
            snapshot.active_incident_severity.value
            if snapshot.active_incident_severity is not None
            else None
        ),
        "purchase.id": str(purchase.id),
        "purchase.status": purchase.status,
        "purchase.possible_double_payment": purchase.possible_double_payment_at is not None,
        "purchase.recovery_attempts": snapshot.recovery_attempt_count,
    }
    latest = (
        select(
            PaymentTruthSnapshotRecord.payment_attempt_id,
            func.max(PaymentTruthSnapshotRecord.version).label("version"),
        )
        .group_by(PaymentTruthSnapshotRecord.payment_attempt_id)
        .subquery()
    )
    payments = await session.execute(
        select(
            PaymentAttempt.provider_payment_id,
            PaymentAttempt.current_state,
            PaymentAttempt.amount_refunded_minor,
            PaymentTruthSnapshotRecord.version,
            PaymentTruthSnapshotRecord.state,
            PaymentTruthSnapshotRecord.evidence_digest,
        )
        .outerjoin(latest, latest.c.payment_attempt_id == PaymentAttempt.id)
        .outerjoin(
            PaymentTruthSnapshotRecord,
            (PaymentTruthSnapshotRecord.payment_attempt_id == PaymentAttempt.id)
            & (PaymentTruthSnapshotRecord.version == latest.c.version),
        )
        .where(PaymentAttempt.purchase_id == purchase.id)
        .order_by(PaymentAttempt.provider_payment_id),
    )
    for payment_id, state, refunded, version, truth_state, digest in payments:
        prefix = f"payment.{payment_id}"
        facts[f"{prefix}.state"] = state
        facts[f"{prefix}.refunded_minor"] = refunded
        facts[f"{prefix}.truth"] = truth_state
        facts[f"{prefix}.truth_version"] = version
        facts[f"{prefix}.evidence_sha256"] = digest
    # An order that appears after the person decided is a reason to ask again.
    for order in await load_registered_orders(session, purchase_id=purchase.id):
        facts[f"order.{order.provider_order_id}.registration"] = order.status
    # Only when the shop said something, so that older approvals keep their facts.
    standing = await load_shop_standing(session, purchase_id=purchase.id)
    if standing != NOTHING_REPORTED:
        facts["shop.standing"] = [
            standing.ended.value if standing.ended is not None else None,
            standing.amount_minor,
            standing.currency,
            standing.amount_unclear,
        ]
    return facts


def compare_approval_facts(
    approved: dict[str, object],
    current: dict[str, object],
) -> list[dict[str, object]]:
    return [
        {"fact": name, "before": approved.get(name), "after": current.get(name)}
        for name in sorted(approved.keys() | current.keys())
        if approved.get(name) != current.get(name)
    ]


async def _load_current_approval_state(
    session: AsyncSession,
    *,
    action: RecoveryAction,
    recovery_case: RecoveryCase,
    evaluated_at: datetime,
) -> tuple[dict[str, object], RecoveryPolicyOutcome, tuple[str, ...], bool]:
    """Lock the payment and purchase, then read the facts and rules as they are now."""
    payment_attempt = (
        await session.execute(
            select(PaymentAttempt)
            .where(PaymentAttempt.id == recovery_case.payment_attempt_id)
            .with_for_update(),
        )
    ).scalar_one()
    purchase = await lock_purchase_for_attempt(
        session,
        payment_attempt,
        observed_at=evaluated_at,
    )
    incident = await load_active_recovery_incident_context(
        session,
        source_incident_id=recovery_case.source_incident_id,
        currency=recovery_case.currency,
        payment_method=recovery_case.payment_method,
        payment_attempt_id=recovery_case.payment_attempt_id,
        as_of=evaluated_at,
    )
    snapshot = build_recovery_case_snapshot(
        recovery_case,
        payment_attempt,
        incident_severity=incident.severity if incident is not None else None,
        purchase_paid=purchase.status == PurchaseStatus.PAID.value,
        limits=await load_purchase_recovery_limits(
            session,
            purchase_id=purchase.id,
            account_id=payment_attempt.account_id,
        ),
    )
    proposal = RecoveryActionProposal(
        action_type=RecoveryActionType(action.action_type),
        reason=action.proposal_reason,
        amount_minor=action.amount_minor,
        currency=action.currency,
        channel=RecoveryChannel(action.channel) if action.channel is not None else None,
        target_payment_method=action.target_payment_method,
        execute_after=action.execute_after,
    )
    decision = evaluate_recovery_proposal(snapshot, proposal, evaluated_at=evaluated_at)
    note_refusal(
        HoldPlace.APPROVAL,
        recovery_case_id=recovery_case.id,
        snapshot=snapshot,
        proposal=proposal,
        decision=decision,
        at=evaluated_at,
        # Somebody is just saying yes.
        person_needed=True,
    )
    facts = await load_approval_facts(
        session,
        recovery_case=recovery_case,
        action=action,
        purchase=purchase,
        snapshot=snapshot,
    )
    return (
        facts,
        decision.outcome,
        tuple(guardrail.value for guardrail in decision.guardrails),
        bool(decision.guardrails) and set(decision.guardrails) <= TEMPORARY_GUARDRAILS,
    )


async def lock_action_approval(
    session: AsyncSession,
    *,
    action_id: UUID,
) -> RecoveryApproval | None:
    """Lock the action's approval. Callers take this lock before the action's."""
    return (
        await session.execute(
            select(RecoveryApproval)
            .where(RecoveryApproval.recovery_action_id == action_id)
            .with_for_update(),
        )
    ).scalar_one_or_none()


def mark_approval_invalidated(
    approval: RecoveryApproval,
    *,
    reason: RecoveryApprovalInvalidation,
    changes: list[dict[str, object]],
    invalidated_at: datetime,
) -> None:
    """End an approval. The reviewer's earlier decision stays on the record."""
    approval.status = RecoveryApprovalStatus.INVALIDATED.value
    approval.invalidated_at = invalidated_at
    approval.invalidation_reason = reason.value
    approval.invalidation_changes = changes
    approval.version += 1


async def cancel_rest_of_plan(
    session: AsyncSession, *, action: RecoveryAction, recovery_case: RecoveryCase, at: datetime
) -> list[str]:
    """End the other waiting steps of a plan whose step ended. The next plan brings its own.

    Otherwise the message of the old plan would stay beside that of the new one, and the customer
    could get both (invariant 28). A message that may be on its way keeps its record. The caller
    holds the case, so a step that another worker holds is left out instead of waited for: that
    worker gets the case afterwards and sees that the step may not run.
    """
    steps = list(
        await session.scalars(
            select(RecoveryAction)
            .where(
                RecoveryAction.recovery_case_id == recovery_case.id,
                RecoveryAction.id != action.id,
                RecoveryAction.status.in_(
                    (
                        RecoveryActionStatus.ALLOWED.value,
                        RecoveryActionStatus.APPROVAL_REQUIRED.value,
                        RecoveryActionStatus.SCHEDULED.value,
                    )
                ),
                RecoveryAction.delivery_started_at.is_(None),
            )
            .order_by(RecoveryAction.id)
            .with_for_update(skip_locked=True),
        )
    )
    if not steps:
        return []
    for step in steps:
        step.status = RecoveryActionStatus.CANCELLED.value
        step.completed_at = at
        step.last_error = f"plan_ended_with: {action.id}"
    for approval in await session.scalars(
        select(RecoveryApproval)
        .where(
            RecoveryApproval.recovery_action_id.in_([step.id for step in steps]),
            RecoveryApproval.status.in_(
                (RecoveryApprovalStatus.PENDING.value, RecoveryApprovalStatus.APPROVED.value)
            ),
        )
        .with_for_update(skip_locked=True),
    ):
        mark_approval_invalidated(
            approval,
            reason=RecoveryApprovalInvalidation.FACTS_CHANGED,
            changes=[{"fact": "plan", "before": "current", "after": "ended"}],
            invalidated_at=at,
        )
    return [str(step.id) for step in steps]


async def invalidate_recovery_approval(
    session: AsyncSession,
    *,
    approval: RecoveryApproval,
    action: RecoveryAction,
    recovery_case: RecoveryCase,
    reason: RecoveryApprovalInvalidation,
    changes: list[dict[str, object]],
    invalidated_at: datetime,
) -> None:
    """Cancel the approval and its action, and let the case be planned again unless it is over."""
    mark_approval_invalidated(
        approval,
        reason=reason,
        changes=changes,
        invalidated_at=invalidated_at,
    )
    action.status = RecoveryActionStatus.CANCELLED.value
    action.completed_at = invalidated_at
    action.last_error = f"{APPROVAL_INVALIDATED}: {reason.value}"
    cancelled_with_it = await cancel_rest_of_plan(
        session, action=action, recovery_case=recovery_case, at=invalidated_at
    )
    if recovery_case.status not in TERMINAL_CASE_STATUS_VALUES:
        recovery_case.status = RecoveryCaseStatus.WAITING.value
        recovery_case.next_action_at = invalidated_at
        recovery_case.version += 1
    await append_recovery_audit_event(
        session,
        recovery_case_id=recovery_case.id,
        request=RecoveryAuditAppendRequest(
            event_type="approval.invalidated",
            actor_type=RecoveryAuditActor.POLICY,
            recovery_action_id=action.id,
            agent_run_id=action.agent_run_id,
            event_data={
                "approval_id": str(approval.id),
                "approval_version": approval.version,
                "reason": reason.value,
                "changes": changes,
                "approved_facts_sha256": approval.facts_sha256,
                "cancelled_with_it": cancelled_with_it,
            },
            occurred_at=invalidated_at,
        ),
    )


async def return_action_for_approval(
    session: AsyncSession,
    *,
    action: RecoveryAction,
    recovery_case: RecoveryCase,
    reasons: Sequence[RecoveryApprovalReason],
    threshold_minor: int | None,
    uncertain_failure_until: datetime | None,
    returned_at: datetime,
) -> None:
    """A step that now needs a person and has none. It ends, and planning asks the person.

    The number of requests and searches stays on the action, so a link that may exist is still
    looked for after a late payment, and the next link takes over its reference.
    """
    earlier_returns = (
        await session.scalar(
            select(func.count())
            .select_from(RecoveryAction)
            .where(
                RecoveryAction.recovery_case_id == recovery_case.id,
                RecoveryAction.last_error.startswith(RETURNED_FOR_APPROVAL),
                # A return that led to a question did its work and does not count.
                ~exists().where(
                    RecoveryApproval.recovery_case_id == recovery_case.id,
                    RecoveryApproval.requested_at >= RecoveryAction.completed_at,
                ),
            ),
        )
        or 0
    )
    planned_again = earlier_returns + 1 < MAXIMUM_RETURNS_FOR_APPROVAL
    action.status = RecoveryActionStatus.CANCELLED.value
    action.completed_at = returned_at
    action.last_error = f"{RETURNED_FOR_APPROVAL}: {', '.join(reasons)}"
    action.execute_after = None
    action.rate_limited_since = None
    cancelled_with_it = await cancel_rest_of_plan(
        session, action=action, recovery_case=recovery_case, at=returned_at
    )
    recovery_case.status = (
        RecoveryCaseStatus.WAITING.value if planned_again else RecoveryCaseStatus.ESCALATED.value
    )
    recovery_case.next_action_at = returned_at if planned_again else None
    recovery_case.version += 1
    await append_recovery_audit_event(
        session,
        recovery_case_id=recovery_case.id,
        request=RecoveryAuditAppendRequest(
            event_type="action.returned_for_approval",
            actor_type=RecoveryAuditActor.POLICY,
            recovery_action_id=action.id,
            agent_run_id=action.agent_run_id,
            event_data={
                "action_type": action.action_type,
                "reasons": list(reasons),
                "amount_minor": action.amount_minor,
                "approval_threshold_minor": threshold_minor,
                "uncertain_failure_until": (
                    uncertain_failure_until.isoformat()
                    if uncertain_failure_until is not None
                    else None
                ),
                "earlier_requests": action.execution_attempt_count,
                "a_link_may_exist": may_have_unrecorded_link(action),
                "planned_again": planned_again,
                "cancelled_with_it": cancelled_with_it,
            },
            occurred_at=returned_at,
        ),
    )


def approval_refusal(
    approval: RecoveryApproval,
    *,
    current_facts: dict[str, object],
    evaluated_at: datetime,
) -> tuple[RecoveryApprovalInvalidation, list[dict[str, object]]] | None:
    """Why this approval cannot be used now, or None when it still holds."""
    if approval.approved_facts is None or approval.facts_sha256 is None:
        return RecoveryApprovalInvalidation.FACTS_NOT_RECORDED, []
    changes = compare_approval_facts(approval.approved_facts, current_facts)
    if changes or canonical_sha256(current_facts) != approval.facts_sha256:
        return RecoveryApprovalInvalidation.FACTS_CHANGED, changes
    if (
        approval.status == RecoveryApprovalStatus.APPROVED.value
        and evaluated_at >= approval.expires_at
    ):
        return RecoveryApprovalInvalidation.APPROVAL_EXPIRED, []
    return None


async def _recheck_before_approving(
    session: AsyncSession,
    *,
    approval: RecoveryApproval,
    action: RecoveryAction,
    recovery_case: RecoveryCase,
    evaluated_at: datetime,
) -> bool:
    """Return False when the approval was invalidated instead.

    A reviewer cannot approve work whose facts have moved on, and cannot override a
    rule that refuses it.
    """
    facts, outcome, guardrails, temporary = await _load_current_approval_state(
        session,
        action=action,
        recovery_case=recovery_case,
        evaluated_at=evaluated_at,
    )
    refusal = approval_refusal(approval, current_facts=facts, evaluated_at=evaluated_at)
    if refusal is None and outcome is not RecoveryPolicyOutcome.ALLOW:
        if temporary:
            raise RecoveryApprovalConflictError(
                "Approval is not possible right now: " + ", ".join(guardrails),
            )
        refusal = (
            RecoveryApprovalInvalidation.POLICY_REFUSED,
            [{"fact": "policy", "before": "allow", "after": code} for code in guardrails],
        )
    if refusal is None:
        return True
    reason, changes = refusal
    await invalidate_recovery_approval(
        session,
        approval=approval,
        action=action,
        recovery_case=recovery_case,
        reason=reason,
        changes=changes,
        invalidated_at=evaluated_at,
    )
    return False


async def _end_question_of_closed_case(
    session: AsyncSession,
    *,
    approval: RecoveryApproval,
    action: RecoveryAction,
    recovery_case: RecoveryCase,
    ended_at: datetime,
) -> None:
    """The link was paid or ran out while the person was asked about its message."""
    recovered = recovery_case.status == RecoveryCaseStatus.RECOVERED.value
    await invalidate_recovery_approval(
        session,
        approval=approval,
        action=action,
        recovery_case=recovery_case,
        reason=(
            RecoveryApprovalInvalidation.PURCHASE_PAID
            if recovered
            else RecoveryApprovalInvalidation.FACTS_CHANGED
        ),
        changes=[
            {
                "fact": "case.status",
                "before": RecoveryCaseStatus.AWAITING_APPROVAL.value,
                "after": recovery_case.status,
            }
        ],
        invalidated_at=ended_at,
    )


async def _end_case_without_approval(
    session: AsyncSession, recovery_case: RecoveryCase, *, close_reason: str, at: datetime
) -> None:
    """Without a yes nothing more is asked for, and no link of an earlier step stays payable."""
    await stop_case(
        session,
        recovery_case,
        close_reason=close_reason,
        purchase_paid=False,
        purchase_ended=False,
        at=at,
    )


async def _expire_approval(
    session: AsyncSession,
    *,
    approval: RecoveryApproval,
    action: RecoveryAction,
    recovery_case: RecoveryCase,
    expired_at: datetime,
) -> None:
    approval.status = RecoveryApprovalStatus.EXPIRED.value
    approval.decided_at = expired_at
    approval.decided_by = None
    approval.decision_reason = "Approval window expired before an operator decision"
    approval.version += 1
    action.status = RecoveryActionStatus.CANCELLED.value
    action.completed_at = expired_at
    if recovery_case.status == RecoveryCaseStatus.AWAITING_APPROVAL.value:
        await _end_case_without_approval(
            session,
            recovery_case,
            close_reason="approval_expired_without_execution",
            at=expired_at,
        )
        recovery_case.version += 1

    await append_recovery_audit_event(
        session,
        recovery_case_id=recovery_case.id,
        request=RecoveryAuditAppendRequest(
            event_type="approval.expired",
            actor_type=RecoveryAuditActor.SYSTEM,
            recovery_action_id=action.id,
            agent_run_id=action.agent_run_id,
            event_data={
                "approval_id": str(approval.id),
                "approval_version": approval.version,
                "expires_at": approval.expires_at.isoformat(),
            },
            occurred_at=expired_at,
        ),
    )


async def decide_recovery_approval(
    session: AsyncSession,
    *,
    approval_id: UUID,
    decision: RecoveryApprovalDecision,
    reviewer_id: str,
    reason: str,
    expected_version: int,
    decided_at: datetime,
) -> RecoveryApprovalDecisionResult:
    _require_timezone_aware(decided_at, field_name="Approval decision time")
    if expected_version < 0:
        raise ValueError("Expected approval version cannot be negative")
    normalized_reviewer = _normalize_required_text(
        reviewer_id,
        field_name="Reviewer ID",
        maximum_length=128,
    )
    normalized_reason = _normalize_required_text(
        reason,
        field_name="Decision reason",
        maximum_length=1000,
    )
    approval, action, recovery_case = await _load_approval_graph_for_update(
        session,
        approval_id=approval_id,
    )

    target_status = {
        RecoveryApprovalDecision.APPROVE: RecoveryApprovalStatus.APPROVED,
        RecoveryApprovalDecision.REJECT: RecoveryApprovalStatus.REJECTED,
    }[decision]
    if approval.status == target_status.value:
        if (
            approval.decided_by == normalized_reviewer
            and approval.decision_reason == normalized_reason
        ):
            return RecoveryApprovalDecisionResult(
                approval=approval,
                disposition=RecoveryApprovalDecisionDisposition.ALREADY_DECIDED,
            )
        raise RecoveryApprovalConflictError(
            "Approval was already decided with different evidence",
        )
    if approval.status != RecoveryApprovalStatus.PENDING.value:
        raise RecoveryApprovalConflictError(
            f"Approval cannot be decided from {approval.status}",
        )
    if approval.version != expected_version:
        raise RecoveryApprovalConflictError(
            f"Approval version changed from {expected_version} to {approval.version}",
        )
    if recovery_case.status in TERMINAL_CASE_STATUS_VALUES:
        await _end_question_of_closed_case(
            session,
            approval=approval,
            action=action,
            recovery_case=recovery_case,
            ended_at=decided_at,
        )
        return RecoveryApprovalDecisionResult(
            approval=approval,
            disposition=RecoveryApprovalDecisionDisposition.INVALIDATED,
        )
    if decided_at >= approval.expires_at:
        await _expire_approval(
            session,
            approval=approval,
            action=action,
            recovery_case=recovery_case,
            expired_at=decided_at,
        )
        return RecoveryApprovalDecisionResult(
            approval=approval,
            disposition=RecoveryApprovalDecisionDisposition.EXPIRED,
        )
    if action.status != RecoveryActionStatus.APPROVAL_REQUIRED.value:
        raise RecoveryApprovalStateError(
            f"Recovery action cannot be approved from {action.status}",
        )

    if decision is RecoveryApprovalDecision.APPROVE and not await _recheck_before_approving(
        session,
        approval=approval,
        action=action,
        recovery_case=recovery_case,
        evaluated_at=decided_at,
    ):
        return RecoveryApprovalDecisionResult(
            approval=approval,
            disposition=RecoveryApprovalDecisionDisposition.INVALIDATED,
        )

    if decision is RecoveryApprovalDecision.APPROVE:
        # The decision itself is valid for one approval window.
        approval.expires_at = decided_at + (approval.expires_at - approval.requested_at)
    approval.status = target_status.value
    approval.decided_at = decided_at
    approval.decided_by = normalized_reviewer
    approval.decision_reason = normalized_reason
    approval.version += 1

    if decision is RecoveryApprovalDecision.APPROVE:
        if action.execute_after is not None and action.execute_after > decided_at:
            action.status = RecoveryActionStatus.SCHEDULED.value
            recovery_case.next_action_at = action.execute_after
        else:
            action.status = RecoveryActionStatus.ALLOWED.value
            recovery_case.next_action_at = decided_at
        recovery_case.status = RecoveryCaseStatus.READY.value
    else:
        action.status = RecoveryActionStatus.CANCELLED.value
        action.completed_at = decided_at
        await _end_case_without_approval(
            session,
            recovery_case,
            close_reason="approval_rejected_without_execution",
            at=decided_at,
        )
    recovery_case.version += 1

    await append_recovery_audit_event(
        session,
        recovery_case_id=recovery_case.id,
        request=RecoveryAuditAppendRequest(
            event_type=f"approval.{target_status.value}",
            actor_type=RecoveryAuditActor.OPERATOR,
            recovery_action_id=action.id,
            agent_run_id=action.agent_run_id,
            event_data={
                "approval_id": str(approval.id),
                "approval_version": approval.version,
                "reviewer_id": normalized_reviewer,
                "decision_reason": normalized_reason,
                "request_reason": approval.request_reason,
                "request_context": approval.request_context,
                "facts_sha256": approval.facts_sha256,
                "valid_until": approval.expires_at.isoformat(),
            },
            occurred_at=decided_at,
        ),
    )
    return RecoveryApprovalDecisionResult(
        approval=approval,
        disposition=RecoveryApprovalDecisionDisposition.DECIDED,
    )


async def expire_pending_recovery_approvals(
    session: AsyncSession,
    *,
    reference_time: datetime,
    batch_size: int = 100,
) -> int:
    _require_timezone_aware(reference_time, field_name="Approval expiry time")
    if not 1 <= batch_size <= 500:
        raise ValueError("Approval expiry batch size must be between 1 and 500")

    result = await session.execute(
        select(RecoveryApproval.id)
        .where(
            RecoveryApproval.status == RecoveryApprovalStatus.PENDING.value,
            or_(
                RecoveryApproval.expires_at <= reference_time,
                # Nobody needs an answer any more.
                exists().where(
                    RecoveryCase.id == RecoveryApproval.recovery_case_id,
                    RecoveryCase.status.in_(TERMINAL_CASE_STATUS_VALUES),
                ),
            ),
        )
        .order_by(RecoveryApproval.expires_at, RecoveryApproval.id)
        .with_for_update(skip_locked=True)
        .limit(batch_size),
    )
    approval_ids = tuple(result.scalars().all())
    for approval_id in approval_ids:
        approval, action, recovery_case = await _load_approval_graph_for_update(
            session,
            approval_id=approval_id,
        )
        if approval.status != RecoveryApprovalStatus.PENDING.value:
            continue
        if recovery_case.status in TERMINAL_CASE_STATUS_VALUES:
            await _end_question_of_closed_case(
                session,
                approval=approval,
                action=action,
                recovery_case=recovery_case,
                ended_at=reference_time,
            )
            continue
        await _expire_approval(
            session,
            approval=approval,
            action=action,
            recovery_case=recovery_case,
            expired_at=reference_time,
        )
    return len(approval_ids)


class WithoutAYes(StrEnum):
    """What a no does, and also no answer in time."""

    LINK_IS_WITHDRAWN = "open_link_is_withdrawn"
    NOTHING_IS_ASKED = "nothing_is_asked"


@dataclass(frozen=True, slots=True)
class ApprovalSubject:
    """What the person decides about. It comes from the facts the approval is bound to."""

    action_type: str | None = None
    without_a_yes: WithoutAYes | None = None


def approval_subject(approval: RecoveryApproval) -> ApprovalSubject:
    facts = approval.approved_facts
    if not facts or not isinstance(facts.get("action.type"), str):
        return ApprovalSubject()
    return ApprovalSubject(
        action_type=str(facts["action.type"]),
        without_a_yes=(
            WithoutAYes.LINK_IS_WITHDRAWN
            if facts.get("case.active_payment_link") is not None
            else WithoutAYes.NOTHING_IS_ASKED
        ),
    )


async def list_recovery_approvals(
    session: AsyncSession,
    *,
    status: RecoveryApprovalStatus | None = None,
    limit: int = 100,
) -> tuple[RecoveryApproval, ...]:
    if not 1 <= limit <= 500:
        raise ValueError("Approval list limit must be between 1 and 500")
    statement = select(RecoveryApproval)
    if status is not None:
        statement = statement.where(RecoveryApproval.status == status.value)
    result = await session.execute(
        statement.order_by(
            RecoveryApproval.requested_at.desc(),
            RecoveryApproval.id,
        ).limit(limit),
    )
    return tuple(result.scalars().all())
