"""Makes, stores and reads the decision about one recovery case.

It uses the facts, the policy and the reminder rules that exist already. A stored decision is
evidence: planning, approval and execution ask the policy again and never read this table to
allow something. The only use in the product is the other way round: a hold that has not changed
is not planned a second time.
"""

import logging
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Final
from uuid import UUID

from sqlalchemy import Select, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.db.models.customer_message import CustomerMessage, CustomerMessageAIJob
from app.db.models.intelligence import ProviderDowntimeRecord
from app.db.models.investigation import (
    RecoveryInvestigationAdvice,
    RecoveryInvestigationFinding,
    RecoveryInvestigationSession,
)
from app.db.models.payment import PaymentAttempt
from app.db.models.purchase import Purchase, PurchaseStatus
from app.db.models.recovery import RecoveryAction, RecoveryActionStatus, RecoveryCase
from app.db.models.recovery_decision import RecoveryDecisionRecord
from app.domain.customer_messages.claims import PauseKind, ReviewReason, pause_kind
from app.domain.incidents.downtime import NOTICE_LABELS, NoticeOrigin
from app.domain.incidents.lifecycle import EVIDENCE_LABELS, EvidenceKind
from app.domain.investigation import InvestigationStatus, NextStep
from app.domain.purchase_investigation.connections import (
    EvidenceConnection,
    find_connections,
    suggested_connections,
)
from app.domain.purchase_investigation.facts import (
    ORDER_VISIBILITY,
    ForeignEvidenceError,
    PurchaseFacts,
)
from app.domain.purchase_investigation.gaps import find_gaps
from app.domain.recovery import (
    DEFAULT_RECOVERY_POLICY,
    ContactHours,
    ContactHoursPolicy,
    RecoveryActionType,
    RecoveryCaseSnapshot,
    RecoveryCaseStatus,
)
from app.domain.recovery.intervention import (
    DECISION_VERSION,
    LOOK_AGAIN,
    AIAdvice,
    AIContribution,
    DecisionTimes,
    HoldKind,
    Intervention,
    InterventionDecision,
    Option,
    decide_intervention,
    undecidable,
)
from app.domain.recovery.models import RecoveryGuardrail
from app.domain.recovery.outage_holds import (
    HoldClass,
    SecondAnswer,
    rule_that_held,
    without_outage,
)
from app.services.ai_contribution import (
    AIReading,
    InvestigatorWork,
    ReadClaim,
    describe_contribution,
)
from app.services.blind_messages import cases_with_blind_messages
from app.services.contact_permission_service import (
    MAY_BE_A_STOP,
    PERMISSION_WAIT,
    belongs_to_payment_lab,
    known_people,
    written_by_one_of,
)
from app.services.payment_check_service import check_purchase_payments_now
from app.services.purchase_evidence import (
    PurchaseTooLargeError,
    load_ai_statements,
    load_purchase_state,
    policy_answers,
)
from app.services.purchase_service import TERMINAL_CASE_STATUS_VALUES
from app.services.recovery_approval_service import (
    DEFAULT_APPROVAL_THRESHOLD_MINOR,
    unclear_failure_without_a_yes,
)
from app.services.shadow_parts import note_decision

LOGGER = logging.getLogger(__name__)
SessionFactory = async_sessionmaker[AsyncSession]

# Older cases were closed before decisions were stored. They are not explained afterwards.
LOOK_BACK: Final = timedelta(days=7)
LISTED: Final = 50
# A notice may have been written before this and become visible only after the decision.
NOTICE_ON_ITS_WAY: Final = timedelta(seconds=5)
NO_MODEL: Final = "deterministic_fallback"
# What a decision about a paid purchase can be.
SETTLED: Final = (
    Intervention.SUPPRESS_PAID.value,
    Intervention.HUMAN_INVESTIGATION.value,
    Intervention.CLOSE_CASE.value,
)


class DecisionCaseNotFoundError(LookupError):
    pass


@dataclass(frozen=True, slots=True)
class MessagePause:
    """Messages that wait for a person, and what an AI reading in shadow mode said about them."""

    waiting: int = 0
    language_only: bool = False
    shadow_answers: tuple[str, ...] = ()
    # The rules alone would hold the purchase, too. False: only the care a model asked for does.
    rules_hold: bool = False
    # A model did ask for care. Not so while it still reads, or if it never answered.
    model_holds: bool = False


@dataclass(frozen=True)
class DraftDecision:
    decision: InterventionDecision
    facts: PurchaseFacts | None = None
    advice: AIAdvice | None = None
    messages: MessagePause = field(default_factory=MessagePause)
    # Found by rules in the records.
    connections: tuple[EvidenceConnection, ...] = ()
    # What would follow if a model read the messages correctly. Never used to decide.
    suggested: tuple[EvidenceConnection, ...] = ()
    readings: tuple[AIReading, ...] = ()
    investigator: InvestigatorWork | None = None


async def _who_holds(
    session: AsyncSession, purchase_id: UUID, orders: Select[tuple[UUID]]
) -> tuple[bool, bool]:
    """A message holds this purchase for a reason that the rules saw, and that a model saw.

    Its own messages do, and those of the same person elsewhere if they may be a stop (see
    ``recovery_limits``).
    """
    own = CustomerMessage.purchase_id.in_(orders)
    theirs = written_by_one_of(
        account_id=await session.scalar(
            select(
                func.coalesce(
                    Purchase.account_id,
                    # Sometimes only the payment knows its shop.
                    select(func.max(PaymentAttempt.account_id))
                    .where(PaymentAttempt.purchase_id == purchase_id)
                    .scalar_subquery(),
                )
            ).where(Purchase.id == purchase_id)
        ),
        people=await known_people(session, purchase_id),
    )
    rows = await session.execute(
        select(CustomerMessage.review_reasons, CustomerMessage.ai_review_reasons, own).where(
            own if theirs is None else or_(own, theirs),
            func.cardinality(CustomerMessage.review_reasons) > 0,
            CustomerMessage.resolved_at.is_(None),
        )
    )
    found = rows.tuples().all()

    def holds(reasons: set[str], is_own: bool) -> bool:
        return bool(reasons) and (is_own or bool(reasons & set(MAY_BE_A_STOP)))

    return (
        any(holds(set(reasons) - set(by_model), is_own) for reasons, by_model, is_own in found),
        any(
            holds(set(by_model) - {ReviewReason.MODEL_GAVE_NO_ANSWER}, is_own)
            for _, by_model, is_own in found
        ),
    )


async def _messages(session: AsyncSession, purchase_id: str | None) -> MessagePause:
    if purchase_id is None:
        return MessagePause()
    orders = select(Purchase.id).where(
        or_(Purchase.id == UUID(purchase_id), Purchase.joined_into_id == UUID(purchase_id)),
    )
    rows = (
        await session.execute(
            select(CustomerMessage, CustomerMessageAIJob.receipt)
            .outerjoin(CustomerMessageAIJob, CustomerMessageAIJob.message_id == CustomerMessage.id)
            .where(
                CustomerMessage.purchase_id.in_(orders),
                func.cardinality(CustomerMessage.review_reasons) > 0,
                CustomerMessage.resolved_at.is_(None),
            )
            .order_by(CustomerMessage.received_at, CustomerMessage.id),
        )
    ).tuples()
    kinds, answers = [], []
    for message, receipt in rows:
        kinds.append(
            pause_kind(
                contact_stopped=message.contact_stopped,
                review=[ReviewReason(item) for item in message.review_reasons],
            )
        )
        answers.append(str((receipt or {}).get("shadow_answer") or "no_reading"))
    rules_hold, model_holds = await _who_holds(session, UUID(purchase_id), orders)
    return MessagePause(
        rules_hold=rules_hold,
        model_holds=model_holds,
        waiting=len(kinds),
        language_only=bool(kinds) and all(kind is PauseKind.LANGUAGE_ONLY for kind in kinds),
        shadow_answers=tuple(answers),
    )


async def _readings(session: AsyncSession, purchase_id: str | None) -> tuple[AIReading, ...]:
    """Every message of the purchase that a model read in shadow mode, with the code's verdicts."""
    if purchase_id is None:
        return ()
    orders = select(Purchase.id).where(
        or_(Purchase.id == UUID(purchase_id), Purchase.joined_into_id == UUID(purchase_id)),
    )
    rows = await session.execute(
        select(CustomerMessageAIJob.message_id, CustomerMessageAIJob.receipt)
        .join(CustomerMessage, CustomerMessage.id == CustomerMessageAIJob.message_id)
        .where(
            CustomerMessage.purchase_id.in_(orders),
            CustomerMessageAIJob.receipt.is_not(None),
        )
        .order_by(CustomerMessage.received_at.desc(), CustomerMessage.id)
        .limit(LISTED),
    )
    return tuple(
        AIReading.from_receipt(str(message_id), receipt)
        for message_id, receipt in rows.tuples()
        if receipt is not None
    )


async def _investigator_work(
    session: AsyncSession, record: RecoveryInvestigationSession, *, accepted: bool
) -> InvestigatorWork:
    findings = await session.scalars(
        select(RecoveryInvestigationFinding)
        .where(RecoveryInvestigationFinding.session_id == record.id)
        .order_by(RecoveryInvestigationFinding.position)
    )
    steps = await session.scalars(
        select(RecoveryInvestigationAdvice)
        .where(
            RecoveryInvestigationAdvice.session_id == record.id,
            RecoveryInvestigationAdvice.source == "model",
        )
        .order_by(RecoveryInvestigationAdvice.position)
    )
    return InvestigatorWork(
        accepted=accepted,
        findings=tuple(
            ReadClaim(f"{item.kind}={item.says}", item.accepted, tuple(item.refusals))
            for item in findings
        ),
        steps=tuple(ReadClaim(item.step, item.accepted, tuple(item.reasons)) for item in steps),
    )


async def _latest_advice(
    session: AsyncSession, recovery_case_id: UUID
) -> tuple[AIAdvice | None, InvestigatorWork | None]:
    """The newest investigation in which a model took part."""
    record = await session.scalar(
        select(RecoveryInvestigationSession)
        .where(
            RecoveryInvestigationSession.recovery_case_id == recovery_case_id,
            # Planning stores the rules' own view under this name. No model saw it.
            RecoveryInvestigationSession.provider != NO_MODEL,
        )
        .order_by(
            RecoveryInvestigationSession.started_at.desc(), RecoveryInvestigationSession.id.desc()
        )
        .limit(1),
    )
    if record is None:
        return None, None
    verdicts = Counter(
        await session.scalars(
            select(RecoveryInvestigationFinding.accepted).where(
                RecoveryInvestigationFinding.session_id == record.id
            )
        )
    )
    steps = await session.scalars(
        select(RecoveryInvestigationAdvice.step)
        .where(
            RecoveryInvestigationAdvice.session_id == record.id,
            RecoveryInvestigationAdvice.source == "model",
            RecoveryInvestigationAdvice.accepted.is_(True),
        )
        .order_by(RecoveryInvestigationAdvice.position)
    )
    accepted = record.status == InvestigationStatus.COMPLETED.value
    advice = AIAdvice(
        investigation_id=str(record.id),
        model=f"{record.provider}/{record.model_name}",
        evidence_version=record.evidence_version,
        answered=accepted or bool(verdicts) or bool(record.answer_problems),
        accepted=accepted,
        accepted_findings=verdicts[True],
        refused_findings=verdicts[False],
        steps=tuple(NextStep(step) for step in steps),
    )
    return advice, await _investigator_work(session, record, accepted=accepted)


def _times(
    snapshot: RecoveryCaseSnapshot,
    recovery_case: RecoveryCase,
    *,
    now: datetime,
    contact_hours: ContactHours | None,
) -> DecisionTimes:
    hold, contact = snapshot.uncertain_failure_until, snapshot.last_customer_contact_at
    return DecisionTimes(
        uncertain_until=hold,
        new_order_until=snapshot.new_order_until,
        outage_resume_at=snapshot.outage_resume_at,
        quiet_until=(
            contact + DEFAULT_RECOVERY_POLICY.customer_quiet_period if contact is not None else None
        ),
        next_payment_check=(
            snapshot.failure_policy.next_check(hold, now=now)
            if hold is not None and now < hold
            else None
        ),
        permission_wait_ends=recovery_case.opened_at + PERMISSION_WAIT,
        reminder_due_at=recovery_case.reminder_due_at,
        contact_hours=contact_hours,
    )


async def make_decision(
    session: AsyncSession,
    *,
    recovery_case_id: UUID,
    as_of: datetime,
    approval_threshold_minor: int = DEFAULT_APPROVAL_THRESHOLD_MINOR,
    contact_hours: ContactHoursPolicy | None = None,
    look_again: timedelta = LOOK_AGAIN,
    no_outage: bool = False,
) -> DraftDecision:
    """Decide from what is stored now. Nothing is written and no provider is asked.

    ``no_outage``: as if none was known. Only a count uses it (``outage_holds.py``), never a step.
    """
    try:
        facts, snapshot = await load_purchase_state(
            session, recovery_case_id=recovery_case_id, as_of=as_of
        )
    except (ForeignEvidenceError, PurchaseTooLargeError) as error:
        reason = (
            "records_of_another_shop_are_attached"
            if isinstance(error, ForeignEvidenceError)
            else "more_payments_than_can_be_judged"
        )
        return DraftDecision(undecidable(reason, evidence_id=f"case:{recovery_case_id}"))
    if no_outage:
        snapshot = without_outage(snapshot)
        facts = replace(facts, incidents=(), policy=policy_answers(snapshot, as_of=as_of))
    recovery_case = await session.get_one(RecoveryCase, recovery_case_id)
    messages = await _messages(session, facts.purchase_id)
    advice, investigator = await _latest_advice(session, recovery_case_id)
    # The Payment Lab shows its link to the person who runs it. Nobody is contacted there.
    payment_lab = await belongs_to_payment_lab(
        session, attempt := await session.get_one(PaymentAttempt, recovery_case.payment_attempt_id)
    )
    decision = decide_intervention(
        facts,
        find_gaps(facts),
        _times(
            snapshot,
            recovery_case,
            now=as_of,
            contact_hours=(
                contact_hours.of(attempt.account_id) if contact_hours is not None else None
            ),
        ),
        approval_threshold_minor=approval_threshold_minor,
        language_only_message=messages.language_only,
        permission_needed=not payment_lab,
        advice=advice,
        message_needs_a_yes=(
            snapshot.uncertain_failure_until is not None
            and recovery_case.active_payment_link_id is not None
            and recovery_case.purchase_id is not None
            and await unclear_failure_without_a_yes(
                session,
                recovery_case_id=recovery_case.id,
                purchase_id=recovery_case.purchase_id,
                at=as_of,
            )
        ),
        look_again=look_again,
    )
    readings = await _readings(session, facts.purchase_id)
    suggested: tuple[EvidenceConnection, ...] = ()
    if readings and facts.purchase_id is not None:
        purchase = await session.get_one(Purchase, UUID(facts.purchase_id))
        read_by_ai = await load_ai_statements(
            session,
            purchase_id=purchase.id,
            account_id=purchase.account_id or attempt.account_id,
            as_of=as_of,
        )
        suggested = suggested_connections(facts, read_by_ai)
    # After the decision, from the same facts. They explain it and are no part of it.
    return DraftDecision(
        decision,
        facts,
        advice,
        messages,
        connections=find_connections(facts),
        suggested=suggested,
        readings=readings,
        investigator=investigator,
    )


async def decide_without_outage(
    session: AsyncSession,
    *,
    recovery_case_id: UUID,
    as_of: datetime,
    approval_threshold_minor: int,
    contact_hours: ContactHoursPolicy | None = None,
) -> SecondAnswer | None:
    """What the product would do without the outage. None: no outage holds this case back now."""
    try:
        facts, _ = await load_purchase_state(
            session, recovery_case_id=recovery_case_id, as_of=as_of
        )
    except (ForeignEvidenceError, PurchaseTooLargeError):
        return None
    rule = rule_that_held(
        [item for answer in (facts.policy or {}).values() for item in answer.guardrails]
    )
    if rule is None or facts.money_kept:
        return None
    draft = await make_decision(
        session,
        recovery_case_id=recovery_case_id,
        as_of=as_of,
        approval_threshold_minor=approval_threshold_minor,
        contact_hours=contact_hours,
        no_outage=True,
    )
    chosen = draft.decision.selected
    if chosen.intervention in {Intervention.SUGGEST_LINK, Intervention.SUGGEST_MESSAGE}:
        if chosen.intervention is Intervention.SUGGEST_MESSAGE and contact_hours is not None:
            # The decision only puts its next look off, and the message waits for the morning.
            account_id = await session.scalar(
                select(PaymentAttempt.account_id)
                .join(RecoveryCase, RecoveryCase.payment_attempt_id == PaymentAttempt.id)
                .where(RecoveryCase.id == recovery_case_id)
            )
            if not contact_hours.of(account_id).is_open(as_of):
                return SecondAnswer(rule, HoldClass.OTHER_REASON, ("outside_contact_hours",))
        needed = draft.decision.required_approval
        return SecondAnswer(
            rule, HoldClass.AND_PERSON if needed else HoldClass.ONLY_OUTAGE, tuple(needed)
        )
    only_a_person = set(chosen.reasons) == {RecoveryGuardrail.AUTOMATIC_AMOUNT_LIMIT.value}
    return SecondAnswer(
        rule,
        HoldClass.AND_PERSON if only_a_person else HoldClass.OTHER_REASON,
        tuple(chosen.reasons),
    )


def _iso(moment: datetime | None) -> str | None:
    return moment.isoformat() if moment is not None else None


def _outage_label(source: str | None) -> str:
    if source in set(NoticeOrigin):
        return NOTICE_LABELS[NoticeOrigin(source)]
    return EVIDENCE_LABELS[EvidenceKind(source or EvidenceKind.UNVERIFIED)]


def _verified_facts(facts: PurchaseFacts | None) -> dict[str, object]:
    if facts is None:
        return {}
    return {
        "order_visibility": ORDER_VISIBILITY,
        "purchase_marked_paid": facts.marked_paid,
        "possible_double_payment": facts.double_payment_open,
        "amount_minor": facts.amount_minor,
        "currency": facts.currency,
        "payment_count": len(facts.payments),
        "payments": [
            {
                "payment_id": item.payment_id,
                "order_id": item.order_id,
                "status": item.status.value,
                "failure": item.failure.value if item.failure is not None else None,
                "amount_minor": item.amount_minor,
                "currency": item.currency,
                "last_verified_at": _iso(item.last_verified_at),
                "evidence_id": item.evidence_id,
            }
            for item in facts.payments[:LISTED]
        ],
        "orders": [
            {
                "order_id": item.order_id,
                "registration": item.registration,
                "open": item.open,
                "evidence_id": item.evidence_id,
            }
            for item in facts.orders[:LISTED]
        ],
        "outages": [
            {
                "incident_id": item.incident_id,
                "scope": item.scope,
                "affects": item.affects,
                "severity": item.severity,
                "source": item.source,
                "label": _outage_label(item.source),
                "last_seen_at": _iso(item.last_seen_at),
                "evidence_id": item.evidence_id,
            }
            for item in facts.active_incidents
        ],
    }


def _claims(facts: PurchaseFacts | None) -> list[dict[str, object]]:
    return [
        {
            "claim": item.kind.value,
            "certainty": item.certainty,
            "backed_by_payment_evidence": facts.supports(item),
            "evidence_id": item.evidence_id,
        }
        for item in (facts.statements[:LISTED] if facts is not None else ())
        if facts is not None
    ]


def _ai(draft: DraftDecision, planner: Mapping[str, object] | None) -> dict[str, object]:
    advice, messages = draft.advice, draft.messages
    return {
        "contribution": draft.decision.ai.value,
        "useful": draft.decision.ai_useful,
        # The rules decide. A model can only have asked for the care that holds the purchase
        # ("assist"). This is stored so that nobody has to guess.
        "changed_the_decision": "customer_message_open" in draft.decision.selected.reasons
        and messages.model_holds
        and not messages.rules_hold,
        # What came from a model, what code confirmed, and what that added to the rules.
        "record": describe_contribution(
            draft.readings,
            draft.suggested,
            draft.investigator,
            outdated=draft.decision.ai is AIContribution.OUTDATED,
        ),
        "investigation": {
            "id": advice.investigation_id,
            "model": advice.model,
            "accepted_findings": advice.accepted_findings,
            "refused_findings": advice.refused_findings,
            "next_steps": [step.value for step in advice.steps],
        }
        if advice is not None
        else None,
        "planner": dict(planner) if planner is not None else None,
        # A measurement. No answer here ends a pause.
        "message_shadow": {
            "waiting_messages": messages.waiting,
            "language_only": messages.language_only,
            "answers": list(messages.shadow_answers),
        }
        if messages.waiting
        else None,
    }


def _option(option: Option) -> dict[str, object]:
    return {"intervention": option.intervention.value, "reasons": list(option.reasons)}


async def record_decision(
    session: AsyncSession,
    recovery_case: RecoveryCase,
    draft: DraftDecision,
    *,
    decided_at: datetime,
    noticed_by: str,
    agent_run_id: UUID | None = None,
    planner: Mapping[str, object] | None = None,
) -> RecoveryDecisionRecord:
    """Store a new decision, or confirm the current one. The caller holds the case lock."""
    current = await current_decision(session, recovery_case.id)
    decision = draft.decision
    if current is not None and current.basis_sha256 == decision.basis:
        current.last_confirmed_at = max(current.last_confirmed_at, decided_at)
        current.confirmed_count += 1
        current.case_version = recovery_case.version
        current.reconsider_at = decision.reconsider_at
        current.reconsider_when = list(decision.reconsider_when)
        current.agent_run_id = agent_run_id or current.agent_run_id
        current.ai_advice = _ai(draft, planner or _planner_of(current))
        await session.flush()
        return current
    number = 1
    if current is not None:
        number = current.sequence_number + 1
        decided_at = max(decided_at, current.decided_at)
        current.ended_at = decided_at
        await session.flush()
    selected = decision.selected
    record = RecoveryDecisionRecord(
        recovery_case_id=recovery_case.id,
        purchase_id=recovery_case.purchase_id,
        agent_run_id=agent_run_id,
        sequence_number=number,
        noticed_by=noticed_by,
        intervention=selected.intervention.value,
        reasons=list(selected.reasons),
        evidence_ids=list(selected.evidence_ids),
        hold=decision.hold.value if decision.hold is not None else None,
        holds=[item.value for item in selected.holds],
        alternatives=[_option(item) for item in decision.alternatives],
        uncertainty=list(decision.uncertainty),
        required_approval=list(decision.required_approval),
        recovery_action=decision.recovery_action,
        reconsider_at=decision.reconsider_at,
        reconsider_when=list(decision.reconsider_when),
        verified_facts=_verified_facts(draft.facts),
        evidence_connections=[item.as_dict() for item in draft.connections[:LISTED]],
        customer_claims=_claims(draft.facts),
        ai_advice=_ai(draft, planner),
        policy_answers={
            action: {"outcome": answer.outcome, "guardrails": list(answer.guardrails)}
            for action, answer in decision.policy.items()
        },
        evidence_version=decision.evidence_version,
        basis_sha256=decision.basis,
        rules_version=DECISION_VERSION,
        case_version=recovery_case.version,
        decided_at=decided_at,
        last_confirmed_at=decided_at,
        confirmed_count=1,
        plans_avoided=0,
    )
    session.add(record)
    await session.flush()
    await note_decision(session, record.id, at=decided_at)
    return record


def _planner_of(record: RecoveryDecisionRecord) -> Mapping[str, object] | None:
    planner = record.ai_advice.get("planner")
    return planner if isinstance(planner, dict) else None


async def current_decision(
    session: AsyncSession, recovery_case_id: UUID
) -> RecoveryDecisionRecord | None:
    current: RecoveryDecisionRecord | None = await session.scalar(
        select(RecoveryDecisionRecord).where(
            RecoveryDecisionRecord.recovery_case_id == recovery_case_id,
            RecoveryDecisionRecord.ended_at.is_(None),
        ),
    )
    return current


async def keep_unchanged_hold(
    session: AsyncSession,
    recovery_case: RecoveryCase,
    *,
    now: datetime,
    approval_threshold_minor: int = DEFAULT_APPROVAL_THRESHOLD_MINOR,
    contact_hours: ContactHoursPolicy | None = None,
    recheck_delay: timedelta = LOOK_AGAIN,
) -> bool:
    """Look again at a waiting case. True when it still waits for the same reasons.

    Then nothing is planned, no model is asked and no action is written again. Razorpay is still
    asked about the payments, as at every look before. The caller holds the case lock.

    A setting shorter than 15 minutes brings the next look forward. A longer one is not used here,
    so that no hold lasts longer. More looks do not bring more questions about a payment.
    """
    look_again = min(LOOK_AGAIN, recheck_delay)
    current = await current_decision(session, recovery_case.id)
    if current is None or current.agent_run_id is None:
        return False
    draft = await make_decision(
        session,
        recovery_case_id=recovery_case.id,
        as_of=now,
        approval_threshold_minor=approval_threshold_minor,
        contact_hours=contact_hours,
        look_again=look_again,
    )
    decision = draft.decision
    again = decision.reconsider_at
    if decision.active or decision.basis != current.basis_sha256 or again is None or again <= now:
        return False
    if recovery_case.purchase_id is not None:
        brought_forward = look_again < LOOK_AGAIN and again == now + look_again
        await check_purchase_payments_now(
            session,
            purchase_id=recovery_case.purchase_id,
            now=now,
            at_most_every=LOOK_AGAIN if brought_forward else None,
        )
    wait = await session.scalar(
        select(RecoveryAction)
        .where(
            RecoveryAction.recovery_case_id == recovery_case.id,
            RecoveryAction.action_type == RecoveryActionType.WAIT.value,
            RecoveryAction.status == RecoveryActionStatus.SCHEDULED.value,
        )
        .order_by(RecoveryAction.execute_after.desc(), RecoveryAction.id.desc())
        .limit(1)
        .with_for_update(),
    )
    if wait is not None:
        wait.execute_after = again
    recovery_case.next_action_at = again
    recovery_case.updated_at = now
    recovery_case.version += 1
    record = await record_decision(
        session, recovery_case, draft, decided_at=now, noticed_by="recheck"
    )
    record.plans_avoided += 1
    return True


async def record_changed_cases(
    session_factory: SessionFactory,
    *,
    reference_time: datetime,
    batch_size: int = 25,
    approval_threshold_minor: int = DEFAULT_APPROVAL_THRESHOLD_MINOR,
    contact_hours: ContactHoursPolicy | None = None,
) -> int:
    """Explain what other parts of the product did: a payment, a stop, an approval, an end.

    Reads and explains only. It changes no case, so it cannot start or stop anything.
    """
    record = RecoveryDecisionRecord
    told_since = (
        # Razorpay said something new about this way to pay since the decision (AR-09).
        [
            RecoveryCase.status.not_in(TERMINAL_CASE_STATUS_VALUES)
            & exists().where(
                PaymentAttempt.id == RecoveryCase.payment_attempt_id,
                ProviderDowntimeRecord.account_id
                == func.coalesce(Purchase.account_id, PaymentAttempt.account_id),
                ProviderDowntimeRecord.method == PaymentAttempt.method,
                ProviderDowntimeRecord.changed_at > record.last_confirmed_at - NOTICE_ON_ITS_WAY,
            )
        ]
        if get_settings().provider_outage_pause_enabled
        else []
    )
    async with session_factory() as session:
        due = tuple(
            await session.scalars(
                select(RecoveryCase.id)
                .outerjoin(
                    record, (record.recovery_case_id == RecoveryCase.id) & record.ended_at.is_(None)
                )
                .outerjoin(Purchase, Purchase.id == RecoveryCase.purchase_id)
                .where(
                    or_(
                        # A payment changes the purchase, not the case.
                        (Purchase.status == PurchaseStatus.PAID.value)
                        & record.intervention.not_in(SETTLED),
                        Purchase.possible_double_payment_at > record.last_confirmed_at,
                        record.id.is_(None)
                        & (RecoveryCase.updated_at >= reference_time - LOOK_BACK),
                        record.case_version != RecoveryCase.version,
                        record.reconsider_at <= reference_time,
                        *told_since,
                    ),
                )
                .order_by(func.coalesce(record.last_confirmed_at, RecoveryCase.updated_at))
                .limit(batch_size),
            )
        )
    recorded = 0
    for recovery_case_id in due:
        try:
            async with session_factory.begin() as session:
                recovery_case = await session.scalar(
                    select(RecoveryCase)
                    .where(RecoveryCase.id == recovery_case_id)
                    .with_for_update(skip_locked=True),
                )
                if recovery_case is None:
                    continue
                current = await current_decision(session, recovery_case_id)
                if current is not None and current.last_confirmed_at > reference_time:
                    # Judged with newer facts since this round began. The next round looks again.
                    continue
                draft = await make_decision(
                    session,
                    recovery_case_id=recovery_case_id,
                    as_of=reference_time,
                    approval_threshold_minor=approval_threshold_minor,
                    contact_hours=contact_hours,
                )
                await record_decision(
                    session,
                    recovery_case,
                    draft,
                    decided_at=reference_time,
                    noticed_by="case_changed",
                )
                recorded += 1
        except Exception:
            LOGGER.exception("Could not record the decision of recovery case %s", recovery_case_id)
    return recorded


@dataclass(frozen=True, slots=True)
class DecisionHistory:
    decisions: tuple[RecoveryDecisionRecord, ...]
    # The same rules on the evidence of this moment. False: something changed since.
    still_holds: bool | None


async def load_decisions(
    session: AsyncSession,
    *,
    recovery_case_id: UUID,
    viewed_at: datetime,
    contact_hours: ContactHoursPolicy | None = None,
) -> DecisionHistory:
    """Every decision of one case, the newest first."""
    if await session.get(RecoveryCase, recovery_case_id) is None:
        raise DecisionCaseNotFoundError(str(recovery_case_id))
    decisions = tuple(
        await session.scalars(
            select(RecoveryDecisionRecord)
            .where(RecoveryDecisionRecord.recovery_case_id == recovery_case_id)
            .order_by(RecoveryDecisionRecord.sequence_number.desc())
            .limit(LISTED),
        )
    )
    if not decisions:
        return DecisionHistory((), None)
    now = await make_decision(
        session, recovery_case_id=recovery_case_id, as_of=viewed_at, contact_hours=contact_hours
    )
    return DecisionHistory(decisions, now.decision.basis == decisions[0].basis_sha256)


@dataclass(slots=True)
class HoldTotals:
    cases: int = 0
    hours: float = 0
    # The case ended without money. The hold need not be the cause.
    ended_unpaid_cases: int = 0
    ended_unpaid_minor: int = 0


@dataclass(slots=True)
class DecisionReport:
    """What holds cost and why people are asked. Counts from stored decisions, not income."""

    since: datetime
    until: datetime
    currency: str
    cases: int = 0
    decisions: int = 0
    truncated: bool = False
    interventions: dict[str, int] = field(default_factory=dict)
    holds: dict[str, HoldTotals] = field(default_factory=dict)
    person_reasons: dict[str, int] = field(default_factory=dict)
    approval_reasons: dict[str, int] = field(default_factory=dict)
    approvals_expired: int = 0
    # Pauses that only language caused, and what an AI would have said. Nothing was released.
    language_only_cases: int = 0
    language_only_shadow: dict[str, int] = field(default_factory=dict)
    ai_contribution: dict[str, int] = field(default_factory=dict)
    repeated_plans_avoided: int = 0
    # Cases one person can look at together, because one outage holds them.
    outages: dict[str, list[UUID]] = field(default_factory=dict)


MOST_DECISIONS: Final = 5_000


async def load_decision_report(
    session: AsyncSession, *, since: datetime, until: datetime, currency: str
) -> DecisionReport:
    if since >= until:
        raise ValueError("The report must cover a positive time")
    record = RecoveryDecisionRecord
    rows = (
        await session.execute(
            select(record, RecoveryCase)
            .join(RecoveryCase, RecoveryCase.id == record.recovery_case_id)
            .where(
                record.decided_at < until,
                or_(record.ended_at.is_(None), record.ended_at > since),
                RecoveryCase.currency == currency,
            )
            .order_by(record.decided_at.desc(), record.id)
            .limit(MOST_DECISIONS + 1),
        )
    ).tuples()
    listed = list(rows)
    report = DecisionReport(since, until, currency, truncated=len(listed) > MOST_DECISIONS)
    listed = listed[:MOST_DECISIONS]
    report.decisions = len(listed)
    cases = {case.id: case for _, case in listed}
    report.cases = len(cases)
    waiting = await cases_with_blind_messages(session, cases)
    seen: dict[str, dict[str, set[UUID]]] = defaultdict(lambda: defaultdict(set))
    hours: dict[str, float] = defaultdict(float)
    shadow: dict[UUID, str] = {}
    for item, case in listed:
        seen["intervention"][item.intervention].add(case.id)
        # A decision without an end is known to hold until it was last confirmed, not longer.
        end = min(item.ended_at or item.last_confirmed_at, until)
        span = max((end - max(item.decided_at, since)).total_seconds() / 3600, 0)
        if item.hold is not None:
            seen["hold"][item.hold].add(case.id)
            hours[item.hold] += span
        if item.intervention in {
            Intervention.HUMAN_INVESTIGATION.value,
            Intervention.ESCALATE_CASE.value,
        }:
            for reason in item.reasons:
                seen["person"][reason].add(case.id)
        for reason in item.required_approval:
            seen["approval"][reason].add(case.id)
        seen["ai"][str(item.ai_advice.get("contribution", "none"))].add(case.id)
        report.repeated_plans_avoided += item.plans_avoided
        if item.hold == HoldKind.LANGUAGE_ONLY.value:
            told = item.ai_advice.get("message_shadow")
            answers = told.get("answers") if isinstance(told, dict) else None
            answer = _weakest(answers if isinstance(answers, list) else ())
            shadow.setdefault(case.id, "after_a_person_decides" if case.id in waiting else answer)
        if item.hold == HoldKind.OUTAGE.value and item.ended_at is None:
            outages = item.verified_facts.get("outages")
            for outage in outages if isinstance(outages, list) else ():
                report.outages.setdefault(str(outage["incident_id"]), []).append(case.id)
    unpaid = {
        case.id
        for case in cases.values()
        if case.status in {RecoveryCaseStatus.EXHAUSTED.value, RecoveryCaseStatus.CANCELLED.value}
        and not await _was_paid(session, case)
    }
    report.interventions = {name: len(ids) for name, ids in sorted(seen["intervention"].items())}
    report.person_reasons = {name: len(ids) for name, ids in sorted(seen["person"].items())}
    report.approval_reasons = {name: len(ids) for name, ids in sorted(seen["approval"].items())}
    report.ai_contribution = {name: len(ids) for name, ids in sorted(seen["ai"].items())}
    for name, ids in sorted(seen["hold"].items()):
        lost = ids & unpaid
        report.holds[name] = HoldTotals(
            cases=len(ids),
            hours=round(hours[name], 2),
            ended_unpaid_cases=len(lost),
            ended_unpaid_minor=sum(cases[item].amount_minor for item in lost),
        )
    report.approvals_expired = sum(
        case.close_reason == "approval_expired_without_execution" for case in cases.values()
    )
    report.language_only_cases = len(shadow)
    report.language_only_shadow = dict(Counter(shadow.values()))
    return report


async def _was_paid(session: AsyncSession, case: RecoveryCase) -> bool:
    if case.purchase_id is None:
        return False
    return (
        await session.scalar(select(Purchase.status).where(Purchase.id == case.purchase_id))
    ) == PurchaseStatus.PAID.value


def _weakest(answers: Iterable[object]) -> str:
    """Several messages can wait. The case could be settled only if every one of them could."""
    told = [str(answer) for answer in answers] or ["no_reading"]
    return next((item for item in told if item != "could_settle"), "could_settle")


__all__ = [
    "DecisionCaseNotFoundError",
    "DecisionReport",
    "DraftDecision",
    "current_decision",
    "keep_unchanged_hold",
    "load_decision_report",
    "load_decisions",
    "make_decision",
    "record_changed_cases",
    "record_decision",
]
