from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models.payment import PaymentAttempt
from app.db.models.purchase import Purchase, PurchaseStatus
from app.db.models.recovery import (
    RecoveryAction,
    RecoveryActionStatus,
    RecoveryApproval,
    RecoveryApprovalStatus,
    RecoveryAuditActor,
    RecoveryCase,
)
from app.domain.recovery import (
    RecoveryActionProposal,
    RecoveryActionType,
    RecoveryCaseSnapshot,
    RecoveryCaseStatus,
    RecoveryChannel,
    RecoveryPolicyOutcome,
    build_recovery_policy_checks,
    evaluate_recovery_proposal,
)
from app.integrations.razorpay.payment_customers import (
    RazorpayPaymentCustomerProvider,
    RazorpayPaymentCustomerProviderError,
)
from app.integrations.razorpay.payment_links import (
    RazorpayPaymentLink,
    RazorpayPaymentLinkProvider,
    RazorpayPaymentLinkProviderError,
    RazorpayPaymentLinkRequest,
    RazorpayPaymentLinkStatus,
)
from app.services.link_withdrawal import (
    LINK_SEARCH_DELAYS,
    stop_case,
    withdraw_link_past_deadline,
)
from app.services.outage_holds import HoldPlace, counts_holds, note_refusal
from app.services.outside_collection import lock_against_other_agents
from app.services.payment_check_service import razorpay_is_being_asked
from app.services.purchase_service import (
    attach_recovery_link_order,
    lock_purchase_for_attempt,
)
from app.services.recovery_approval_service import (
    APPROVAL_BOUNDARY_CHECK,
    DEFAULT_APPROVAL_THRESHOLD_MINOR,
    RecoveryApprovalInvalidation,
    RecoveryApprovalReason,
    approval_boundary_check,
    approval_refusal,
    cancel_rest_of_plan,
    invalidate_recovery_approval,
    load_approval_facts,
    lock_action_approval,
    mark_approval_invalidated,
    reasons_for_a_person,
    return_action_for_approval,
)
from app.services.recovery_audit_store import (
    RecoveryAuditAppendRequest,
    append_recovery_audit_event,
)
from app.services.recovery_incident_context import (
    ActiveRecoveryIncidentContext,
    load_active_recovery_incident_context,
)
from app.services.recovery_limits import (
    build_recovery_case_snapshot,
    load_purchase_recovery_limits,
    plan_message_again_if_lost,
    temporary_refusal_recheck_at,
)

SessionFactory = async_sessionmaker[AsyncSession]

DEFAULT_ACTION_CLAIM_TIMEOUT = timedelta(minutes=2)
DEFAULT_MAXIMUM_EXECUTION_ATTEMPTS = 3
DEFAULT_PAYMENT_LINK_LIFETIME = timedelta(hours=24)
DEFAULT_PROVIDER_RETRY_DELAY = timedelta(seconds=30)

# "Too many requests" means that Razorpay made nothing, so the same request may be repeated.
# The wait doubles, is never shorter than Razorpay asks for, and ends with a person.
DEFAULT_RATE_LIMIT_RETRY_DELAY = timedelta(minutes=5)
RATE_LIMIT_MAXIMUM_DELAY = timedelta(hours=1)
RATE_LIMIT_DEADLINE = timedelta(hours=6)

# When Razorpay's answer is lost, the link is searched for by its reference this long
# after each earlier look. One empty search is not proof, because a new link may not
# be searchable yet. After the last one a person decides; nothing is created again.
LINK_CONFIRMED_ABSENT_BY_PERSON = "link_confirmed_absent_by_person"
LINK_SEARCH_RETRY_DELAY = timedelta(minutes=5)
LINK_SEARCH_DEADLINE = timedelta(hours=6)


class RecoveryActionExecutionDisposition(StrEnum):
    SUCCEEDED = "succeeded"
    ALREADY_SUCCEEDED = "already_succeeded"
    POLICY_BLOCKED = "policy_blocked"
    POLICY_ESCALATED = "policy_escalated"
    POLICY_STOPPED = "policy_stopped"
    APPROVAL_INVALIDATED = "approval_invalidated"
    # It needs a person by now. The step ended, and planning asks the person.
    RETURNED_FOR_APPROVAL = "returned_for_approval"
    # Whether the link exists is unknown. It is searched for, not created again.
    NEEDS_CHECK = "needs_check"
    NEEDS_PERSON = "needs_person"
    # Nothing was sent. The fresh check could not say that it is safe right now.
    POSTPONED = "postponed"


class RecoveryActionNotFoundError(LookupError):
    pass


class RecoveryActionCaseNotFoundError(LookupError):
    pass


class RecoveryActionPaymentNotFoundError(LookupError):
    pass


class RecoveryActionNotExecutableError(ValueError):
    pass


class RecoveryActionNotDueError(ValueError):
    pass


class RecoveryActionInProgressError(RuntimeError):
    pass


class RecoveryActionProviderFailure(RuntimeError):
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
class PreparedPaymentLinkAction:
    action_id: UUID
    recovery_case_id: UUID
    provider_payment_id: str
    customer_contact_allowed: bool
    attempt_number: int
    reference_id: str
    request: RazorpayPaymentLinkRequest
    reference_used_before: bool = False

    @property
    def link_may_exist(self) -> bool:
        return self.attempt_number > 1 or self.reference_used_before


@dataclass(frozen=True, slots=True)
class RecoveryActionExecutionResult:
    action_id: UUID
    recovery_case_id: UUID
    disposition: RecoveryActionExecutionDisposition
    payment_link: RazorpayPaymentLink | None = None
    recovered_existing_link: bool = False


@dataclass(frozen=True, slots=True)
class RecoveryActionPreparation:
    prepared: PreparedPaymentLinkAction | None = None
    terminal_result: RecoveryActionExecutionResult | None = None

    def __post_init__(self) -> None:
        if (self.prepared is None) == (self.terminal_result is None):
            raise ValueError(
                "Action preparation requires exactly one result",
            )


def _require_timezone_aware(value: datetime) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(
            "Recovery action execution time must be timezone-aware",
        )


def build_payment_link_reference_id(action_id: UUID) -> str:
    """Build a stable Razorpay reference within the provider's 40-char limit."""
    return f"rr_{action_id.hex}"


def payment_link_reference(action: RecoveryAction) -> str:
    return build_payment_link_reference_id(action.link_reference_action_id or action.id)


async def _unproven_link_reference(
    session: AsyncSession,
    *,
    action: RecoveryAction,
    purchase_id: UUID,
) -> UUID | None:
    """The reference of an earlier link for this purchase that was never found.

    Searches and a person said it does not exist. If they are wrong, reusing its
    reference makes Razorpay refuse the new link instead of opening a second one.
    """
    earlier = (
        await session.execute(
            select(RecoveryAction.link_reference_action_id, RecoveryAction.id)
            .join(RecoveryCase, RecoveryCase.id == RecoveryAction.recovery_case_id)
            .where(
                RecoveryCase.purchase_id == purchase_id,
                RecoveryAction.id != action.id,
                RecoveryAction.action_type == RecoveryActionType.CREATE_PAYMENT_LINK.value,
                RecoveryAction.provider_lookup_count > 0,
                RecoveryAction.provider_action_id.is_(None),
            )
            .order_by(RecoveryAction.created_at.desc(), RecoveryAction.id)
            .limit(1),
        )
    ).first()
    return None if earlier is None else earlier[0] or earlier[1]


def _build_proposal(
    action: RecoveryAction,
) -> RecoveryActionProposal:
    return RecoveryActionProposal(
        action_type=RecoveryActionType(action.action_type),
        reason=action.proposal_reason,
        amount_minor=action.amount_minor,
        currency=action.currency,
        channel=(RecoveryChannel(action.channel) if action.channel is not None else None),
        target_payment_method=action.target_payment_method,
        execute_after=action.execute_after,
    )


async def _load_active_incident_context(
    session: AsyncSession,
    *,
    recovery_case: RecoveryCase,
    as_of: datetime,
) -> ActiveRecoveryIncidentContext | None:
    return await load_active_recovery_incident_context(
        session,
        source_incident_id=recovery_case.source_incident_id,
        currency=recovery_case.currency,
        payment_method=recovery_case.payment_method,
        payment_attempt_id=recovery_case.payment_attempt_id,
        as_of=as_of,
    )


def _policy_status(
    outcome: RecoveryPolicyOutcome,
) -> RecoveryActionStatus:
    return {
        RecoveryPolicyOutcome.BLOCK: RecoveryActionStatus.BLOCKED,
        RecoveryPolicyOutcome.ESCALATE: (RecoveryActionStatus.ESCALATED),
        RecoveryPolicyOutcome.STOP: RecoveryActionStatus.STOPPED,
    }[outcome]


def _policy_disposition(
    outcome: RecoveryPolicyOutcome,
) -> RecoveryActionExecutionDisposition:
    return {
        RecoveryPolicyOutcome.BLOCK: (RecoveryActionExecutionDisposition.POLICY_BLOCKED),
        RecoveryPolicyOutcome.ESCALATE: (RecoveryActionExecutionDisposition.POLICY_ESCALATED),
        RecoveryPolicyOutcome.STOP: (RecoveryActionExecutionDisposition.POLICY_STOPPED),
    }[outcome]


async def _apply_denied_case_projection(
    session: AsyncSession,
    recovery_case: RecoveryCase,
    *,
    snapshot: RecoveryCaseSnapshot,
    outcome: RecoveryPolicyOutcome,
    executed_at: datetime,
    recheck_at: datetime | None,
) -> None:
    if outcome is RecoveryPolicyOutcome.STOP:
        await stop_case(
            session,
            recovery_case,
            close_reason="execution_policy_stop",
            purchase_paid=snapshot.purchase_paid,
            purchase_ended=snapshot.purchase_ended,
            at=executed_at,
        )
    elif outcome is RecoveryPolicyOutcome.ESCALATE:
        recovery_case.status = RecoveryCaseStatus.ESCALATED.value
        recovery_case.next_action_at = None
    else:
        recovery_case.status = RecoveryCaseStatus.WAITING.value
        recovery_case.next_action_at = recheck_at

    recovery_case.version += 1


def used_execution_attempts(action: RecoveryAction) -> int:
    """Attempts that count against the limit. A provider that is busy uses up none."""
    return action.execution_attempt_count - action.rate_limit_count


def rate_limit_delay(refusals: int, retry_after: timedelta | None) -> timedelta:
    """The wait after this many refusals of one action, counted from 1."""
    doubled = DEFAULT_RATE_LIMIT_RETRY_DELAY * (1 << min(refusals - 1, 10))
    return max(min(doubled, RATE_LIMIT_MAXIMUM_DELAY), retry_after or timedelta(0))


def _why_a_person_is_needed(
    action: RecoveryAction, *, snapshot: RecoveryCaseSnapshot, threshold_minor: int
) -> tuple[RecoveryApprovalReason, ...]:
    """From the facts of this moment. What planning found can only add a reason, never remove one.

    The hold and the need for a person are two things: the hold is over after a day, the unclear
    failure stays, also when the payment came to this purchase by joining another order.
    """
    reasons = reasons_for_a_person(
        amount_minor=action.amount_minor or 0,
        threshold_minor=threshold_minor,
        uncertain_failure=snapshot.uncertain_failure_until is not None,
    )
    planned_with_a_person = any(
        check.get("code") == APPROVAL_BOUNDARY_CHECK and check.get("result") == "requires_review"
        for check in (action.policy_check_results or [])
    )
    if reasons or not planned_with_a_person:
        return reasons
    return (RecoveryApprovalReason.POLICY_REQUIRES_REVIEW,)


async def lock_approval_and_action(
    session: AsyncSession, action_id: UUID
) -> tuple[RecoveryApproval | None, RecoveryAction | None]:
    """In this order everywhere, so that nobody waits for each other."""
    approval = await lock_action_approval(session, action_id=action_id)
    action = await session.execute(
        select(RecoveryAction).where(RecoveryAction.id == action_id).with_for_update(),
    )
    return approval, action.scalar_one_or_none()


async def approval_still_holds(
    session: AsyncSession,
    *,
    approval: RecoveryApproval,
    action: RecoveryAction,
    recovery_case: RecoveryCase,
    purchase: Purchase,
    snapshot: RecoveryCaseSnapshot,
    executed_at: datetime,
) -> bool:
    """Compare the facts the person approved with the facts at the moment of sending.

    A link, an address and a message are bound to them alike (invariants 12 and 13).
    """
    if approval.status != RecoveryApprovalStatus.APPROVED.value:
        raise RecoveryActionNotExecutableError(
            f"Recovery action {action.id} has an approval that is {approval.status}",
        )
    refusal = approval_refusal(
        approval,
        current_facts=await load_approval_facts(
            session,
            recovery_case=recovery_case,
            action=action,
            purchase=purchase,
            snapshot=snapshot,
        ),
        evaluated_at=executed_at,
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
        invalidated_at=executed_at,
    )
    return False


async def _load_action_case(session: AsyncSession, action: RecoveryAction) -> RecoveryCase:
    recovery_case = (
        await session.execute(
            select(RecoveryCase)
            .where(RecoveryCase.id == action.recovery_case_id)
            .with_for_update(),
        )
    ).scalar_one_or_none()
    if recovery_case is None:
        raise RecoveryActionCaseNotFoundError(
            f"Recovery case {action.recovery_case_id} does not exist",
        )
    return recovery_case


async def _hand_exhausted_action_to_person(
    session: AsyncSession,
    *,
    action: RecoveryAction,
    recovery_case: RecoveryCase,
    exhausted_at: datetime,
) -> None:
    """An action without attempts left never waits silently behind a case that says "ready"."""
    action.status = RecoveryActionStatus.FAILED.value
    action.completed_at = exhausted_at
    action.last_error = action.last_error or "execution_attempts_exhausted"
    action.execute_after = None
    recovery_case.status = RecoveryCaseStatus.ESCALATED.value
    recovery_case.next_action_at = None
    recovery_case.version += 1
    await append_recovery_audit_event(
        session,
        recovery_case_id=recovery_case.id,
        request=RecoveryAuditAppendRequest(
            event_type="action.payment_link.attempts_exhausted",
            actor_type=RecoveryAuditActor.WORKER,
            recovery_action_id=action.id,
            agent_run_id=action.agent_run_id,
            event_data={
                "attempts": action.execution_attempt_count,
                "rate_limited_attempts": action.rate_limit_count,
                "last_error": action.last_error,
            },
            occurred_at=exhausted_at,
        ),
    )


async def _mark_link_unconfirmed(
    session: AsyncSession,
    *,
    action: RecoveryAction,
    reason: str,
    marked_at: datetime,
    search_at: datetime,
) -> None:
    """Record that a link may exist. The recovery slot stays taken."""
    recovery_case = await _load_action_case(session, action)
    action.status = RecoveryActionStatus.NEEDS_CHECK.value
    action.unconfirmed_since = marked_at
    action.provider_lookup_count = 0
    action.rate_limited_since = None
    action.execute_after = search_at
    action.completed_at = None
    action.last_error = f"link_unconfirmed: {reason}"
    recovery_case.status = RecoveryCaseStatus.EXECUTING.value
    recovery_case.next_action_at = search_at
    recovery_case.version += 1
    await append_recovery_audit_event(
        session,
        recovery_case_id=recovery_case.id,
        request=RecoveryAuditAppendRequest(
            event_type="action.payment_link.unconfirmed",
            actor_type=RecoveryAuditActor.WORKER,
            recovery_action_id=action.id,
            agent_run_id=action.agent_run_id,
            event_data={
                "attempt_number": action.execution_attempt_count,
                "reference_id": payment_link_reference(action),
                "reason": reason,
                "search_at": search_at.isoformat(),
            },
            occurred_at=marked_at,
        ),
    )


@dataclass(frozen=True, slots=True)
class LockedAction:
    """An action that may run now. Its case, payment and purchase are locked."""

    recovery_case: RecoveryCase
    payment_attempt: PaymentAttempt
    purchase: Purchase
    # Belongs into the event of the request: whether it needed a person, and which one said yes.
    person: dict[str, object]


async def recheck_locked_action(
    session: AsyncSession,
    *,
    approval: RecoveryApproval | None,
    action: RecoveryAction,
    executed_at: datetime,
    maximum_attempts: int,
    approval_threshold_minor: int,
    window_check: dict[str, str],
) -> LockedAction | RecoveryActionExecutionResult:
    """Every rule and the approval once more, with the facts of this moment.

    A link and an address on the original order both pass through here, so neither can skip a
    stop, a limit or a person. The caller holds the approval and the action.
    """
    case_result = await session.execute(
        select(RecoveryCase)
        .where(
            RecoveryCase.id == action.recovery_case_id,
        )
        .with_for_update(),
    )
    recovery_case = case_result.scalar_one_or_none()

    if recovery_case is None:
        raise RecoveryActionCaseNotFoundError(
            f"Recovery case {action.recovery_case_id} does not exist",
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
        raise RecoveryActionPaymentNotFoundError(
            f"Payment attempt {recovery_case.payment_attempt_id} does not exist",
        )

    if await razorpay_is_being_asked(
        session, payment_attempt_id=payment_attempt.id, now=executed_at
    ):
        # The answer may say that it is paid. The check holds no lock while it waits for it, so
        # this step comes back in the next round.
        raise RecoveryActionNotDueError(f"The payment of recovery action {action.id} is checked")

    # Locking the purchase makes a success on another attempt either visible here
    # or strictly later, where the late-success guard withdraws the link.
    purchase = await lock_purchase_for_attempt(
        session,
        payment_attempt,
        observed_at=executed_at,
    )
    await lock_against_other_agents(session, purchase.id)
    incident_context = await _load_active_incident_context(
        session,
        recovery_case=recovery_case,
        as_of=executed_at,
    )

    snapshot = build_recovery_case_snapshot(
        recovery_case,
        payment_attempt,
        incident_severity=(incident_context.severity if incident_context is not None else None),
        purchase_paid=purchase.status == PurchaseStatus.PAID.value,
        limits=await load_purchase_recovery_limits(
            session,
            purchase_id=purchase.id,
            account_id=payment_attempt.account_id,
        ),
    )
    proposal = _build_proposal(action)

    decision = evaluate_recovery_proposal(snapshot, proposal, evaluated_at=executed_at)

    if (
        (snapshot.purchase_paid or snapshot.purchase_ended or snapshot.purchase_amount_changed)
        and action.action_type == RecoveryActionType.CREATE_PAYMENT_LINK.value
        and action.execution_attempt_count > 0
        and action.provider_action_id is None
    ):
        # An earlier request may have created a link whose answer was lost. Stopping
        # here would leave that link payable, so the late-success guard takes over:
        # it looks the link up by reference and withdraws it.
        raise RecoveryActionNotExecutableError(
            f"Recovery action {action.id} is left to the late-success guard",
        )

    action.policy_outcome = decision.outcome.value
    action.policy_guardrails = [guardrail.value for guardrail in decision.guardrails]
    person_needed_for = _why_a_person_is_needed(
        action, snapshot=snapshot, threshold_minor=approval_threshold_minor
    )
    action.policy_check_results = [
        check.as_dict()
        for check in build_recovery_policy_checks(
            snapshot,
            proposal,
            evaluated_at=executed_at,
        )
    ] + [
        approval_boundary_check(
            action, reasons=person_needed_for, threshold_minor=approval_threshold_minor
        ),
        window_check,
    ]
    action.policy_explanation = decision.explanation
    action.policy_evaluated_at = decision.evaluated_at

    if decision.outcome is not RecoveryPolicyOutcome.ALLOW:
        note_refusal(
            HoldPlace.OFFER,
            recovery_case_id=recovery_case.id,
            snapshot=snapshot,
            proposal=proposal,
            decision=decision,
            at=executed_at,
            # A yes that was given already asks nobody again. A step without tries left asks one.
            person_needed=(approval is None and bool(person_needed_for))
            or used_execution_attempts(action) >= maximum_attempts,
        )
        action.status = _policy_status(
            decision.outcome,
        ).value
        action.completed_at = executed_at

        await _apply_denied_case_projection(
            session,
            recovery_case,
            snapshot=snapshot,
            outcome=decision.outcome,
            executed_at=executed_at,
            recheck_at=temporary_refusal_recheck_at(decision, snapshot),
        )
        if approval is not None and approval.status == RecoveryApprovalStatus.APPROVED.value:
            mark_approval_invalidated(
                approval,
                reason=RecoveryApprovalInvalidation.POLICY_REFUSED,
                changes=[
                    {"fact": "policy", "before": "allow", "after": guardrail.value}
                    for guardrail in decision.guardrails
                ],
                invalidated_at=executed_at,
            )
        if decision.outcome is RecoveryPolicyOutcome.BLOCK:
            # The case is planned again when the hold is over, with a message of its own.
            await cancel_rest_of_plan(
                session, action=action, recovery_case=recovery_case, at=executed_at
            )

        await append_recovery_audit_event(
            session,
            recovery_case_id=recovery_case.id,
            request=RecoveryAuditAppendRequest(
                event_type="action.execution.denied",
                actor_type=RecoveryAuditActor.POLICY,
                recovery_action_id=action.id,
                agent_run_id=action.agent_run_id,
                event_data={
                    "action_type": action.action_type,
                    "policy_outcome": (decision.outcome.value),
                    "guardrails": [guardrail.value for guardrail in decision.guardrails],
                    "policy_check_results": action.policy_check_results,
                    "policy_version": action.policy_version,
                    "active_incident": (
                        {
                            "incident_id": str(incident_context.incident_id),
                            "scope": incident_context.scope,
                            "dimension_value": incident_context.dimension_value,
                            "severity": incident_context.severity.value,
                        }
                        if incident_context is not None
                        else None
                    ),
                },
                occurred_at=executed_at,
            ),
        )

        return RecoveryActionExecutionResult(
            action_id=action.id,
            recovery_case_id=recovery_case.id,
            disposition=_policy_disposition(
                decision.outcome,
            ),
        )

    if used_execution_attempts(action) >= maximum_attempts:
        await _hand_exhausted_action_to_person(
            session,
            action=action,
            recovery_case=recovery_case,
            exhausted_at=executed_at,
        )
        return RecoveryActionExecutionResult(
            action_id=action.id,
            recovery_case_id=recovery_case.id,
            disposition=RecoveryActionExecutionDisposition.NEEDS_PERSON,
        )

    if approval is not None and not await approval_still_holds(
        session,
        approval=approval,
        action=action,
        recovery_case=recovery_case,
        purchase=purchase,
        snapshot=snapshot,
        executed_at=executed_at,
    ):
        return RecoveryActionExecutionResult(
            action_id=action.id,
            recovery_case_id=recovery_case.id,
            disposition=RecoveryActionExecutionDisposition.APPROVAL_INVALIDATED,
        )
    if approval is None and person_needed_for:
        await return_action_for_approval(
            session,
            action=action,
            recovery_case=recovery_case,
            reasons=person_needed_for,
            threshold_minor=approval_threshold_minor,
            uncertain_failure_until=snapshot.uncertain_failure_until,
            returned_at=executed_at,
        )
        return RecoveryActionExecutionResult(
            action_id=action.id,
            recovery_case_id=recovery_case.id,
            disposition=RecoveryActionExecutionDisposition.RETURNED_FOR_APPROVAL,
        )

    return LockedAction(
        recovery_case,
        payment_attempt,
        purchase,
        person={
            "person_needed_for": list(person_needed_for),
            "approval_threshold_minor": approval_threshold_minor,
            "approval_id": str(approval.id) if approval is not None else None,
        },
    )


async def prepare_recovery_payment_link_action(
    session: AsyncSession,
    *,
    action_id: UUID,
    executed_at: datetime,
    claim_timeout: timedelta = DEFAULT_ACTION_CLAIM_TIMEOUT,
    maximum_attempts: int = DEFAULT_MAXIMUM_EXECUTION_ATTEMPTS,
    payment_link_lifetime: timedelta = DEFAULT_PAYMENT_LINK_LIFETIME,
    approval_threshold_minor: int = DEFAULT_APPROVAL_THRESHOLD_MINOR,
) -> RecoveryActionPreparation:
    """Lock, re-evaluate and claim one payment-link action."""
    _require_timezone_aware(executed_at)

    if claim_timeout <= timedelta(0):
        raise ValueError(
            "Action claim timeout must be positive",
        )

    if maximum_attempts < 1:
        raise ValueError(
            "Maximum execution attempts must be positive",
        )
    if payment_link_lifetime <= timedelta(0):
        raise ValueError("Payment-link lifetime must be positive")

    approval, action = await lock_approval_and_action(session, action_id)

    if action is None:
        raise RecoveryActionNotFoundError(
            f"Recovery action {action_id} does not exist",
        )

    if action.action_type != RecoveryActionType.CREATE_PAYMENT_LINK.value:
        raise RecoveryActionNotExecutableError(
            f"Recovery action {action_id} is not a payment-link action",
        )

    if action.status == RecoveryActionStatus.SUCCEEDED.value:
        return RecoveryActionPreparation(
            terminal_result=RecoveryActionExecutionResult(
                action_id=action.id,
                recovery_case_id=action.recovery_case_id,
                disposition=(RecoveryActionExecutionDisposition.ALREADY_SUCCEEDED),
            ),
        )

    if (
        action.status in {RecoveryActionStatus.SCHEDULED.value, RecoveryActionStatus.FAILED.value}
        and action.execute_after is not None
        and action.execute_after > executed_at
    ):
        raise RecoveryActionNotDueError(
            f"Recovery action {action_id} is not due",
        )

    if action.status == RecoveryActionStatus.EXECUTING.value:
        if action.started_at is not None and executed_at < action.started_at + claim_timeout:
            raise RecoveryActionInProgressError(
                f"Recovery action {action_id} has an active execution claim",
            )
        # The worker stopped after it may have reached Razorpay.
        await _mark_link_unconfirmed(
            session,
            action=action,
            reason="worker_stopped_before_recording_an_answer",
            marked_at=executed_at,
            search_at=executed_at,
        )
        return RecoveryActionPreparation(
            terminal_result=RecoveryActionExecutionResult(
                action_id=action.id,
                recovery_case_id=action.recovery_case_id,
                disposition=RecoveryActionExecutionDisposition.NEEDS_CHECK,
            ),
        )
    elif action.status not in {
        RecoveryActionStatus.ALLOWED.value,
        RecoveryActionStatus.SCHEDULED.value,
        RecoveryActionStatus.FAILED.value,
    }:
        raise RecoveryActionNotExecutableError(
            f"Recovery action {action_id} cannot execute from {action.status}",
        )

    locked = await recheck_locked_action(
        session,
        approval=approval,
        action=action,
        executed_at=executed_at,
        maximum_attempts=maximum_attempts,
        approval_threshold_minor=approval_threshold_minor,
        window_check={
            "code": "payment_link_expiry_window",
            "label": "Recovery payment-link expiry",
            "actual_value": (
                f"{int(payment_link_lifetime.total_seconds() // 3600)} hours; "
                f"expires {(executed_at + payment_link_lifetime).isoformat()}"
            ),
            "rule": "Recovery payment links use the configured bounded expiry window",
            "result": "passed",
        },
    )
    if isinstance(locked, RecoveryActionExecutionResult):
        return RecoveryActionPreparation(terminal_result=locked)
    recovery_case, payment_attempt = locked.recovery_case, locked.payment_attempt

    if action.link_reference_action_id is None and action.execution_attempt_count == 0:
        action.link_reference_action_id = await _unproven_link_reference(
            session,
            action=action,
            purchase_id=locked.purchase.id,
        )

    action.status = RecoveryActionStatus.EXECUTING.value
    action.execution_attempt_count += 1
    action.started_at = executed_at
    action.completed_at = None
    action.last_error = None

    recovery_case.status = RecoveryCaseStatus.EXECUTING.value
    recovery_case.next_action_at = None
    recovery_case.version += 1

    if action.amount_minor is None or action.currency is None:
        raise RecoveryActionNotExecutableError(
            f"Recovery action {action.id} has an invalid payment-link shape",
        )

    reference_id = payment_link_reference(action)

    request = RazorpayPaymentLinkRequest(
        amount_minor=action.amount_minor,
        currency=action.currency,
        reference_id=reference_id,
        description=(f"ReclaimRail recovery for payment {payment_attempt.provider_payment_id}"),
        expire_by=executed_at + payment_link_lifetime,
        notes={
            "recovery_case_id": str(recovery_case.id),
            "recovery_action_id": str(action.id),
        },
    )

    await append_recovery_audit_event(
        session,
        recovery_case_id=recovery_case.id,
        request=RecoveryAuditAppendRequest(
            event_type="action.payment_link.started",
            actor_type=RecoveryAuditActor.WORKER,
            recovery_action_id=action.id,
            agent_run_id=action.agent_run_id,
            event_data={
                "attempt_number": (action.execution_attempt_count),
                "reference_id": reference_id,
                "amount_minor": request.amount_minor,
                "currency": request.currency,
                **locked.person,
            },
            occurred_at=executed_at,
        ),
    )

    return RecoveryActionPreparation(
        prepared=PreparedPaymentLinkAction(
            action_id=action.id,
            recovery_case_id=recovery_case.id,
            provider_payment_id=(payment_attempt.provider_payment_id),
            customer_contact_allowed=recovery_case.customer_contact_allowed,
            attempt_number=(action.execution_attempt_count),
            reference_id=reference_id,
            request=request,
            reference_used_before=action.link_reference_action_id is not None,
        ),
    )


def _validate_provider_link(
    prepared: PreparedPaymentLinkAction,
    payment_link: RazorpayPaymentLink,
) -> None:
    if payment_link.reference_id != prepared.reference_id:
        raise RazorpayPaymentLinkProviderError(
            "Razorpay Payment Link reference did not match the recovery action",
            retryable=False,
        )

    if payment_link.amount_minor != prepared.request.amount_minor:
        raise RazorpayPaymentLinkProviderError(
            "Razorpay Payment Link amount did not match the recovery action",
            retryable=False,
        )

    if payment_link.currency != prepared.request.currency:
        raise RazorpayPaymentLinkProviderError(
            "Razorpay Payment Link currency did not match the recovery action",
            retryable=False,
        )


async def complete_recovery_payment_link_action(
    session: AsyncSession,
    *,
    prepared: PreparedPaymentLinkAction,
    payment_link: RazorpayPaymentLink,
    recovered_existing_link: bool,
    completed_at: datetime,
) -> RecoveryActionExecutionResult:
    _require_timezone_aware(completed_at)
    _validate_provider_link(
        prepared,
        payment_link,
    )

    action_result = await session.execute(
        select(RecoveryAction)
        .where(
            RecoveryAction.id == prepared.action_id,
        )
        .with_for_update(),
    )
    action = action_result.scalar_one_or_none()

    if action is None:
        raise RecoveryActionNotFoundError(
            f"Recovery action {prepared.action_id} does not exist",
        )

    if action.status == RecoveryActionStatus.SUCCEEDED.value:
        return RecoveryActionExecutionResult(
            action_id=action.id,
            recovery_case_id=action.recovery_case_id,
            disposition=(RecoveryActionExecutionDisposition.ALREADY_SUCCEEDED),
            payment_link=payment_link,
            recovered_existing_link=recovered_existing_link,
        )

    if action.status not in {
        RecoveryActionStatus.EXECUTING.value,
        RecoveryActionStatus.NEEDS_CHECK.value,
    }:
        raise RecoveryActionNotExecutableError(
            f"Recovery action {action.id} cannot complete from {action.status}",
        )

    case_result = await session.execute(
        select(RecoveryCase)
        .where(
            RecoveryCase.id == action.recovery_case_id,
        )
        .with_for_update(),
    )
    recovery_case = case_result.scalar_one_or_none()

    if recovery_case is None:
        raise RecoveryActionCaseNotFoundError(
            f"Recovery case {action.recovery_case_id} does not exist",
        )

    action.status = RecoveryActionStatus.SUCCEEDED.value
    action.provider_action_id = payment_link.payment_link_id
    action.provider_action_status = payment_link.status.value
    action.provider_action_url = payment_link.short_url
    # What Razorpay says, also when it says nothing. Our own request is no proof of an end.
    action.provider_action_expires_at = payment_link.provider_expires_at
    action.completed_at = completed_at
    action.rate_limited_since = None
    action.last_error = None
    action.unconfirmed_since = None

    recovery_case.active_payment_link_id = payment_link.payment_link_id
    recovery_case.recovery_attempt_count += 1
    recovery_case.status = RecoveryCaseStatus.READY.value
    recovery_case.next_action_at = completed_at
    recovery_case.version += 1

    await append_recovery_audit_event(
        session,
        recovery_case_id=recovery_case.id,
        request=RecoveryAuditAppendRequest(
            event_type="action.payment_link.succeeded",
            actor_type=RecoveryAuditActor.RAZORPAY,
            recovery_action_id=action.id,
            agent_run_id=action.agent_run_id,
            event_data={
                "attempt_number": (action.execution_attempt_count),
                "provider_action_id": (payment_link.payment_link_id),
                "provider_action_status": (payment_link.status.value),
                "provider_action_expires_at": (
                    action.provider_action_expires_at.isoformat()
                    if action.provider_action_expires_at is not None
                    else None
                ),
                "reference_id": (payment_link.reference_id),
                "recovered_existing_link": (recovered_existing_link),
                "must_end_by": (
                    prepared.request.expire_by.isoformat()
                    if prepared.request.expire_by is not None
                    else None
                ),
            },
            occurred_at=completed_at,
        ),
    )
    await attach_recovery_link_order(
        session,
        action=action,
        recovery_case=recovery_case,
        provider="razorpay",
        order_id=payment_link.order_id,
        observed_at=completed_at,
    )
    withdrawn = (
        payment_link.status is RazorpayPaymentLinkStatus.CREATED
        and not payment_link.ends_by(prepared.request.expire_by)
        and await withdraw_link_past_deadline(
            session,
            recovery_case,
            action,
            provider_says=payment_link.provider_expires_at,
            must_end_by=prepared.request.expire_by,
            at=completed_at,
        )
    )
    if not withdrawn:
        await plan_message_again_if_lost(session, recovery_case, noticed_at=completed_at)

    return RecoveryActionExecutionResult(
        action_id=action.id,
        recovery_case_id=recovery_case.id,
        disposition=(RecoveryActionExecutionDisposition.SUCCEEDED),
        payment_link=payment_link,
        recovered_existing_link=recovered_existing_link,
    )


async def fail_recovery_payment_link_action(
    session: AsyncSession,
    *,
    prepared: PreparedPaymentLinkAction,
    error: RazorpayPaymentLinkProviderError,
    failed_at: datetime,
    maximum_attempts: int = (DEFAULT_MAXIMUM_EXECUTION_ATTEMPTS),
) -> bool:
    _require_timezone_aware(failed_at)

    action_result = await session.execute(
        select(RecoveryAction)
        .where(
            RecoveryAction.id == prepared.action_id,
        )
        .with_for_update(),
    )
    action = action_result.scalar_one_or_none()

    if action is None:
        raise RecoveryActionNotFoundError(
            f"Recovery action {prepared.action_id} does not exist",
        )

    if action.status != RecoveryActionStatus.EXECUTING.value:
        return False

    case_result = await session.execute(
        select(RecoveryCase)
        .where(
            RecoveryCase.id == action.recovery_case_id,
        )
        .with_for_update(),
    )
    recovery_case = case_result.scalar_one_or_none()

    if recovery_case is None:
        raise RecoveryActionCaseNotFoundError(
            f"Recovery case {action.recovery_case_id} does not exist",
        )

    rate_limited = error.status_code == 429
    if rate_limited:
        # A provider throttle is not a failed recovery decision. It uses up time, not attempts.
        action.rate_limit_count += 1
        action.rate_limited_since = action.rate_limited_since or failed_at
        retry_delay = rate_limit_delay(action.rate_limit_count, error.retry_after)
        retryable = failed_at + retry_delay <= action.rate_limited_since + RATE_LIMIT_DEADLINE
    else:
        action.rate_limited_since = None
        used = used_execution_attempts(action)
        retry_delay = DEFAULT_PROVIDER_RETRY_DELAY * 2 ** max(used - 1, 0)
        retryable = error.retryable and used < maximum_attempts

    action.status = RecoveryActionStatus.FAILED.value
    action.completed_at = failed_at
    action.last_error = (
        f"{type(error).__name__}: retryable={str(retryable).lower()}"
        + (f" status_code={error.status_code}" if error.status_code is not None else "")
        + (
            f" provider_code={error.provider_error_code}"
            if error.provider_error_code is not None
            else ""
        )
    )

    if retryable:
        recovery_case.status = RecoveryCaseStatus.READY.value
        action.execute_after = failed_at + retry_delay
        recovery_case.next_action_at = action.execute_after
    else:
        action.execute_after = None
        recovery_case.status = RecoveryCaseStatus.ESCALATED.value
        recovery_case.next_action_at = None

    recovery_case.version += 1

    await append_recovery_audit_event(
        session,
        recovery_case_id=recovery_case.id,
        request=RecoveryAuditAppendRequest(
            event_type=(
                "action.payment_link.failed"
                if not rate_limited
                else "action.payment_link.deferred"
                if retryable
                else "action.payment_link.rate_limit_exhausted"
            ),
            actor_type=RecoveryAuditActor.RAZORPAY,
            recovery_action_id=action.id,
            agent_run_id=action.agent_run_id,
            event_data={
                "attempt_number": (action.execution_attempt_count),
                "retryable": retryable,
                "provider_status_code": (error.status_code),
                "provider_error_code": (error.provider_error_code),
                "rate_limited": rate_limited,
                **(
                    {
                        "rate_limited_attempts": action.rate_limit_count,
                        "rate_limited_since": action.rate_limited_since.isoformat(),
                        "provider_asked_to_wait_seconds": (
                            int(error.retry_after.total_seconds()) if error.retry_after else None
                        ),
                        "next_try_at": (
                            action.execute_after.isoformat() if action.execute_after else None
                        ),
                    }
                    if action.rate_limited_since is not None
                    else {}
                ),
                "error_type": type(error).__name__,
            },
            occurred_at=failed_at,
        ),
    )

    return retryable


def _link_may_have_been_created(
    error: RazorpayPaymentLinkProviderError,
    *,
    reference_used_before: bool,
) -> bool:
    """Whether a failed create request leaves it unknown that a link exists.

    Only a clear refusal counts as "nothing was created". A refusal of a repeated
    reference can mean the opposite, so it is looked up as well.
    """
    if error.reference_already_used or error.status_code is None or error.status_code < 400:
        return True
    if error.status_code in {408, 409} or error.status_code >= 500:
        return True
    return reference_used_before and error.status_code in {400, 422}


async def _record_unknown_link_creation(
    session: AsyncSession,
    *,
    prepared: PreparedPaymentLinkAction,
    error: RazorpayPaymentLinkProviderError,
    failed_at: datetime,
) -> None:
    action = (
        await session.execute(
            select(RecoveryAction).where(RecoveryAction.id == prepared.action_id).with_for_update(),
        )
    ).scalar_one_or_none()
    if action is None:
        raise RecoveryActionNotFoundError(f"Recovery action {prepared.action_id} does not exist")
    if action.status != RecoveryActionStatus.EXECUTING.value:
        return
    if error.reference_already_used:
        reason = "reference_already_used"
    elif error.status_code is None:
        reason = "no_answer"
    else:
        reason = f"unusable_answer status_code={error.status_code}"
    await _mark_link_unconfirmed(
        session,
        action=action,
        reason=reason,
        marked_at=failed_at,
        search_at=failed_at + LINK_SEARCH_DELAYS[0],
    )


async def prepare_unconfirmed_link_search(
    session: AsyncSession,
    *,
    action_id: UUID,
    searched_at: datetime,
    payment_link_lifetime: timedelta = DEFAULT_PAYMENT_LINK_LIFETIME,
) -> tuple[PreparedPaymentLinkAction, int]:
    """Return what to search for and how many empty searches came before."""
    action = (
        await session.execute(
            select(RecoveryAction).where(RecoveryAction.id == action_id).with_for_update(),
        )
    ).scalar_one_or_none()
    if action is None:
        raise RecoveryActionNotFoundError(f"Recovery action {action_id} does not exist")
    if (
        action.status != RecoveryActionStatus.NEEDS_CHECK.value
        or action.execute_after is None
        or action.amount_minor is None
        or action.currency is None
    ):
        raise RecoveryActionNotExecutableError(
            f"Recovery action {action_id} has no link search due",
        )
    if action.execute_after > searched_at:
        raise RecoveryActionNotDueError(f"Link search for action {action_id} is not due")
    recovery_case = await _load_action_case(session, action)
    if (
        recovery_case.late_authorization_detected_at is not None
        or recovery_case.link_withdrawal_reason is not None
    ):
        raise RecoveryActionNotExecutableError(
            f"Recovery action {action_id} is left to the late-success guard",
        )
    provider_payment_id = (
        await session.execute(
            select(PaymentAttempt.provider_payment_id).where(
                PaymentAttempt.id == recovery_case.payment_attempt_id,
            ),
        )
    ).scalar_one()
    reference_id = payment_link_reference(action)
    return (
        PreparedPaymentLinkAction(
            action_id=action.id,
            recovery_case_id=recovery_case.id,
            provider_payment_id=provider_payment_id,
            customer_contact_allowed=recovery_case.customer_contact_allowed,
            attempt_number=action.execution_attempt_count,
            reference_id=reference_id,
            request=RazorpayPaymentLinkRequest(
                amount_minor=action.amount_minor,
                currency=action.currency,
                reference_id=reference_id,
                description=f"ReclaimRail recovery for payment {provider_payment_id}",
                expire_by=(action.started_at or searched_at) + payment_link_lifetime,
            ),
        ),
        action.provider_lookup_count,
    )


async def record_unsuccessful_link_search(
    session: AsyncSession,
    *,
    action_id: UUID,
    earlier_searches: int,
    error: RazorpayPaymentLinkProviderError | None,
    searched_at: datetime,
) -> RecoveryActionExecutionResult:
    """Plan the next search, or hand the case to a person after the last one.

    ``error`` is set when the search itself failed; that says nothing about the link,
    so it is not counted as an empty search.
    """
    action = (
        await session.execute(
            select(RecoveryAction).where(RecoveryAction.id == action_id).with_for_update(),
        )
    ).scalar_one()
    result = RecoveryActionExecutionResult(
        action_id=action.id,
        recovery_case_id=action.recovery_case_id,
        disposition=RecoveryActionExecutionDisposition.NEEDS_CHECK,
    )
    if (
        action.status != RecoveryActionStatus.NEEDS_CHECK.value
        or action.provider_lookup_count != earlier_searches
    ):
        # Another worker recorded a search at the same time.
        return result

    recovery_case = await _load_action_case(session, action)
    unconfirmed_since = action.unconfirmed_since or searched_at
    if error is None:
        action.provider_lookup_count += 1
        ask_person = action.provider_lookup_count >= len(LINK_SEARCH_DELAYS)
        next_search_at = (
            None if ask_person else searched_at + LINK_SEARCH_DELAYS[action.provider_lookup_count]
        )
    else:
        # A mismatched link, or several links for one reference: more searching
        # cannot settle it.
        wrong_link = not error.retryable and (error.status_code or 0) < 400
        ask_person = wrong_link or searched_at >= unconfirmed_since + LINK_SEARCH_DEADLINE
        next_search_at = None if ask_person else searched_at + LINK_SEARCH_RETRY_DELAY

    action.execute_after = next_search_at
    recovery_case.next_action_at = next_search_at
    if ask_person:
        recovery_case.status = RecoveryCaseStatus.ESCALATED.value
        result = replace(result, disposition=RecoveryActionExecutionDisposition.NEEDS_PERSON)
    recovery_case.version += 1
    await append_recovery_audit_event(
        session,
        recovery_case_id=recovery_case.id,
        request=RecoveryAuditAppendRequest(
            event_type=(
                "action.payment_link.unconfirmed_escalated"
                if ask_person
                else "action.payment_link.searched"
            ),
            actor_type=RecoveryAuditActor.RAZORPAY,
            recovery_action_id=action.id,
            agent_run_id=action.agent_run_id,
            event_data={
                "reference_id": payment_link_reference(action),
                "empty_searches": action.provider_lookup_count,
                "search_failed": error is not None,
                "provider_status_code": error.status_code if error is not None else None,
                "next_search_at": next_search_at.isoformat() if next_search_at else None,
            },
            occurred_at=searched_at,
        ),
    )
    return result


async def search_unconfirmed_payment_link(
    session_factory: SessionFactory,
    *,
    action_id: UUID,
    provider: RazorpayPaymentLinkProvider,
    searched_at: datetime,
    payment_link_lifetime: timedelta = DEFAULT_PAYMENT_LINK_LIFETIME,
) -> RecoveryActionExecutionResult:
    """Look for a link whose creation was never confirmed. Never creates one."""
    _require_timezone_aware(searched_at)
    async with session_factory.begin() as session:
        prepared, earlier_searches = await prepare_unconfirmed_link_search(
            session,
            action_id=action_id,
            searched_at=searched_at,
            payment_link_lifetime=payment_link_lifetime,
        )

    search_error: RazorpayPaymentLinkProviderError | None = None
    payment_link: RazorpayPaymentLink | None = None
    try:
        payment_link = await provider.find_payment_link_by_reference(prepared.reference_id)
        if payment_link is not None:
            _validate_provider_link(prepared, payment_link)
    except RazorpayPaymentLinkProviderError as error:
        search_error = error

    async with session_factory.begin() as session:
        if payment_link is not None and search_error is None:
            return await complete_recovery_payment_link_action(
                session,
                prepared=prepared,
                payment_link=payment_link,
                recovered_existing_link=True,
                completed_at=searched_at,
            )
        return await record_unsuccessful_link_search(
            session,
            action_id=action_id,
            earlier_searches=earlier_searches,
            error=search_error,
            searched_at=searched_at,
        )


class UnconfirmedLinkDecision(StrEnum):
    SEARCH_AGAIN = "search_again"
    CONFIRM_NO_LINK = "confirm_no_link"


async def decide_unconfirmed_payment_link(
    session: AsyncSession,
    *,
    action_id: UUID,
    decision: UnconfirmedLinkDecision,
    operator_id: str,
    reason: str,
    decided_at: datetime,
    maximum_attempts: int = DEFAULT_MAXIMUM_EXECUTION_ATTEMPTS,
) -> RecoveryAction:
    """Record what a person found in the Razorpay dashboard.

    "No link exists" allows one more try of the same action. It keeps the same
    reference, so Razorpay itself refuses it if a link does exist after all.
    """
    _require_timezone_aware(decided_at)
    operator, explanation = " ".join(operator_id.split()), " ".join(reason.split())
    if not operator or not explanation:
        raise ValueError("A decision needs an operator and a reason")
    action = (
        await session.execute(
            select(RecoveryAction).where(RecoveryAction.id == action_id).with_for_update(),
        )
    ).scalar_one_or_none()
    if action is None:
        raise RecoveryActionNotFoundError(f"Recovery action {action_id} does not exist")
    recovery_case = await _load_action_case(session, action)
    if (
        action.status != RecoveryActionStatus.NEEDS_CHECK.value
        or recovery_case.status != RecoveryCaseStatus.ESCALATED.value
        or action.execute_after is not None
    ):
        raise RecoveryActionNotExecutableError(
            f"Recovery action {action_id} is not waiting for a person",
        )

    if decision is UnconfirmedLinkDecision.SEARCH_AGAIN:
        action.provider_lookup_count = 0
        action.unconfirmed_since = decided_at
        action.execute_after = decided_at
        recovery_case.status = RecoveryCaseStatus.EXECUTING.value
        recovery_case.next_action_at = decided_at
    elif action.provider_lookup_count < len(LINK_SEARCH_DELAYS):
        raise RecoveryActionNotExecutableError(
            "Razorpay has not answered enough searches yet; search again first",
        )
    elif used_execution_attempts(action) >= maximum_attempts:
        action.status = RecoveryActionStatus.CANCELLED.value
        action.completed_at = decided_at
        recovery_case.status = RecoveryCaseStatus.EXHAUSTED.value
        recovery_case.next_action_at = None
        recovery_case.closed_at = decided_at
        recovery_case.close_reason = "link_attempts_exhausted"
    else:
        action.status = RecoveryActionStatus.FAILED.value
        action.completed_at = decided_at
        action.execute_after = decided_at
        action.last_error = LINK_CONFIRMED_ABSENT_BY_PERSON
        action.unconfirmed_since = None
        recovery_case.status = RecoveryCaseStatus.READY.value
        recovery_case.next_action_at = decided_at
    recovery_case.version += 1
    await append_recovery_audit_event(
        session,
        recovery_case_id=recovery_case.id,
        request=RecoveryAuditAppendRequest(
            event_type=f"action.payment_link.{decision.value}",
            actor_type=RecoveryAuditActor.OPERATOR,
            recovery_action_id=action.id,
            agent_run_id=action.agent_run_id,
            event_data={
                "operator_id": operator,
                "reason": explanation,
                "empty_searches": action.provider_lookup_count,
                "reference_id": payment_link_reference(action),
            },
            occurred_at=decided_at,
        ),
    )
    return action


async def attach_transient_customer_to_payment_link_request(
    prepared: PreparedPaymentLinkAction,
    *,
    customer_provider: RazorpayPaymentCustomerProvider | None,
) -> PreparedPaymentLinkAction:
    """Attach transient Razorpay contact data without persisting it locally."""

    if not prepared.customer_contact_allowed or customer_provider is None:
        return prepared

    try:
        customer = await customer_provider.fetch_payment_customer(
            prepared.provider_payment_id,
        )
    except RazorpayPaymentCustomerProviderError:
        # Contact lookup is optional enrichment for an unshared recovery link.
        # A failed/declined original payment may not have a retrievable customer
        # record, but that must never prevent the already-approved link itself.
        return prepared

    if customer.email is None and customer.contact is None:
        return prepared

    request = prepared.request.model_copy(
        update={
            "customer_email": customer.email,
            "customer_contact": customer.contact,
            "notify_email": False,
            "notify_sms": False,
        },
    )

    return replace(
        prepared,
        request=request,
    )


@counts_holds
async def execute_recovery_payment_link_action(
    session_factory: SessionFactory,
    *,
    action_id: UUID,
    provider: RazorpayPaymentLinkProvider,
    customer_provider: RazorpayPaymentCustomerProvider | None = None,
    executed_at: datetime,
    claim_timeout: timedelta = DEFAULT_ACTION_CLAIM_TIMEOUT,
    maximum_attempts: int = (DEFAULT_MAXIMUM_EXECUTION_ATTEMPTS),
    payment_link_lifetime: timedelta = DEFAULT_PAYMENT_LINK_LIFETIME,
    approval_threshold_minor: int = DEFAULT_APPROVAL_THRESHOLD_MINOR,
) -> RecoveryActionExecutionResult:
    """Execute an approved action with provider idempotency."""
    _require_timezone_aware(executed_at)

    async with session_factory.begin() as prepare_session:
        preparation = await prepare_recovery_payment_link_action(
            prepare_session,
            action_id=action_id,
            executed_at=executed_at,
            claim_timeout=claim_timeout,
            maximum_attempts=maximum_attempts,
            payment_link_lifetime=payment_link_lifetime,
            approval_threshold_minor=approval_threshold_minor,
        )

    if preparation.terminal_result is not None:
        if (
            preparation.terminal_result.disposition
            is RecoveryActionExecutionDisposition.NEEDS_CHECK
        ):
            return await search_unconfirmed_payment_link(
                session_factory,
                action_id=action_id,
                provider=provider,
                searched_at=executed_at,
                payment_link_lifetime=payment_link_lifetime,
            )
        return preparation.terminal_result

    prepared = preparation.prepared

    if prepared is None:
        raise RuntimeError(
            "Payment-link action preparation returned no result",
        )

    create_requested = False
    try:
        prepared = await attach_transient_customer_to_payment_link_request(
            prepared,
            customer_provider=customer_provider,
        )

        # A first execution owns a fresh, deterministic reference ID.  Creating
        # directly avoids spending a Razorpay request on a list/search endpoint
        # before the real action.  Retry attempts still recover any existing
        # link by that same reference before creating another one.
        payment_link: RazorpayPaymentLink | None
        if not prepared.link_may_exist:
            create_requested = True
            payment_link = await provider.create_payment_link(
                prepared.request,
            )
            recovered_existing_link = False
        else:
            payment_link = await provider.find_payment_link_by_reference(
                prepared.reference_id,
            )
            recovered_existing_link = payment_link is not None

            if payment_link is None:
                create_requested = True
                payment_link = await provider.create_payment_link(
                    prepared.request,
                )

        _validate_provider_link(
            prepared,
            payment_link,
        )
    except RazorpayPaymentLinkProviderError as error:
        if create_requested and _link_may_have_been_created(
            error,
            reference_used_before=prepared.link_may_exist,
        ):
            async with session_factory.begin() as unknown_session:
                await _record_unknown_link_creation(
                    unknown_session,
                    prepared=prepared,
                    error=error,
                    failed_at=executed_at,
                )
            raise RecoveryActionProviderFailure(
                "Razorpay did not confirm whether the payment link was created",
                retryable=True,
                status_code=error.status_code,
            ) from error

        async with session_factory.begin() as failure_session:
            retryable = await fail_recovery_payment_link_action(
                failure_session,
                prepared=prepared,
                error=error,
                failed_at=executed_at,
                maximum_attempts=maximum_attempts,
            )

        raise RecoveryActionProviderFailure(
            "Razorpay payment-link execution failed",
            retryable=retryable,
            status_code=error.status_code,
        ) from error

    async with session_factory.begin() as completion_session:
        return await complete_recovery_payment_link_action(
            completion_session,
            prepared=prepared,
            payment_link=payment_link,
            recovered_existing_link=(recovered_existing_link),
            completed_at=executed_at,
        )
