"""Looks at every waiting step that asks for money and says in the shadow who needs a person.

Read only. No lock is taken, nothing is planned, approved, rejected or executed, and no answer of
this file reaches the rule that decides (`build_recovery_approval_requirement`). The answers go to
a store: `StoredShadowAnswers` in the product, one in memory in fast tests.
"""

from collections.abc import Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from typing import Final, Protocol
from uuid import UUID

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.customer_message import CustomerMessage
from app.db.models.payment import PaymentAttempt
from app.db.models.payment_truth import PaymentTruthSnapshotRecord
from app.db.models.purchase import Purchase, PurchaseStatus
from app.db.models.recovery import (
    RecoveryAction,
    RecoveryActionStatus,
    RecoveryApproval,
    RecoveryApprovalStatus,
    RecoveryCase,
)
from app.domain.exceptions.rules import (
    ShadowAnswer,
    ShadowCounts,
    StepFacts,
    count,
    exception_reasons,
    in_order,
)
from app.domain.recovery import MONEY_REQUEST_ACTIONS, RecoveryActionType
from app.services.order_registration_facts import load_registered_orders
from app.services.payment_truth_reconciliation import UNDECIDED_TRUTH
from app.services.payment_truth_service import canonical_sha256
from app.services.recovery_approval_service import (
    DEFAULT_APPROVAL_THRESHOLD_MINOR,
    load_approval_facts,
)
from app.services.recovery_incident_context import load_active_recovery_incident_context
from app.services.recovery_limits import (
    build_recovery_case_snapshot,
    load_purchase_recovery_limits,
)

# Steps that have not asked anybody for money yet.
WAITING: Final = frozenset(
    {
        RecoveryActionStatus.ALLOWED.value,
        RecoveryActionStatus.APPROVAL_REQUIRED.value,
        RecoveryActionStatus.SCHEDULED.value,
    }
)


class ShadowAnswerStore(Protocol):
    async def save(self, answer: ShadowAnswer) -> bool:
        """Keep it once per ``answer.key``. True: it was new.

        The same answer again only moves ``looked_at`` forward. So the newest answer of a step is
        also right when the facts went away and came back.
        """
        ...

    async def between(self, start: datetime, end: datetime) -> Sequence[ShadowAnswer]:
        """Answers that held at some moment from ``start`` until before ``end``."""
        ...


@dataclass
class ShadowAnswersInMemory:
    answers: dict[tuple[UUID, str, int, str], ShadowAnswer] = field(default_factory=dict)

    async def save(self, answer: ShadowAnswer) -> bool:
        known = self.answers.get(answer.key)
        if known is None:
            self.answers[answer.key] = replace(answer, first_looked_at=answer.looked_at)
        elif answer.looked_at > known.looked_at:
            self.answers[answer.key] = replace(known, looked_at=answer.looked_at)
        return known is None

    async def between(self, start: datetime, end: datetime) -> Sequence[ShadowAnswer]:
        return [
            item
            for item in self.answers.values()
            if start <= item.looked_at and (item.first_looked_at or item.looked_at) < end
        ]


@dataclass(frozen=True, slots=True)
class CurrentStep:
    """One step with everything a person or a rule may know about it now."""

    action_id: UUID
    approval: RecoveryApproval | None
    facts: StepFacts
    # The step waits for a person, also if the approval itself is missing.
    person_decides: bool
    # The hash of exactly the facts an approval is bound to. None: they cannot be read.
    facts_sha256: str | None
    # The same and what the approval does not hold: a dispute or an open message, for example.
    evidence_sha256: str


async def load_current_step(
    session: AsyncSession, *, action_id: UUID, as_of: datetime
) -> CurrentStep | None:
    """None: no such step, or nobody has to decide about its kind.

    A message counts only when a person is asked about it: most messages follow a link that was
    decided about already.
    """
    action = await session.get(RecoveryAction, action_id)
    if action is None:
        return None
    recovery_case = await session.get_one(RecoveryCase, action.recovery_case_id)
    attempt = await session.get_one(PaymentAttempt, recovery_case.payment_attempt_id)
    approval: RecoveryApproval | None = await session.scalar(
        select(RecoveryApproval).where(RecoveryApproval.recovery_action_id == action.id)
    )
    amount_minor, currency = action.amount_minor, action.currency or recovery_case.currency
    if action.action_type == RecoveryActionType.SEND_RECOVERY_MESSAGE and (
        approval is not None or action.status == RecoveryActionStatus.APPROVAL_REQUIRED.value
    ):
        # It names no amount. It asks for the money of its link, which is that of the case.
        amount_minor = recovery_case.amount_minor
    elif action.action_type not in MONEY_REQUEST_ACTIONS:
        return None
    if amount_minor is None:
        return None
    purchase = (
        await session.get(Purchase, recovery_case.purchase_id)
        if recovery_case.purchase_id is not None
        else None
    )
    if purchase is None:
        unknown = StepFacts(amount_minor, currency, None, None, None, None, None)
        return _step(action, approval, unknown, None, None)

    limits = await load_purchase_recovery_limits(
        session, purchase_id=purchase.id, account_id=attempt.account_id
    )
    incident = await load_active_recovery_incident_context(
        session,
        source_incident_id=recovery_case.source_incident_id,
        currency=recovery_case.currency,
        payment_method=recovery_case.payment_method,
        payment_attempt_id=recovery_case.payment_attempt_id,
        as_of=as_of,
    )
    snapshot = build_recovery_case_snapshot(
        recovery_case,
        attempt,
        incident_severity=incident.severity if incident is not None else None,
        purchase_paid=purchase.status == PurchaseStatus.PAID.value,
        limits=limits,
    )
    stored = await load_approval_facts(
        session, recovery_case=recovery_case, action=action, purchase=purchase, snapshot=snapshot
    )
    orders = await load_registered_orders(session, purchase_id=purchase.id)
    conflict = limits.payment_evidence_conflict or any(order.needs_person for order in orders)
    facts = StepFacts(
        amount_minor=amount_minor,
        currency=currency,
        # Without a conflict it is still not clear while a payment has no decided truth.
        evidence_conflicts=conflict or (None if await _undecided(session, purchase.id) else False),
        money_may_have_arrived=snapshot.purchase_paid
        or snapshot.late_authorization_detected_at is not None
        or purchase.possible_double_payment_at is not None
        # Somebody can pay at an address right now, or a browser reported a payment there.
        or limits.pay_address_live,
        dispute_reported=limits.dispute_reported,
        customer_message_open=limits.customer_message_open,
        orders_checked=not (limits.join_pending or limits.order_registration_open),
    )
    return _step(action, approval, facts, stored, await _messages(session, purchase.id))


async def _undecided(session: AsyncSession, purchase_id: UUID) -> bool:
    """A payment of this purchase that nobody can call failed, paid or conflicting yet."""
    latest = (
        select(PaymentTruthSnapshotRecord.state)
        .select_from(PaymentAttempt)
        .outerjoin(
            PaymentTruthSnapshotRecord,
            PaymentTruthSnapshotRecord.payment_attempt_id == PaymentAttempt.id,
        )
        .where(PaymentAttempt.purchase_id == purchase_id)
        .order_by(PaymentAttempt.id, PaymentTruthSnapshotRecord.version.desc())
        .distinct(PaymentAttempt.id)
    )
    return any(state is None or state in UNDECIDED_TRUTH for state in await session.scalars(latest))


async def _messages(session: AsyncSession, purchase_id: UUID) -> list[int]:
    """How many messages came and how many were settled. Both only grow, so a message that came and
    was settled in between is noticed as well."""
    orders = select(Purchase.id).where(
        or_(Purchase.id == purchase_id, Purchase.joined_into_id == purchase_id)
    )
    found = await session.execute(
        select(func.count(), func.count(CustomerMessage.resolved_at)).where(
            CustomerMessage.purchase_id.in_(orders)
        )
    )
    return [int(number) for number in found.one()]


# An approval that expired or was made invalid asks nobody any more.
_ASKED: Final = frozenset(
    {
        RecoveryApprovalStatus.PENDING.value,
        RecoveryApprovalStatus.APPROVED.value,
        RecoveryApprovalStatus.REJECTED.value,
    }
)


def _step(
    action: RecoveryAction,
    approval: RecoveryApproval | None,
    facts: StepFacts,
    stored: dict[str, object] | None,
    messages: list[int] | None,
) -> CurrentStep:
    asked = approval if approval is not None and approval.status in _ASKED else None
    return CurrentStep(
        action_id=action.id,
        approval=asked,
        facts=facts,
        person_decides=asked is not None
        or action.status == RecoveryActionStatus.APPROVAL_REQUIRED.value,
        facts_sha256=canonical_sha256(stored) if stored is not None else None,
        evidence_sha256=canonical_sha256(
            {
                "action.id": str(action.id),
                "approval": stored,
                "step": asdict(facts),
                "messages": messages,
            }
        ),
    )


def today_reasons(approval: RecoveryApproval | None) -> tuple[str, ...]:
    if approval is None:
        return ()
    codes = approval.request_context.get("reason_codes")
    return tuple(str(code) for code in codes) if isinstance(codes, list) else ("not_recorded",)


def compare(step: CurrentStep, *, limit_minor: int, looked_at: datetime) -> ShadowAnswer:
    approval = step.approval
    return ShadowAnswer(
        action_id=step.action_id,
        approval_id=approval.id if approval is not None else None,
        person_decides=step.person_decides,
        evidence_sha256=step.evidence_sha256,
        today_reasons=today_reasons(approval),
        shadow_reasons=exception_reasons(step.facts, limit_minor=limit_minor),
        limit_minor=limit_minor,
        amount_minor=step.facts.amount_minor,
        currency=step.facts.currency,
        asked_at=approval.requested_at if approval is not None else None,
        expires_at=approval.expires_at if approval is not None else None,
        looked_at=looked_at,
    )


@dataclass(frozen=True, slots=True)
class ExceptionQueue:
    """What waits now. ``answers`` stands in the order for the person."""

    answers: tuple[ShadowAnswer, ...]
    counts: ShadowCounts
    # There are more steps than were looked at. The counts are then not the whole truth.
    incomplete: bool


async def look_at_waiting_steps(
    session: AsyncSession,
    *,
    store: ShadowAnswerStore,
    now: datetime,
    limit_minor: int = DEFAULT_APPROVAL_THRESHOLD_MINOR,
    at_most: int = 200,
) -> ExceptionQueue:
    """Give the second opinion about each waiting step and keep it. Nothing else changes."""
    if now.utcoffset() is None:
        raise ValueError("The time of the look needs a time zone")
    ids = tuple(
        await session.scalars(
            select(RecoveryAction.id)
            .where(
                RecoveryAction.status.in_(WAITING),
                or_(
                    RecoveryAction.action_type.in_([item.value for item in MONEY_REQUEST_ACTIONS]),
                    and_(
                        RecoveryAction.action_type
                        == RecoveryActionType.SEND_RECOVERY_MESSAGE.value,
                        exists().where(RecoveryApproval.recovery_action_id == RecoveryAction.id),
                    ),
                ),
            )
            .order_by(RecoveryAction.created_at, RecoveryAction.id)
            .limit(at_most + 1)
        )
    )
    answers = []
    for action_id in ids[:at_most]:
        step = await load_current_step(session, action_id=action_id, as_of=now)
        if step is None:
            continue
        answers.append(compare(step, limit_minor=limit_minor, looked_at=now))
    for answer in answers:
        await store.save(answer)
    return ExceptionQueue(in_order(answers), count(answers), incomplete=len(ids) > at_most)
