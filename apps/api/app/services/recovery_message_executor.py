from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
)

from app.db.models.payment import PaymentAttempt
from app.db.models.payment_lab import PaymentLabRun
from app.db.models.purchase import PurchaseStatus
from app.db.models.recovery import (
    RecoveryAction,
    RecoveryActionStatus,
    RecoveryApproval,
    RecoveryApprovalStatus,
    RecoveryAuditActor,
    RecoveryAuditEvent,
    RecoveryCase,
)
from app.domain.recovery import (
    ContactHoursPolicy,
    RecoveryActionType,
    RecoveryCaseStatus,
    RecoveryChannel,
    RecoveryGuardrail,
    RecoveryPolicyOutcome,
    ReminderPolicy,
    ReminderReason,
    build_recovery_policy_checks,
    evaluate_recovery_proposal,
    first_reminder_time,
)
from app.integrations.razorpay.payment_customers import (
    RazorpayPaymentCustomerProvider,
    RazorpayPaymentCustomerProviderError,
)
from app.integrations.razorpay.payment_link_notifications import (
    RazorpayPaymentLinkNotificationError,
    RazorpayPaymentLinkNotificationMedium,
    RazorpayPaymentLinkNotificationProvider,
)
from app.integrations.resend.recovery_email import (
    ResendRecoveryEmailError,
    ResendRecoveryEmailProvider,
)
from app.services.contact_permission_service import (
    ContactKey,
    Recipient,
    current_contact_refusal,
)
from app.services.outage_holds import HoldPlace, counts_holds, note_refusal
from app.services.outside_collection import lock_against_other_agents
from app.services.payment_check_service import check_purchase_payments_now
from app.services.pre_contact_check import (
    LINK_IS_NO_USE,
    VISIBILITY,
    Clock,
    FreshAnswer,
    KnownFacts,
    PreContactProblem,
    PreContactProviders,
    ask_razorpay,
    judge_answer,
    load_known_facts,
    next_try,
)
from app.services.purchase_service import lock_purchase_for_attempt
from app.services.recovery_action_executor import (
    DEFAULT_ACTION_CLAIM_TIMEOUT,
    DEFAULT_MAXIMUM_EXECUTION_ATTEMPTS,
    RecoveryActionCaseNotFoundError,
    RecoveryActionExecutionDisposition,
    RecoveryActionExecutionResult,
    RecoveryActionInProgressError,
    RecoveryActionNotDueError,
    RecoveryActionNotExecutableError,
    RecoveryActionNotFoundError,
    RecoveryActionPaymentNotFoundError,
    _apply_denied_case_projection,
    _build_proposal,
    _policy_disposition,
    _policy_status,
    _require_timezone_aware,
    approval_still_holds,
    lock_approval_and_action,
)
from app.services.recovery_approval_service import (
    APPROVAL_BOUNDARY_CHECK,
    RecoveryApprovalInvalidation,
    RecoveryApprovalReason,
    approval_boundary_check,
    cancel_rest_of_plan,
    mark_approval_invalidated,
    return_action_for_approval,
    unclear_failure_without_a_yes,
)
from app.services.recovery_audit_store import (
    RecoveryAuditAppendRequest,
    append_recovery_audit_event,
)
from app.services.recovery_incident_context import (
    load_active_recovery_incident_context,
)
from app.services.recovery_limits import (
    build_recovery_case_snapshot,
    load_purchase_recovery_limits,
    temporary_refusal_recheck_at,
)

SessionFactory = async_sessionmaker[AsyncSession]
POSTPONED_EVENT = "action.recovery_message.postponed"
# An event of its own: a night is not a fault, so it must not lengthen the pause after faults.
CONTACT_HOURS_EVENT = "action.recovery_message.waits_for_contact_hours"


class RecoveryMessageProviderFailure(RuntimeError):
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


class RecoveryMessageProviderError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        retryable: bool,
        delivery_attempted: bool,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.delivery_attempted = delivery_attempted
        self.status_code = status_code


class RecoveryMessageExecutionDisposition(StrEnum):
    SUCCEEDED = "succeeded"
    ALREADY_SUCCEEDED = "already_succeeded"
    POLICY_BLOCKED = "policy_blocked"
    POLICY_ESCALATED = "policy_escalated"
    POLICY_STOPPED = "policy_stopped"


@dataclass(frozen=True, slots=True)
class PreparedRecoveryMessageAction:
    action_id: UUID
    recovery_case_id: UUID
    provider_payment_id: str
    payment_link_id: str
    medium: RazorpayPaymentLinkNotificationMedium
    attempt_number: int
    known: KnownFacts
    direct_email_eligible: bool = False
    payment_link_url: str | None = None
    amount_minor: int = 0
    currency: str = "INR"
    account_id: str | None = None


@dataclass(frozen=True, slots=True)
class RecoveryMessageActionPreparation:
    prepared: PreparedRecoveryMessageAction | None = None
    terminal_result: RecoveryActionExecutionResult | None = None

    def __post_init__(self) -> None:
        if (self.prepared is None) == (self.terminal_result is None):
            raise ValueError(
                "Message action preparation requires exactly one result",
            )


def _notification_medium(
    channel: str | None,
) -> RazorpayPaymentLinkNotificationMedium:
    if channel == RecoveryChannel.EMAIL.value:
        return RazorpayPaymentLinkNotificationMedium.EMAIL

    if channel == RecoveryChannel.SMS.value:
        return RazorpayPaymentLinkNotificationMedium.SMS

    raise RecoveryActionNotExecutableError(
        "Recovery message action requires a supported email or SMS channel",
    )


def _has_contact_for_medium(
    *,
    medium: RazorpayPaymentLinkNotificationMedium,
    email: str | None,
    contact: str | None,
) -> bool:
    if medium is RazorpayPaymentLinkNotificationMedium.EMAIL:
        return email is not None

    return contact is not None


async def _apply_message_rules(
    session: AsyncSession,
    *,
    approval: RecoveryApproval | None,
    action: RecoveryAction,
    recovery_case: RecoveryCase,
    payment_attempt: PaymentAttempt,
    evaluated_at: datetime,
    contact_key: ContactKey | None,
    recipient: Recipient | None = None,
) -> RecoveryActionExecutionDisposition | None:
    """Judge one message by the facts as they are now, and record a refusal. None: it may go.

    A message asks for the money of its link again. So an unclear failure that nobody decided
    about needs a person here as well, also when the link was made before it (invariant 30).
    A yes about this very message holds only for the facts the person saw, both when the message
    is prepared and just before it leaves (invariants 12 and 13).
    The caller holds the locks on the approval, the action, the case and the payment attempt.
    """
    purchase = await lock_purchase_for_attempt(
        session,
        payment_attempt,
        observed_at=evaluated_at,
    )
    await lock_against_other_agents(session, purchase.id)
    incident_context = await load_active_recovery_incident_context(
        session,
        source_incident_id=recovery_case.source_incident_id,
        currency=recovery_case.currency,
        payment_method=recovery_case.payment_method,
        payment_attempt_id=recovery_case.payment_attempt_id,
        as_of=evaluated_at,
    )

    refusal = await current_contact_refusal(
        session,
        recovery_case=recovery_case,
        attempt=payment_attempt,
        channel=RecoveryChannel(action.channel or RecoveryChannel.SMS.value),
        key=contact_key,
        recipient=recipient,
    )
    recovery_case.customer_contact_allowed = refusal is None
    snapshot = build_recovery_case_snapshot(
        recovery_case,
        payment_attempt,
        incident_severity=(incident_context.severity if incident_context is not None else None),
        purchase_paid=purchase.status == PurchaseStatus.PAID.value,
        limits=await load_purchase_recovery_limits(
            session,
            purchase_id=purchase.id,
            account_id=payment_attempt.account_id,
            writing_to=person_to_write_to(recipient, contact_key),
        ),
    )
    proposal = _build_proposal(action)
    decision = evaluate_recovery_proposal(snapshot, proposal, evaluated_at=evaluated_at)
    person_needed_for = (
        (RecoveryApprovalReason.UNCERTAIN_FAILURE,)
        if snapshot.uncertain_failure_until is not None
        and await unclear_failure_without_a_yes(
            session,
            recovery_case_id=recovery_case.id,
            purchase_id=purchase.id,
            at=evaluated_at,
        )
        else ()
    )

    action.policy_outcome = decision.outcome.value
    action.policy_guardrails = [guardrail.value for guardrail in decision.guardrails]
    action.policy_check_results = [
        check.as_dict()
        for check in build_recovery_policy_checks(
            snapshot,
            proposal,
            evaluated_at=evaluated_at,
        )
    ] + (
        [approval_boundary_check(action, reasons=person_needed_for)]
        if person_needed_for
        else [
            check
            for check in (action.policy_check_results or [])
            if check.get("code") == APPROVAL_BOUNDARY_CHECK
        ]
    )
    action.policy_explanation = decision.explanation
    action.policy_evaluated_at = decision.evaluated_at

    if decision.outcome is not RecoveryPolicyOutcome.ALLOW:
        note_refusal(
            HoldPlace.MESSAGE,
            recovery_case_id=recovery_case.id,
            snapshot=snapshot,
            proposal=proposal,
            decision=decision,
            at=evaluated_at,
            person_needed=bool(person_needed_for),
        )
        if RecoveryGuardrail.CUSTOMER_MESSAGE_OPEN in decision.guardrails:
            # Nobody was written to. But the next plan now knows the customer, and waits without
            # asking Razorpay for them again.
            remember_person(action, recipient=recipient, key=contact_key)
        action.status = _policy_status(
            decision.outcome,
        ).value
        action.completed_at = evaluated_at

        await _apply_denied_case_projection(
            session,
            recovery_case,
            snapshot=snapshot,
            outcome=decision.outcome,
            executed_at=evaluated_at,
            recheck_at=temporary_refusal_recheck_at(decision, snapshot),
        )
        # A message that an older version left beside this one could not start any more, and would
        # hide that the case needs a new plan.
        await cancel_rest_of_plan(
            session, action=action, recovery_case=recovery_case, at=evaluated_at
        )
        if approval is not None and approval.status == RecoveryApprovalStatus.APPROVED.value:
            mark_approval_invalidated(
                approval,
                reason=RecoveryApprovalInvalidation.POLICY_REFUSED,
                changes=[
                    {"fact": "policy", "before": "allow", "after": guardrail.value}
                    for guardrail in decision.guardrails
                ],
                invalidated_at=evaluated_at,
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
                    "policy_outcome": decision.outcome.value,
                    "guardrails": [guardrail.value for guardrail in decision.guardrails],
                    "contact_refusal": refusal.value if refusal is not None else None,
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
                occurred_at=evaluated_at,
            ),
        )
        return _policy_disposition(decision.outcome)

    if approval is not None and not await approval_still_holds(
        session,
        approval=approval,
        action=action,
        recovery_case=recovery_case,
        purchase=purchase,
        snapshot=snapshot,
        executed_at=evaluated_at,
    ):
        return RecoveryActionExecutionDisposition.APPROVAL_INVALIDATED
    if person_needed_for:
        await return_action_for_approval(
            session,
            action=action,
            recovery_case=recovery_case,
            reasons=person_needed_for,
            threshold_minor=None,
            uncertain_failure_until=snapshot.uncertain_failure_until,
            returned_at=evaluated_at,
        )
        return RecoveryActionExecutionDisposition.RETURNED_FOR_APPROVAL
    return None


async def confirm_recovery_message_send(
    session: AsyncSession,
    *,
    prepared: PreparedRecoveryMessageAction,
    recipient: Recipient,
    answer: FreshAnswer,
    confirmed_at: datetime,
    contact_key: ContactKey | None,
    contact_hours: ContactHoursPolicy | None = None,
) -> RecoveryActionExecutionDisposition | None:
    """The last look before a message leaves. Returns None when it may.

    Asking Razorpay takes time, and the purchase may have been paid or the customer may have
    said stop meanwhile. So everything stored is read again under lock and compared with what
    was known when Razorpay was asked. The moment of sending is saved first, so a crash after
    this point is known to be one where the message may have arrived.
    """
    approval, action = await lock_approval_and_action(session, prepared.action_id)
    recovery_case = await session.scalar(
        select(RecoveryCase).where(RecoveryCase.id == prepared.recovery_case_id).with_for_update(),
    )
    if action is None or recovery_case is None:
        raise RecoveryActionNotFoundError(f"Recovery action {prepared.action_id} does not exist")
    if (
        action.status != RecoveryActionStatus.EXECUTING.value
        or action.execution_attempt_count != prepared.attempt_number
        or recovery_case.active_payment_link_id != prepared.payment_link_id
    ):
        raise RecoveryActionNotExecutableError(
            f"Recovery action {action.id} changed before its message was sent",
        )
    payment_attempt = await session.scalar(
        select(PaymentAttempt)
        .where(PaymentAttempt.id == recovery_case.payment_attempt_id)
        .with_for_update(),
    )
    if payment_attempt is None:
        raise RecoveryActionPaymentNotFoundError(
            f"Payment attempt {recovery_case.payment_attempt_id} does not exist",
        )
    refused = await _apply_message_rules(
        session,
        approval=approval,
        action=action,
        recovery_case=recovery_case,
        payment_attempt=payment_attempt,
        evaluated_at=confirmed_at,
        contact_key=contact_key,
        recipient=recipient,
    )
    if refused is not None:
        return refused
    assert payment_attempt.purchase_id is not None
    problem = judge_answer(
        answer,
        await load_known_facts(
            session,
            purchase_id=payment_attempt.purchase_id,
            recovery_case_id=recovery_case.id,
            link_id=prepared.payment_link_id,
        ),
        now=confirmed_at,
    )
    if problem is not None:
        return await _do_not_send_now(
            session,
            action=action,
            recovery_case=recovery_case,
            known=prepared.known,
            problem=problem,
            now=confirmed_at,
        )
    # The hours can end while Razorpay is asked.
    waits = await _wait_for_contact_hours(
        session,
        action=action,
        recovery_case=recovery_case,
        account_id=payment_attempt.account_id,
        contact_hours=contact_hours,
        link_expires_at=prepared.known.link_expires_at,
        already_counted=True,
        now=confirmed_at,
    )
    if waits is not None:
        return waits
    note_recipient(action, recipient=recipient, key=contact_key, at=confirmed_at)
    await append_recovery_audit_event(
        session,
        recovery_case_id=recovery_case.id,
        request=RecoveryAuditAppendRequest(
            event_type="action.recovery_message.checked",
            actor_type=RecoveryAuditActor.RAZORPAY,
            recovery_action_id=action.id,
            agent_run_id=action.agent_run_id,
            event_data={
                "asked_at": answer.asked_at.isoformat(),
                "orders_checked": len(answer.known.orders),
                "visibility": VISIBILITY,
            },
            occurred_at=confirmed_at,
        ),
    )
    return None


async def _do_not_send_now(
    session: AsyncSession,
    *,
    action: RecoveryAction,
    recovery_case: RecoveryCase,
    known: KnownFacts,
    problem: PreContactProblem,
    now: datetime,
) -> RecoveryActionExecutionDisposition:
    """Put the message off, or hand the case to a person when its link will be over.

    Nothing was handed to the customer, so this is not one of the counted attempts.
    """
    times_before = await session.scalar(
        select(func.count())
        .select_from(RecoveryAuditEvent)
        .where(
            RecoveryAuditEvent.recovery_action_id == action.id,
            RecoveryAuditEvent.event_type == POSTPONED_EVENT,
        ),
    )
    again_at = (
        None
        if problem in LINK_IS_NO_USE
        else next_try(known, times_before=times_before or 0, now=now)
    )
    action.last_error = f"Not sent: {problem.value}"
    recovery_case.version += 1
    if again_at is None:
        action.status = RecoveryActionStatus.FAILED.value
        action.completed_at = now
        recovery_case.status = RecoveryCaseStatus.ESCALATED.value
    else:
        action.status = RecoveryActionStatus.SCHEDULED.value
        action.execute_after = again_at
        action.started_at = None
        action.execution_attempt_count -= 1
        recovery_case.status = RecoveryCaseStatus.READY.value
    recovery_case.next_action_at = again_at
    await append_recovery_audit_event(
        session,
        recovery_case_id=recovery_case.id,
        request=RecoveryAuditAppendRequest(
            event_type="action.recovery_message.not_sent" if again_at is None else POSTPONED_EVENT,
            actor_type=RecoveryAuditActor.POLICY,
            recovery_action_id=action.id,
            agent_run_id=action.agent_run_id,
            event_data={
                "reason": problem.value,
                "again_at": again_at.isoformat() if again_at is not None else None,
                "orders_checked": len(known.orders),
                "visibility": VISIBILITY,
            },
            occurred_at=now,
        ),
    )
    return (
        RecoveryActionExecutionDisposition.NEEDS_PERSON
        if again_at is None
        else RecoveryActionExecutionDisposition.POSTPONED
    )


async def _wait_for_contact_hours(
    session: AsyncSession,
    *,
    action: RecoveryAction,
    recovery_case: RecoveryCase,
    account_id: str | None,
    contact_hours: ContactHoursPolicy | None,
    link_expires_at: datetime | None,
    already_counted: bool,
    now: datetime,
) -> RecoveryActionExecutionDisposition | None:
    """Put a message that the rules allow off until the shop's next opening. None: it is open.

    Only the time is stored. When it comes the message starts from the beginning: payments,
    permission, stops, outages and disputes are judged by the facts of that moment. The link and
    its approval keep their end. When the link would be over by then, a person decides.
    """
    if contact_hours is None:
        return None
    hours = contact_hours.of(account_id)
    if hours.is_open(now):
        return None
    opens_at = hours.next_open(now)
    in_time = (
        link_expires_at is not None
        and opens_at + contact_hours.minimum_link_time_left <= link_expires_at
    )
    if in_time:
        action.status = RecoveryActionStatus.SCHEDULED.value
        action.execute_after = opens_at
        action.started_at = None
        action.completed_at = None
        action.last_error = "Not sent: outside_contact_hours"
        recovery_case.status = RecoveryCaseStatus.READY.value
        recovery_case.next_action_at = opens_at
    else:
        action.status = RecoveryActionStatus.FAILED.value
        action.completed_at = now
        action.last_error = "Not sent: link_ends_before_contact_hours"
        recovery_case.status = RecoveryCaseStatus.ESCALATED.value
        recovery_case.next_action_at = None
    if already_counted:
        # Nothing was handed to the customer, so this is not one of the counted attempts.
        action.execution_attempt_count -= 1
    recovery_case.version += 1
    await append_recovery_audit_event(
        session,
        recovery_case_id=recovery_case.id,
        request=RecoveryAuditAppendRequest(
            event_type=CONTACT_HOURS_EVENT if in_time else "action.recovery_message.not_sent",
            actor_type=RecoveryAuditActor.POLICY,
            recovery_action_id=action.id,
            agent_run_id=action.agent_run_id,
            event_data={
                "reason": (
                    "outside_contact_hours" if in_time else "link_ends_before_contact_hours"
                ),
                "again_at": opens_at.isoformat() if in_time else None,
                "opens_at": opens_at.isoformat(),
                "link_ends_at": link_expires_at.isoformat() if link_expires_at else None,
                "timezone": hours.timezone,
                "hours": [hours.earliest_hour, hours.latest_hour],
            },
            occurred_at=now,
        ),
    )
    return (
        RecoveryActionExecutionDisposition.POSTPONED
        if in_time
        else RecoveryActionExecutionDisposition.NEEDS_PERSON
    )


def note_recipient(
    action: RecoveryAction, *, recipient: Recipient, key: ContactKey | None, at: datetime
) -> None:
    action.delivery_started_at = at
    remember_person(action, recipient=recipient, key=key)


def remember_person(
    action: RecoveryAction, *, recipient: Recipient | None, key: ContactKey | None
) -> None:
    person = person_to_write_to(recipient, key)
    if person is not None:
        action.recipient_key_id = person[0]
        action.recipient_fingerprints = list(person[1])


def person_to_write_to(
    recipient: Recipient | None, key: ContactKey | None
) -> tuple[str, tuple[str, ...]] | None:
    return (key.key_id, recipient.fingerprints(key)) if recipient and key else None


async def direct_email_link(
    session: AsyncSession,
    *,
    payment_attempt_id: UUID,
    recovery_case: RecoveryCase,
    medium: RazorpayPaymentLinkNotificationMedium,
) -> str | None:
    """The link's address when this Payment Lab run agreed to a direct test email."""
    if medium is not RazorpayPaymentLinkNotificationMedium.EMAIL:
        return None
    if not await session.scalar(
        select(PaymentLabRun.test_email_contact_consent).where(
            PaymentLabRun.payment_attempt_id == payment_attempt_id,
        ),
    ):
        return None
    return await session.scalar(
        select(RecoveryAction.provider_action_url).where(
            RecoveryAction.recovery_case_id == recovery_case.id,
            RecoveryAction.action_type == RecoveryActionType.CREATE_PAYMENT_LINK.value,
            RecoveryAction.provider_action_id == recovery_case.active_payment_link_id,
        ),
    )


async def prepare_recovery_message_action(
    session: AsyncSession,
    *,
    action_id: UUID,
    executed_at: datetime,
    claim_timeout: timedelta = DEFAULT_ACTION_CLAIM_TIMEOUT,
    maximum_attempts: int = DEFAULT_MAXIMUM_EXECUTION_ATTEMPTS,
    contact_key: ContactKey | None = None,
    contact_hours: ContactHoursPolicy | None = None,
) -> RecoveryMessageActionPreparation:
    """Lock, re-evaluate and claim one approved recovery-message action."""
    _require_timezone_aware(executed_at)

    if claim_timeout <= timedelta(0):
        raise ValueError(
            "Message action claim timeout must be positive",
        )

    if maximum_attempts < 1:
        raise ValueError(
            "Message action maximum attempts must be positive",
        )

    approval, action = await lock_approval_and_action(session, action_id)

    if action is None:
        raise RecoveryActionNotFoundError(
            f"Recovery action {action_id} does not exist",
        )

    if action.action_type != RecoveryActionType.SEND_RECOVERY_MESSAGE.value:
        raise RecoveryActionNotExecutableError(
            f"Recovery action {action_id} is not a recovery-message action",
        )

    if action.status == RecoveryActionStatus.SUCCEEDED.value:
        return RecoveryMessageActionPreparation(
            terminal_result=RecoveryActionExecutionResult(
                action_id=action.id,
                recovery_case_id=action.recovery_case_id,
                disposition=RecoveryActionExecutionDisposition.ALREADY_SUCCEEDED,
            ),
        )

    if (
        action.status == RecoveryActionStatus.SCHEDULED.value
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
    elif action.status not in {
        RecoveryActionStatus.ALLOWED.value,
        RecoveryActionStatus.SCHEDULED.value,
        RecoveryActionStatus.FAILED.value,
    }:
        raise RecoveryActionNotExecutableError(
            f"Recovery action {action_id} cannot execute from {action.status}",
        )

    if action.execution_attempt_count >= maximum_attempts:
        raise RecoveryActionNotExecutableError(
            f"Recovery action {action_id} reached its execution-attempt limit",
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
    if (
        action.status != RecoveryActionStatus.EXECUTING.value
        and recovery_case.status != RecoveryCaseStatus.READY.value
    ):
        # Another step of this case is running, or its plan ended while we waited for the case.
        raise RecoveryActionNotExecutableError(
            f"Recovery case {recovery_case.id} is {recovery_case.status}, not ready for a message",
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

    refused = await _apply_message_rules(
        session,
        approval=approval,
        action=action,
        recovery_case=recovery_case,
        payment_attempt=payment_attempt,
        evaluated_at=executed_at,
        contact_key=contact_key,
    )
    if refused is not None:
        return RecoveryMessageActionPreparation(
            terminal_result=RecoveryActionExecutionResult(
                action_id=action.id,
                recovery_case_id=recovery_case.id,
                disposition=refused,
            ),
        )

    if recovery_case.active_payment_link_id is None:
        raise RecoveryActionNotExecutableError(
            "Recovery message action requires an active Payment Link",
        )

    medium = _notification_medium(
        action.channel,
    )

    payment_link_url = await direct_email_link(
        session,
        payment_attempt_id=payment_attempt.id,
        recovery_case=recovery_case,
        medium=medium,
    )

    assert payment_attempt.purchase_id is not None
    known = await load_known_facts(
        session,
        purchase_id=payment_attempt.purchase_id,
        recovery_case_id=recovery_case.id,
        link_id=recovery_case.active_payment_link_id,
    )
    waits = await _wait_for_contact_hours(
        session,
        action=action,
        recovery_case=recovery_case,
        account_id=payment_attempt.account_id,
        contact_hours=contact_hours,
        link_expires_at=known.link_expires_at,
        already_counted=False,
        now=executed_at,
    )
    if waits is not None:
        return RecoveryMessageActionPreparation(
            terminal_result=RecoveryActionExecutionResult(
                action_id=action.id, recovery_case_id=recovery_case.id, disposition=waits
            ),
        )
    action.status = RecoveryActionStatus.EXECUTING.value
    action.execution_attempt_count += 1
    action.started_at = executed_at
    action.completed_at = None
    action.last_error = None

    recovery_case.status = RecoveryCaseStatus.EXECUTING.value
    recovery_case.next_action_at = None
    recovery_case.version += 1

    await append_recovery_audit_event(
        session,
        recovery_case_id=recovery_case.id,
        request=RecoveryAuditAppendRequest(
            event_type="action.recovery_message.started",
            actor_type=RecoveryAuditActor.WORKER,
            recovery_action_id=action.id,
            agent_run_id=action.agent_run_id,
            event_data={
                "attempt_number": action.execution_attempt_count,
                "channel": medium.value,
                "provider_action_id": recovery_case.active_payment_link_id,
            },
            occurred_at=executed_at,
        ),
    )

    return RecoveryMessageActionPreparation(
        prepared=PreparedRecoveryMessageAction(
            action_id=action.id,
            recovery_case_id=recovery_case.id,
            provider_payment_id=payment_attempt.provider_payment_id,
            payment_link_id=recovery_case.active_payment_link_id,
            medium=medium,
            attempt_number=action.execution_attempt_count,
            known=known,
            direct_email_eligible=payment_link_url is not None,
            payment_link_url=payment_link_url,
            amount_minor=payment_attempt.amount_minor,
            currency=payment_attempt.currency,
            account_id=payment_attempt.account_id,
        ),
    )


def _at_the_hours_of(
    policy: ReminderPolicy | None, contact_hours: ContactHoursPolicy | None, account_id: str | None
) -> ReminderPolicy | None:
    if policy is None or contact_hours is None:
        return policy
    return policy.within(contact_hours.of(account_id))


def plan_reminder(
    recovery_case: RecoveryCase, *, first_message_at: datetime, policy: ReminderPolicy | None
) -> None:
    """The first message went out. Note when its one reminder is looked at."""
    if policy is None or recovery_case.reminder_status is not None:
        return
    recovery_case.reminder_status = "waiting"
    recovery_case.reminder_due_at = first_reminder_time(first_message_at, policy)


async def complete_recovery_message_action(
    session: AsyncSession,
    *,
    prepared: PreparedRecoveryMessageAction,
    completed_at: datetime,
    provider_action_id: str | None = None,
    provider_action_status: str | None = None,
    audit_actor: RecoveryAuditActor = RecoveryAuditActor.RAZORPAY,
    reminder_policy: ReminderPolicy | None = None,
) -> RecoveryActionExecutionResult:
    _require_timezone_aware(completed_at)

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
            disposition=RecoveryActionExecutionDisposition.ALREADY_SUCCEEDED,
        )

    if action.status != RecoveryActionStatus.EXECUTING.value:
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
    action.provider_action_id = provider_action_id or prepared.payment_link_id
    action.provider_action_status = provider_action_status or f"notified_{prepared.medium.value}"
    action.completed_at = completed_at
    action.last_error = None

    recovery_case.last_customer_contact_at = completed_at
    plan_reminder(recovery_case, first_message_at=completed_at, policy=reminder_policy)
    recovery_case.status = RecoveryCaseStatus.WAITING.value
    recovery_case.next_action_at = None
    recovery_case.version += 1

    await append_recovery_audit_event(
        session,
        recovery_case_id=recovery_case.id,
        request=RecoveryAuditAppendRequest(
            event_type="action.recovery_message.succeeded",
            actor_type=audit_actor,
            recovery_action_id=action.id,
            agent_run_id=action.agent_run_id,
            event_data={
                "attempt_number": action.execution_attempt_count,
                "channel": prepared.medium.value,
                "provider_action_id": action.provider_action_id,
                "provider_action_status": action.provider_action_status,
            },
            occurred_at=completed_at,
        ),
    )

    return RecoveryActionExecutionResult(
        action_id=action.id,
        recovery_case_id=recovery_case.id,
        disposition=RecoveryActionExecutionDisposition.SUCCEEDED,
    )


async def fail_recovery_message_action(
    session: AsyncSession,
    *,
    prepared: PreparedRecoveryMessageAction,
    error: RecoveryMessageProviderError,
    failed_at: datetime,
    maximum_attempts: int = DEFAULT_MAXIMUM_EXECUTION_ATTEMPTS,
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

    retryable = (
        error.retryable
        and not error.delivery_attempted
        and action.execution_attempt_count < maximum_attempts
    )

    action.status = RecoveryActionStatus.FAILED.value
    action.completed_at = failed_at
    action.last_error = (
        f"{type(error).__name__}: "
        f"retryable={str(retryable).lower()} "
        f"delivery_attempted={str(error.delivery_attempted).lower()}"
    )

    if error.status_code is not None:
        action.last_error += f" status_code={error.status_code}"

    if retryable:
        recovery_case.status = RecoveryCaseStatus.READY.value
        recovery_case.next_action_at = failed_at
    else:
        recovery_case.status = RecoveryCaseStatus.ESCALATED.value
        recovery_case.next_action_at = None

    recovery_case.version += 1

    await append_recovery_audit_event(
        session,
        recovery_case_id=recovery_case.id,
        request=RecoveryAuditAppendRequest(
            event_type="action.recovery_message.failed",
            actor_type=RecoveryAuditActor.RAZORPAY,
            recovery_action_id=action.id,
            agent_run_id=action.agent_run_id,
            event_data={
                "attempt_number": action.execution_attempt_count,
                "channel": prepared.medium.value,
                "provider_action_id": prepared.payment_link_id,
                "retryable": retryable,
                "delivery_attempted": error.delivery_attempted,
                "provider_status_code": error.status_code,
                "error_type": type(error).__name__,
            },
            occurred_at=failed_at,
        ),
    )

    return retryable


@counts_holds
async def execute_recovery_message_action(
    session_factory: SessionFactory,
    *,
    action_id: UUID,
    customer_provider: RazorpayPaymentCustomerProvider,
    notification_provider: RazorpayPaymentLinkNotificationProvider,
    payment_providers: PreContactProviders,
    executed_at: datetime,
    clock: Clock | None = None,
    direct_email_provider: ResendRecoveryEmailProvider | None = None,
    direct_email_recipient: str | None = None,
    claim_timeout: timedelta = DEFAULT_ACTION_CLAIM_TIMEOUT,
    maximum_attempts: int = DEFAULT_MAXIMUM_EXECUTION_ATTEMPTS,
    contact_key: ContactKey | None = None,
    reminder_policy: ReminderPolicy | None = None,
    contact_hours: ContactHoursPolicy | None = None,
) -> RecoveryActionExecutionResult:
    """Execute one policy-approved recovery notification safely.

    ``clock`` tells the real time while the message is prepared. Without it time stands
    still at ``executed_at``, which only a simulation or a test may want.
    """
    _require_timezone_aware(executed_at)
    clock = clock or (lambda: executed_at)

    async with session_factory.begin() as prepare_session:
        preparation = await prepare_recovery_message_action(
            prepare_session,
            action_id=action_id,
            executed_at=executed_at,
            claim_timeout=claim_timeout,
            maximum_attempts=maximum_attempts,
            contact_key=contact_key,
            contact_hours=contact_hours,
        )

    if preparation.terminal_result is not None:
        return preparation.terminal_result

    prepared = preparation.prepared

    if prepared is None:
        raise RuntimeError(
            "Recovery message preparation returned no result",
        )
    reminder_policy = _at_the_hours_of(reminder_policy, contact_hours, prepared.account_id)

    async def refused(recipient: Recipient) -> RecoveryActionExecutionResult | None:
        # Last, so that the answer is as fresh as possible. No lock is held here.
        answer = await ask_razorpay(payment_providers, prepared.known, clock=clock)
        async with session_factory.begin() as confirm_session:
            disposition = await confirm_recovery_message_send(
                confirm_session,
                prepared=prepared,
                recipient=recipient,
                answer=answer,
                confirmed_at=clock(),
                contact_key=contact_key,
                contact_hours=contact_hours,
            )
        if disposition is None:
            return None
        if answer.problem is PreContactProblem.PAYMENT_BEING_CHECKED:
            # A transaction of its own: payment checks take their locks in another order.
            async with session_factory.begin() as check_session:
                await check_purchase_payments_now(
                    check_session, purchase_id=prepared.known.purchase_id, now=clock()
                )
        return RecoveryActionExecutionResult(
            action_id=prepared.action_id,
            recovery_case_id=prepared.recovery_case_id,
            disposition=disposition,
        )

    try:
        if (
            prepared.direct_email_eligible
            and direct_email_provider is not None
            and direct_email_recipient is not None
            and prepared.payment_link_url is not None
        ):
            denied = await refused(Recipient(email=direct_email_recipient))
            if denied is not None:
                return denied
            result = await direct_email_provider.send_recovery_email(
                recipient=direct_email_recipient,
                payment_link_url=prepared.payment_link_url,
                amount_minor=prepared.amount_minor,
                currency=prepared.currency,
                # Keep retries for one action tied to the same provider request.
                # This is deliberately independent of recipient/contact data.
                idempotency_key=f"recovery-message/{prepared.action_id}",
            )
            async with session_factory.begin() as completion_session:
                return await complete_recovery_message_action(
                    completion_session,
                    prepared=prepared,
                    completed_at=clock(),
                    provider_action_id=result.id,
                    provider_action_status="direct_email_accepted",
                    audit_actor=RecoveryAuditActor.SYSTEM,
                    reminder_policy=reminder_policy,
                )

        customer = await customer_provider.fetch_payment_customer(
            prepared.provider_payment_id,
        )

        if not _has_contact_for_medium(
            medium=prepared.medium,
            email=customer.email,
            contact=customer.contact,
        ):
            raise RecoveryMessageProviderError(
                "Recovery message contact is unavailable for the selected channel",
                retryable=False,
                delivery_attempted=False,
            )

        denied = await refused(Recipient(phone=customer.contact, email=customer.email))
        if denied is not None:
            return denied

        await notification_provider.send_notification(
            payment_link_id=prepared.payment_link_id,
            medium=prepared.medium,
        )
    except RazorpayPaymentCustomerProviderError as error:
        provider_error = RecoveryMessageProviderError(
            "Razorpay payment customer lookup failed",
            retryable=error.retryable,
            delivery_attempted=False,
            status_code=error.status_code,
        )
    except RazorpayPaymentLinkNotificationError as error:
        provider_error = RecoveryMessageProviderError(
            "Razorpay payment-link notification failed",
            retryable=False,
            delivery_attempted=True,
            status_code=error.status_code,
        )
    except ResendRecoveryEmailError as error:
        provider_error = RecoveryMessageProviderError(
            "Resend recovery email failed",
            retryable=error.retryable,
            delivery_attempted=True,
            status_code=error.status_code,
        )
    except RecoveryMessageProviderError as error:
        provider_error = error
    else:
        async with session_factory.begin() as completion_session:
            return await complete_recovery_message_action(
                completion_session,
                prepared=prepared,
                completed_at=clock(),
                reminder_policy=reminder_policy,
            )

    async with session_factory.begin() as failure_session:
        retryable = await fail_recovery_message_action(
            failure_session,
            prepared=prepared,
            error=provider_error,
            failed_at=clock(),
            maximum_attempts=maximum_attempts,
        )

    raise RecoveryMessageProviderFailure(
        "Recovery message execution failed",
        retryable=retryable,
        status_code=provider_error.status_code,
    ) from provider_error


async def settle_interrupted_messages(
    session_factory: SessionFactory,
    *,
    reference_time: datetime,
    claim_timeout: timedelta = DEFAULT_ACTION_CLAIM_TIMEOUT,
    maximum_attempts: int = DEFAULT_MAXIMUM_EXECUTION_ATTEMPTS,
    reminder_policy: ReminderPolicy | None = None,
    contact_hours: ContactHoursPolicy | None = None,
) -> int:
    """Finish messages whose worker died half way.

    Before the hand-over the message is tried again. After it the message may have arrived:
    it counts as a contact and is never sent a second time.
    """
    interrupted = (
        RecoveryAction.action_type == RecoveryActionType.SEND_RECOVERY_MESSAGE.value,
        RecoveryAction.status == RecoveryActionStatus.EXECUTING.value,
        RecoveryAction.started_at <= reference_time - claim_timeout,
    )
    async with session_factory() as session:
        action_ids = (
            await session.scalars(
                select(RecoveryAction.id).where(*interrupted).order_by(RecoveryAction.started_at),
            )
        ).all()
    settled = 0
    for action_id in action_ids:
        async with session_factory.begin() as session:
            action = await session.scalar(
                select(RecoveryAction)
                .where(RecoveryAction.id == action_id, *interrupted)
                .with_for_update(skip_locked=True),
            )
            if action is None:
                continue
            recovery_case = await session.scalar(
                select(RecoveryCase)
                .where(RecoveryCase.id == action.recovery_case_id)
                .with_for_update(),
            )
            if recovery_case is None:
                continue
            account_id = await session.scalar(
                select(PaymentAttempt.account_id).where(
                    PaymentAttempt.id == recovery_case.payment_attempt_id
                ),
            )
            _settle_interrupted_message(
                action,
                recovery_case,
                settled_at=reference_time,
                maximum_attempts=maximum_attempts,
                reminder_policy=_at_the_hours_of(reminder_policy, contact_hours, account_id),
            )
            await append_recovery_audit_event(
                session,
                recovery_case_id=recovery_case.id,
                request=RecoveryAuditAppendRequest(
                    event_type="action.recovery_message.interrupted",
                    actor_type=RecoveryAuditActor.WORKER,
                    recovery_action_id=action.id,
                    agent_run_id=action.agent_run_id,
                    event_data={
                        "attempt_number": action.execution_attempt_count,
                        "may_have_arrived": action.delivery_started_at is not None,
                        "reminder": action.reminder_of_action_id is not None,
                    },
                    occurred_at=reference_time,
                ),
            )
            settled += 1
    return settled


def _settle_interrupted_message(
    action: RecoveryAction,
    recovery_case: RecoveryCase,
    *,
    settled_at: datetime,
    maximum_attempts: int,
    reminder_policy: ReminderPolicy | None,
) -> None:
    handed_over_at = action.delivery_started_at
    action.status = RecoveryActionStatus.FAILED.value
    action.completed_at = settled_at
    recovery_case.version += 1
    still_executing = recovery_case.status == RecoveryCaseStatus.EXECUTING.value
    if handed_over_at is None:
        action.last_error = "Interrupted before the message was handed over"
        if still_executing:
            retry = action.execution_attempt_count < maximum_attempts
            recovery_case.status = (
                RecoveryCaseStatus.READY.value if retry else RecoveryCaseStatus.ESCALATED.value
            )
            recovery_case.next_action_at = settled_at if retry else None
        return
    action.last_error = "Interrupted while sending. The message may have arrived"
    recovery_case.last_customer_contact_at = max(
        filter(None, (recovery_case.last_customer_contact_at, handed_over_at)),
    )
    if action.reminder_of_action_id is not None:
        recovery_case.reminder_status = "skipped"
        recovery_case.reminder_due_at = None
        recovery_case.reminder_reason = ReminderReason.DELIVERY_UNKNOWN.value
    elif still_executing:
        recovery_case.status = RecoveryCaseStatus.WAITING.value
        recovery_case.next_action_at = None
        plan_reminder(recovery_case, first_message_at=handed_over_at, policy=reminder_policy)
