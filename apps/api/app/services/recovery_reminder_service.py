"""Send the one reminder a customer may get, for the link they already have.

Every reminder is judged twice. First by the stored facts. Then Razorpay is asked about
the contact, the link and every order of the purchase (``pre_contact_check``), and the stored
facts are judged again under lock just before sending. The intent is saved before the
message leaves, so a crash can lose a reminder but never send two. Nothing here can create a link.
"""

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
from uuid import UUID, uuid4

from sqlalchemy import Select, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models.payment import PaymentAttempt
from app.db.models.purchase import PurchaseStatus
from app.db.models.recovery import (
    RecoveryAction,
    RecoveryActionStatus,
    RecoveryAuditActor,
    RecoveryCase,
)
from app.domain.recovery import (
    DEFAULT_REMINDER_POLICY,
    REMINDER_RECHECK,
    ContactHoursPolicy,
    RecoveryActionProposal,
    RecoveryActionType,
    RecoveryChannel,
    RecoveryPolicyDecision,
    RecoveryPolicyOutcome,
    ReminderDecision,
    ReminderOutcome,
    ReminderPolicy,
    ReminderReason,
    build_recovery_policy_checks,
    decide_reminder,
    evaluate_recovery_proposal,
)
from app.domain.recovery.contact_permission import ContactRefusal
from app.domain.recovery.outage_holds import HoldClass, SecondAnswer, without_outage
from app.domain.recovery.reminder import later
from app.integrations.razorpay.orders import RazorpayOrderProvider
from app.integrations.razorpay.payment_customers import (
    RazorpayPaymentCustomerProvider,
    RazorpayPaymentCustomerProviderError,
)
from app.integrations.razorpay.payment_link_notifications import (
    RazorpayPaymentLinkNotificationError,
    RazorpayPaymentLinkNotificationMedium,
    RazorpayPaymentLinkNotificationProvider,
)
from app.integrations.razorpay.payment_links import RazorpayPaymentLinkProvider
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
)
from app.services.purchase_service import TERMINAL_CASE_STATUS_VALUES, lock_purchase_for_attempt
from app.services.recovery_approval_service import unclear_failure_without_a_yes
from app.services.recovery_audit_store import (
    RecoveryAuditAppendRequest,
    append_recovery_audit_event,
)
from app.services.recovery_incident_context import load_active_recovery_incident_context
from app.services.recovery_limits import build_recovery_case_snapshot, load_purchase_recovery_limits
from app.services.recovery_message_executor import (
    direct_email_link,
    note_recipient,
    person_to_write_to,
)

LOGGER = logging.getLogger("reclaimrail.recovery-reminder")
SessionFactory = async_sessionmaker[AsyncSession]


@dataclass(frozen=True, slots=True)
class ReminderProviders:
    links: RazorpayPaymentLinkProvider
    orders: RazorpayOrderProvider
    customers: RazorpayPaymentCustomerProvider
    notifications: RazorpayPaymentLinkNotificationProvider
    direct_email: ResendRecoveryEmailProvider | None = None
    direct_email_recipient: str | None = None


@dataclass(slots=True)
class RecoveryReminderBatchResult:
    checked: int = 0
    sent: int = 0
    postponed: int = 0
    skipped: int = 0
    not_accepted: int = 0
    failed_case_ids: list[UUID] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class _Facts:
    """One reading of the stored facts, taken under lock."""

    decision: ReminderDecision
    rules: RecoveryPolicyDecision
    checks: list[dict[str, str]]
    recovery_case: RecoveryCase
    attempt: PaymentAttempt
    first_message: RecoveryAction
    purchase_id: UUID
    # None only when the case has no link, and then nothing is sent.
    known: KnownFacts | None


@dataclass(frozen=True, slots=True)
class _Outgoing:
    action_id: UUID
    payment_link_id: str
    medium: RazorpayPaymentLinkNotificationMedium
    direct_email_url: str | None
    amount_minor: int
    currency: str


async def discover_due_reminder_case_ids(
    session: AsyncSession, *, reference_time: datetime, batch_size: int
) -> tuple[UUID, ...]:
    result = await session.scalars(
        select(RecoveryCase.id)
        .where(
            RecoveryCase.reminder_status == "waiting",
            or_(
                RecoveryCase.reminder_due_at <= reference_time,
                # Nothing is left to remind of, so the page should not promise it.
                RecoveryCase.status.in_(TERMINAL_CASE_STATUS_VALUES),
                RecoveryCase.link_withdrawal_reason.is_not(None),
            ),
        )
        .order_by(RecoveryCase.reminder_due_at, RecoveryCase.id)
        .limit(batch_size),
    )
    return tuple(result.all())


def _first_message(recovery_case_id: UUID) -> Select[tuple[RecoveryAction]]:
    return (
        select(RecoveryAction)
        .where(
            RecoveryAction.recovery_case_id == recovery_case_id,
            RecoveryAction.action_type == RecoveryActionType.SEND_RECOVERY_MESSAGE.value,
            RecoveryAction.reminder_of_action_id.is_(None),
            or_(
                RecoveryAction.status == RecoveryActionStatus.SUCCEEDED.value,
                RecoveryAction.delivery_started_at.is_not(None),
            ),
        )
        .order_by(RecoveryAction.completed_at.desc())
        .limit(1)
    )


async def _load_facts(
    session: AsyncSession,
    *,
    recovery_case_id: UUID,
    now: datetime,
    policy: ReminderPolicy,
    contact_hours: ContactHoursPolicy | None,
    key: ContactKey | None,
    recipient: Recipient | None,
) -> _Facts | None:
    """Lock the case, its payment and its purchase, and judge the reminder."""
    # Action, then case: the order of the application. The row of the reminder points at the first
    # message, which takes this same light lock. Taken only then, with the case in hand, it would
    # wait for somebody who holds the action and waits for the case (T-180).
    first_id = await session.scalar(
        _first_message(recovery_case_id).with_only_columns(RecoveryAction.id)
    )
    await session.execute(
        select(RecoveryAction.id)
        .where(RecoveryAction.id == first_id)
        .with_for_update(read=True, key_share=True),
    )
    recovery_case = await session.scalar(
        select(RecoveryCase)
        .where(RecoveryCase.id == recovery_case_id, RecoveryCase.reminder_status == "waiting")
        .with_for_update(),
    )
    if recovery_case is None:
        return None
    attempt = await session.scalar(
        select(PaymentAttempt)
        .where(PaymentAttempt.id == recovery_case.payment_attempt_id)
        .with_for_update(),
    )
    first_message = await session.scalar(_first_message(recovery_case_id))
    if attempt is None or first_message is None or first_message.channel is None:
        raise RuntimeError(f"Recovery case {recovery_case_id} has a reminder without a message")
    if first_message.id != first_id:
        # It changed while we waited, and the new one is not locked. The next round looks again.
        return None
    purchase = await lock_purchase_for_attempt(session, attempt, observed_at=now)
    await lock_against_other_agents(session, purchase.id)
    link = await session.scalar(
        select(RecoveryAction).where(
            RecoveryAction.recovery_case_id == recovery_case_id,
            RecoveryAction.action_type == RecoveryActionType.CREATE_PAYMENT_LINK.value,
            RecoveryAction.provider_action_id == recovery_case.active_payment_link_id,
        ),
    )
    incident = await load_active_recovery_incident_context(
        session,
        source_incident_id=recovery_case.source_incident_id,
        currency=recovery_case.currency,
        payment_method=recovery_case.payment_method,
        payment_attempt_id=recovery_case.payment_attempt_id,
        as_of=now,
    )
    refusal = await current_contact_refusal(
        session,
        recovery_case=recovery_case,
        attempt=attempt,
        channel=RecoveryChannel(first_message.channel),
        key=key,
        recipient=recipient,
    )
    recovery_case.customer_contact_allowed = refusal is None
    snapshot = build_recovery_case_snapshot(
        recovery_case,
        attempt,
        incident_severity=incident.severity if incident is not None else None,
        purchase_paid=purchase.status == PurchaseStatus.PAID.value,
        limits=await load_purchase_recovery_limits(
            session,
            purchase_id=purchase.id,
            account_id=attempt.account_id,
            writing_to=person_to_write_to(recipient, key),
        ),
    )
    proposal = RecoveryActionProposal(
        action_type=RecoveryActionType.SEND_RECOVERY_MESSAGE,
        reason="Remind the customer once about the link they already have",
        channel=RecoveryChannel(first_message.channel),
    )
    rules = evaluate_recovery_proposal(snapshot, proposal, evaluated_at=now)
    first_message_at = first_message.delivery_started_at or first_message.completed_at
    assert first_message_at is not None
    decide = partial(
        decide_reminder,
        first_message_at=first_message_at,
        link_was_sent=(
            link is not None
            and link.completed_at is not None
            and link.completed_at <= first_message_at
        ),
        link_expires_at=link.provider_action_expires_at if link is not None else None,
        link_withdrawn=recovery_case.link_withdrawal_reason is not None,
        now=now,
        policy=(
            policy.within(contact_hours.of(attempt.account_id))
            if contact_hours is not None
            else policy
        ),
    )
    decision = decide(snapshot, rules)

    def also(answer: SecondAnswer) -> SecondAnswer:
        """A reminder has times of its own, which the policy does not know."""
        free = without_outage(snapshot)
        second = decide(free, evaluate_recovery_proposal(free, proposal, evaluated_at=now))
        if second.outcome is ReminderOutcome.SEND or second.reason is None:
            return answer
        return SecondAnswer(
            answer.rule, HoldClass.OTHER_REASON, answer.others or (second.reason.value,)
        )

    note_refusal(
        HoldPlace.REMINDER,
        recovery_case_id=recovery_case.id,
        snapshot=snapshot,
        proposal=proposal,
        decision=rules,
        at=now,
        # Without a yes after an unclear failure no reminder goes out.
        needs_a_yes=snapshot.uncertain_failure_until is not None,
        also=also,
    )
    if decision.reason is ReminderReason.PERMISSION_MISSING and refusal is not None:
        decision = _never(
            {
                ContactRefusal.NOT_GIVEN: ReminderReason.PERMISSION_MISSING,
                ContactRefusal.WITHDRAWN: ReminderReason.PERMISSION_WITHDRAWN,
                ContactRefusal.CANNOT_CHECK: ReminderReason.PERMISSION_CANNOT_BE_CHECKED,
            }[refusal],
        )
    if (
        decision.outcome is ReminderOutcome.SEND
        and snapshot.uncertain_failure_until is not None
        and await unclear_failure_without_a_yes(
            session, recovery_case_id=recovery_case.id, purchase_id=purchase.id, at=now
        )
    ):
        # The customer has the link already. Saying nothing is always safe, so nobody is asked.
        decision = _never(ReminderReason.UNCLEAR_FAILURE)
    return _Facts(
        decision=decision,
        rules=rules,
        checks=[
            check.as_dict()
            for check in build_recovery_policy_checks(snapshot, proposal, evaluated_at=now)
        ],
        recovery_case=recovery_case,
        attempt=attempt,
        first_message=first_message,
        purchase_id=purchase.id,
        known=(
            await load_known_facts(
                session,
                purchase_id=purchase.id,
                recovery_case_id=recovery_case_id,
                link_id=recovery_case.active_payment_link_id,
            )
            if recovery_case.active_payment_link_id is not None
            else None
        ),
    )


def _never(reason: ReminderReason) -> ReminderDecision:
    return ReminderDecision(ReminderOutcome.NEVER, reason)


def _problem_decision(problem: PreContactProblem, *, now: datetime) -> ReminderDecision:
    """Anything unclear postpones the reminder. Only a link that is over ends it."""
    if problem in LINK_IS_NO_USE:
        return _never(ReminderReason.LINK_NOT_ACTIVE)
    moved = {PreContactProblem.PAYMENT_BEING_CHECKED, PreContactProblem.FACTS_CHANGED}
    return later(
        ReminderReason.PAYMENT_BEING_CHECKED
        if problem in moved
        else ReminderReason.RAZORPAY_UNAVAILABLE,
        now + REMINDER_RECHECK,
    )


async def _find_recipient(
    providers: ReminderProviders,
    *,
    provider_payment_id: str,
    direct_email: bool,
    channel: RecoveryChannel,
    now: datetime,
) -> ReminderDecision | Recipient:
    if direct_email:
        return Recipient(email=providers.direct_email_recipient)
    try:
        customer = await providers.customers.fetch_payment_customer(provider_payment_id)
    except RazorpayPaymentCustomerProviderError:
        return _problem_decision(PreContactProblem.RAZORPAY_UNAVAILABLE, now=now)
    reachable = customer.email if channel is RecoveryChannel.EMAIL else customer.contact
    if reachable is None:
        return _never(ReminderReason.NO_CONTACT_DETAILS)
    return Recipient(phone=customer.contact, email=customer.email)


async def _apply_no_send(
    session: AsyncSession, recovery_case: RecoveryCase, decision: ReminderDecision, *, now: datetime
) -> None:
    """Save why there is no reminder now. Repeated postponing adds no history."""
    assert decision.reason is not None
    changed = recovery_case.reminder_reason != decision.reason.value
    recovery_case.reminder_reason = decision.reason.value
    recovery_case.reminder_due_at = decision.check_at
    if decision.outcome is ReminderOutcome.NEVER:
        recovery_case.reminder_status = "skipped"
    if not changed and decision.outcome is ReminderOutcome.LATER:
        return
    recovery_case.version += 1
    await append_recovery_audit_event(
        session,
        recovery_case_id=recovery_case.id,
        request=RecoveryAuditAppendRequest(
            event_type=(
                "reminder.skipped"
                if decision.outcome is ReminderOutcome.NEVER
                else "reminder.postponed"
            ),
            actor_type=RecoveryAuditActor.POLICY,
            event_data={
                "reason": decision.reason.value,
                "guardrails": [item.value for item in decision.guardrails],
                "check_at": decision.check_at.isoformat() if decision.check_at else None,
            },
            occurred_at=now,
        ),
    )


async def _save_intent(
    session: AsyncSession,
    facts: _Facts,
    *,
    recipient: Recipient,
    key: ContactKey | None,
    direct_email_url: str | None,
    now: datetime,
) -> _Outgoing:
    """Write the reminder down as "being sent" before it leaves.

    The purchase number in the idempotency key makes a second reminder impossible in the
    database, whatever goes wrong above.
    """
    recovery_case, first = facts.recovery_case, facts.first_message
    sequence = await session.scalar(
        select(func.max(RecoveryAction.sequence_number)).where(
            RecoveryAction.agent_run_id == first.agent_run_id,
        ),
    )
    action = RecoveryAction(
        id=uuid4(),
        recovery_case_id=recovery_case.id,
        agent_run_id=first.agent_run_id,
        sequence_number=(sequence or 0) + 1,
        idempotency_key=f"reminder:{facts.purchase_id}",
        action_type=RecoveryActionType.SEND_RECOVERY_MESSAGE.value,
        status=RecoveryActionStatus.EXECUTING.value,
        proposal_reason="One reminder about the link the customer already has",
        channel=first.channel,
        policy_outcome=RecoveryPolicyOutcome.ALLOW.value,
        policy_guardrails=[],
        policy_check_results=facts.checks,
        policy_explanation=facts.rules.explanation,
        policy_evaluated_at=now,
        execution_attempt_count=1,
        reminder_of_action_id=first.id,
        started_at=now,
    )
    note_recipient(action, recipient=recipient, key=key, at=now)
    session.add(action)
    await session.flush()
    assert first.channel is not None and recovery_case.active_payment_link_id is not None
    assert facts.known is not None
    await append_recovery_audit_event(
        session,
        recovery_case_id=recovery_case.id,
        request=RecoveryAuditAppendRequest(
            event_type="reminder.started",
            actor_type=RecoveryAuditActor.WORKER,
            recovery_action_id=action.id,
            agent_run_id=action.agent_run_id,
            event_data={
                "channel": first.channel,
                "provider_action_id": recovery_case.active_payment_link_id,
                "reminder_of_action_id": str(first.id),
                "orders_checked": len(facts.known.orders),
                "visibility": VISIBILITY,
            },
            occurred_at=now,
        ),
    )
    return _Outgoing(
        action_id=action.id,
        payment_link_id=recovery_case.active_payment_link_id,
        medium=RazorpayPaymentLinkNotificationMedium(first.channel),
        direct_email_url=direct_email_url,
        amount_minor=recovery_case.amount_minor,
        currency=recovery_case.currency,
    )


async def _finish(
    session: AsyncSession,
    outgoing: _Outgoing,
    *,
    provider_id: str | None,
    problem: ReminderReason | None,
    now: datetime,
) -> None:
    action = await session.scalar(
        select(RecoveryAction).where(RecoveryAction.id == outgoing.action_id).with_for_update(),
    )
    if action is None or action.status != RecoveryActionStatus.EXECUTING.value:
        return
    recovery_case = await session.scalar(
        select(RecoveryCase).where(RecoveryCase.id == action.recovery_case_id).with_for_update(),
    )
    assert recovery_case is not None
    action.completed_at = now
    if problem is None:
        action.status = RecoveryActionStatus.SUCCEEDED.value
        action.provider_action_id = provider_id or outgoing.payment_link_id
        action.provider_action_status = (
            "direct_email_accepted" if provider_id else f"notified_{outgoing.medium.value}"
        )
    else:
        action.status = RecoveryActionStatus.FAILED.value
        action.last_error = f"Reminder: {problem.value}"
    # The case may have been closed while the message was on its way. Its state is kept.
    recovery_case.last_customer_contact_at = now
    recovery_case.reminder_status = "sent" if problem is None else "skipped"
    recovery_case.reminder_due_at = None
    recovery_case.reminder_reason = problem.value if problem is not None else None
    recovery_case.version += 1
    await append_recovery_audit_event(
        session,
        recovery_case_id=recovery_case.id,
        request=RecoveryAuditAppendRequest(
            event_type="reminder.sent" if problem is None else "reminder.not_sent",
            actor_type=RecoveryAuditActor.SYSTEM if provider_id else RecoveryAuditActor.RAZORPAY,
            recovery_action_id=action.id,
            agent_run_id=action.agent_run_id,
            event_data={
                "channel": outgoing.medium.value,
                "provider_action_id": outgoing.payment_link_id,
                "reason": problem.value if problem is not None else None,
            },
            occurred_at=now,
        ),
    )


async def _send(
    providers: ReminderProviders, outgoing: _Outgoing
) -> tuple[str | None, ReminderReason | None]:
    """One try. A reminder is never worth the risk of a second one."""
    try:
        if outgoing.direct_email_url is not None and providers.direct_email is not None:
            sent = await providers.direct_email.send_recovery_email(
                recipient=providers.direct_email_recipient or "",
                payment_link_url=outgoing.direct_email_url,
                amount_minor=outgoing.amount_minor,
                currency=outgoing.currency,
                idempotency_key=f"recovery-reminder/{outgoing.action_id}",
                reminder=True,
            )
            return sent.id, None
        await providers.notifications.send_notification(
            payment_link_id=outgoing.payment_link_id, medium=outgoing.medium
        )
    except (RazorpayPaymentLinkNotificationError, ResendRecoveryEmailError) as error:
        refused = error.status_code is not None and 400 <= error.status_code < 500
        return None, ReminderReason.NOT_ACCEPTED if refused else ReminderReason.DELIVERY_UNKNOWN
    return None, None


@counts_holds
async def run_one_reminder(
    session_factory: SessionFactory,
    *,
    recovery_case_id: UUID,
    providers: ReminderProviders,
    now: datetime,
    clock: Clock | None = None,
    policy: ReminderPolicy = DEFAULT_REMINDER_POLICY,
    contact_key: ContactKey | None = None,
    contact_hours: ContactHoursPolicy | None = None,
) -> ReminderDecision | None:
    """Returns the decision, or None when the case has no waiting reminder any more.

    ``clock`` tells the real time while Razorpay is asked. Without it time stands still at
    ``now``, which only a simulation or a test may want.
    """
    clock = clock or (lambda: now)
    async with session_factory.begin() as session:
        facts = await _load_facts(
            session,
            recovery_case_id=recovery_case_id,
            now=now,
            policy=policy,
            contact_hours=contact_hours,
            key=contact_key,
            recipient=None,
        )
        if facts is None:
            return None
        if facts.decision.outcome is not ReminderOutcome.SEND:
            await _apply_no_send(session, facts.recovery_case, facts.decision, now=now)
            return facts.decision
        assert facts.first_message.channel is not None
        channel = RecoveryChannel(facts.first_message.channel)
        email_url = (
            await direct_email_link(
                session,
                payment_attempt_id=facts.attempt.id,
                recovery_case=facts.recovery_case,
                medium=RazorpayPaymentLinkNotificationMedium(channel.value),
            )
            if providers.direct_email is not None and providers.direct_email_recipient is not None
            else None
        )
        link_id = facts.recovery_case.active_payment_link_id
        assert link_id is not None
        known, payment_id = facts.known, facts.attempt.provider_payment_id
        purchase_id = facts.purchase_id
        assert known is not None

    # No lock is held while Razorpay is asked. The payments come last, to be as fresh as possible.
    recipient = await _find_recipient(
        providers,
        provider_payment_id=payment_id,
        direct_email=email_url is not None,
        channel=channel,
        now=now,
    )
    answer: FreshAnswer | None = None
    if isinstance(recipient, Recipient):
        answer = await ask_razorpay(
            PreContactProviders(links=providers.links, orders=providers.orders), known, clock=clock
        )
        now = clock()

    async with session_factory.begin() as session:
        facts = await _load_facts(
            session,
            recovery_case_id=recovery_case_id,
            now=now,
            policy=policy,
            contact_hours=contact_hours,
            key=contact_key,
            recipient=recipient if isinstance(recipient, Recipient) else None,
        )
        if facts is None:
            return None
        decision = facts.decision
        outgoing: _Outgoing | None = None
        if decision.outcome is ReminderOutcome.SEND:
            if isinstance(recipient, ReminderDecision):
                decision = recipient
            else:
                assert answer is not None and facts.known is not None
                problem = judge_answer(answer, facts.known, now=now)
                if problem is not None:
                    decision = _problem_decision(problem, now=now)
        if decision.outcome is ReminderOutcome.SEND:
            assert isinstance(recipient, Recipient)
            outgoing = await _save_intent(
                session,
                facts,
                recipient=recipient,
                key=contact_key,
                direct_email_url=email_url,
                now=now,
            )
        else:
            await _apply_no_send(session, facts.recovery_case, decision, now=now)

    if outgoing is None:
        if decision.reason is ReminderReason.PAYMENT_BEING_CHECKED:
            # A transaction of its own: payment checks take their locks in another order.
            async with session_factory.begin() as session:
                await check_purchase_payments_now(session, purchase_id=purchase_id, now=now)
        return decision

    provider_id, not_sent = await _send(providers, outgoing)
    now = clock()
    async with session_factory.begin() as session:
        await _finish(session, outgoing, provider_id=provider_id, problem=not_sent, now=now)
    return decision if not_sent is None else _never(not_sent)


async def run_recovery_reminder_batch(
    session_factory: SessionFactory,
    *,
    providers: ReminderProviders,
    reference_time: datetime,
    clock: Clock | None = None,
    batch_size: int = 25,
    policy: ReminderPolicy = DEFAULT_REMINDER_POLICY,
    contact_key: ContactKey | None = None,
    contact_hours: ContactHoursPolicy | None = None,
) -> RecoveryReminderBatchResult:
    if reference_time.tzinfo is None or reference_time.utcoffset() is None:
        raise ValueError("Reminder time must be timezone-aware")
    if not 1 <= batch_size <= 100:
        raise ValueError("Reminder batch size must be between 1 and 100")
    async with session_factory() as session:
        case_ids = await discover_due_reminder_case_ids(
            session, reference_time=reference_time, batch_size=batch_size
        )
    result = RecoveryReminderBatchResult(checked=len(case_ids))
    for case_id in case_ids:
        try:
            decision = await run_one_reminder(
                session_factory,
                recovery_case_id=case_id,
                providers=providers,
                now=clock() if clock is not None else reference_time,
                clock=clock,
                policy=policy,
                contact_key=contact_key,
                contact_hours=contact_hours,
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            LOGGER.exception("Reminder for recovery case %s could not be handled", case_id)
            result.failed_case_ids.append(case_id)
            # A fault must not turn into a stream of Razorpay calls.
            async with session_factory.begin() as session:
                await session.execute(
                    update(RecoveryCase)
                    .where(RecoveryCase.id == case_id, RecoveryCase.reminder_status == "waiting")
                    .values(reminder_due_at=reference_time + REMINDER_RECHECK),
                )
            continue
        if decision is None:
            continue
        if decision.outcome is ReminderOutcome.SEND:
            result.sent += 1
        elif decision.outcome is ReminderOutcome.LATER:
            result.postponed += 1
        elif decision.reason in {ReminderReason.NOT_ACCEPTED, ReminderReason.DELIVERY_UNKNOWN}:
            result.not_accepted += 1
        else:
            result.skipped += 1
    return result
