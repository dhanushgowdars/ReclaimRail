"""Look for states that must never exist, and stop recovery when one does.

Locks and constraints already prevent these. This check assumes they can still fail,
for example after a manual database change, and then pauses new links and messages.
Safety work (withdrawing links, looking up lost answers) continues.
"""

import logging
import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final
from uuid import UUID

from sqlalchemy import and_, cast, exists, func, or_, select
from sqlalchemy.dialects.postgresql import JSONPATH
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models.payment import PaymentAttempt, PaymentStateTransition
from app.db.models.purchase import Purchase, PurchaseStatus
from app.db.models.recovery import (
    RecoveryAction,
    RecoveryActionStatus,
    RecoveryApproval,
    RecoveryApprovalStatus,
    RecoveryAuditEvent,
    RecoveryCase,
)
from app.db.models.recovery_outcome import RecoveryOutcome
from app.db.models.webhook import WebhookEvent
from app.domain.payments import PaymentState, PaymentTransitionOutcome
from app.domain.payments.failures import FailureClass
from app.domain.recovery import MONEY_REQUEST_ACTIONS, RecoveryCaseStatus
from app.services.assigned_purchases import PurchaseGroup, purchase_groups
from app.services.purchase_service import TERMINAL_CASE_STATUS_VALUES
from app.services.recovery_approval_service import APPROVAL_BOUNDARY_CHECK
from app.services.recovery_limits import failure_policy_of
from app.services.recovery_stop_service import RecoveryStopConflictError, activate_recovery_stop

LOGGER = logging.getLogger("reclaimrail.invariant-monitor")
SessionFactory = async_sessionmaker[AsyncSession]

MONITOR_NAME: Final = "invariant-monitor"
OPEN_LINK_STATUSES: Final = ("created", "partially_paid")
# Payment links live for at most a week, so an older one can no longer be paid.
OPEN_LINK_LOOKBACK: Final = timedelta(days=8)
REPORTED_IDS: Final = 5
# What was stored this shortly before a request may not have been readable for it yet: an event
# gets its time first and is committed afterwards. In doubt the monitor stays silent.
KNOWN_BEFORE: Final = timedelta(minutes=5)
# So many steps are looked at together. It bounds the memory of one look.
STEPS_AT_ONCE: Final = 1_000
# These two events are written with every request for money, before the request is made.
MONEY_REQUESTED: Final = ("action.payment_link.started", "action.pay_address.made")
_THRESHOLD_IN_RULE: Final = re.compile(r"Review is required at (\d+) minor units")


@dataclass(frozen=True, slots=True)
class InvariantViolation:
    code: str
    subject_id: UUID
    account_id: str | None


@dataclass(frozen=True, slots=True)
class _Request:
    """One time a step asked for money. A step can ask again after a busy provider."""

    at: datetime
    said_to_need: bool = False
    amount_minor: int | None = None
    threshold_minor: int | None = None


@dataclass(frozen=True, slots=True)
class _Told:
    """What one event said about a payment, as it was stored then."""

    provider_payment_id: str
    order: str
    at: datetime
    unclear_failure: bool


@dataclass(frozen=True, slots=True)
class _Step:
    action_id: UUID
    case_id: UUID
    purchase_id: UUID | None
    account_id: str | None
    order: str
    asks_for_money: bool
    has_approval: bool
    started_at: datetime | None
    handed_over_at: datetime | None
    amount_minor: int | None
    # Of the newest judgement of the step, which is not always that of its request.
    judged_at: datetime | None
    rule: str | None


def _number(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _threshold_in(step: _Step, request: _Request) -> int | None:
    """Requests from before the threshold was written into the event have it in their check, as
    long as the step was not judged again. A later limit says nothing about the request."""
    if step.rule is None or not (request.at == step.started_at == step.judged_at):
        return None
    found = _THRESHOLD_IN_RULE.match(step.rule)
    return int(found.group(1)) if found is not None else None


def _order_of(order_id: str | None, payment_id: str) -> str:
    """The number of the purchase that a payment had before any joining."""
    return order_id or payment_id


def _was_one_purchase(group: PurchaseGroup, first: str, second: str, *, at: datetime) -> bool:
    """Whether both orders were known to be one purchase then. Joined later does not count."""
    if first == second:
        return True
    rows = {row.id: row for row in group.members}
    by_order = {row.provider_reference: row for row in group.members}

    def reached(order: str) -> set[UUID]:
        row, ids = by_order.get(order), set[UUID]()
        while row is not None:
            ids.add(row.id)
            if row.joined_into_id is None or row.joined_at is None or row.joined_at > at:
                break
            row = rows.get(row.joined_into_id)
        return ids

    return bool(reached(first) & reached(second))


async def _load_steps(session: AsyncSession, ids: Sequence[UUID]) -> list[_Step]:
    boundary = func.jsonb_path_query_first(
        RecoveryAction.policy_check_results,
        cast(f'$[*] ? (@.code == "{APPROVAL_BOUNDARY_CHECK}").rule', JSONPATH),
    )
    rows = await session.execute(
        select(
            RecoveryAction.id,
            RecoveryAction.recovery_case_id,
            RecoveryCase.purchase_id,
            PaymentAttempt.account_id,
            PaymentAttempt.provider_order_id,
            PaymentAttempt.provider_payment_id,
            RecoveryAction.action_type,
            exists().where(RecoveryApproval.recovery_action_id == RecoveryAction.id),
            RecoveryAction.started_at,
            RecoveryAction.delivery_started_at,
            RecoveryAction.amount_minor,
            RecoveryAction.policy_evaluated_at,
            boundary,
        )
        .join(RecoveryCase, RecoveryCase.id == RecoveryAction.recovery_case_id)
        .join(PaymentAttempt, PaymentAttempt.id == RecoveryCase.payment_attempt_id)
        .where(RecoveryAction.id.in_(ids))
    )
    return [
        _Step(
            action_id=action_id,
            case_id=case_id,
            purchase_id=purchase_id,
            account_id=account_id,
            order=_order_of(order_id, payment_id),
            asks_for_money=action_type in MONEY_REQUEST_ACTIONS,
            has_approval=has_approval,
            started_at=started_at,
            handed_over_at=handed_over_at,
            amount_minor=amount,
            judged_at=judged_at,
            rule=rule if isinstance(rule, str) else None,
        )
        for (
            action_id,
            case_id,
            purchase_id,
            account_id,
            order_id,
            payment_id,
            action_type,
            has_approval,
            started_at,
            handed_over_at,
            amount,
            judged_at,
            rule,
        ) in rows.tuples()
    ]


async def _load_requests(session: AsyncSession, ids: Sequence[UUID]) -> dict[UUID, list[_Request]]:
    data = RecoveryAuditEvent.event_data
    requests: dict[UUID, list[_Request]] = defaultdict(list)
    for action_id, occurred_at, needed_for, amount, threshold in (
        await session.execute(
            select(
                RecoveryAuditEvent.recovery_action_id,
                RecoveryAuditEvent.occurred_at,
                data["person_needed_for"],
                data["amount_minor"],
                data["approval_threshold_minor"],
            ).where(
                RecoveryAuditEvent.recovery_action_id.in_(ids),
                RecoveryAuditEvent.event_type.in_(MONEY_REQUESTED),
            )
        )
    ).tuples():
        if action_id is not None:
            requests[action_id].append(
                _Request(occurred_at, bool(needed_for), _number(amount), _number(threshold))
            )
    return requests


async def _load_told(session: AsyncSession, purchase_ids: set[UUID]) -> dict[UUID, list[_Told]]:
    """What was said about the payments of the purchases with an unclear failure, in order."""
    policy = failure_policy_of(session)
    entity = WebhookEvent.payload["payload"]["payment"]["entity"]
    told: dict[UUID, list[_Told]] = defaultdict(list)
    orders: dict[str, str] = {}
    for purchase_id, payment_id, state, at, code, reason, source, method, order_id in (
        await session.execute(
            select(
                PaymentAttempt.purchase_id,
                PaymentAttempt.provider_payment_id,
                PaymentStateTransition.resulting_state,
                PaymentStateTransition.processed_at,
                # Never the whole event: it also holds the contact of the customer.
                *(
                    entity[name].astext
                    for name in ("error_code", "error_reason", "error_source", "method", "order_id")
                ),
            )
            .join(PaymentAttempt, PaymentAttempt.id == PaymentStateTransition.payment_attempt_id)
            .join(WebhookEvent, WebhookEvent.id == PaymentStateTransition.webhook_event_id)
            .where(
                PaymentAttempt.purchase_id.in_(purchase_ids),
                PaymentStateTransition.outcome == PaymentTransitionOutcome.APPLIED.value,
            )
            .order_by(PaymentStateTransition.processed_at, PaymentStateTransition.resulting_version)
        )
    ).tuples():
        if purchase_id is None:
            continue
        # The payment itself keeps no reason after a late success, but its events do.
        unclear = state == PaymentState.FAILED.value and (
            policy.classify(
                error_code=code, error_reason=reason, error_source=source, method=method
            )
            is not FailureClass.DEFINITE
        )
        # A payment can get its order only with a later event. Until then it was a purchase alone.
        orders[payment_id] = order_id or orders.get(payment_id) or payment_id
        told[purchase_id].append(_Told(payment_id, orders[payment_id], at, unclear))
    return {
        purchase_id: items
        for purchase_id, items in told.items()
        if any(item.unclear_failure for item in items)
    }


def _known_unclear_failures(
    told: Sequence[_Told], group: PurchaseGroup, *, order: str, at: datetime
) -> frozenset[str]:
    latest = {item.provider_payment_id: item for item in told if item.at <= at}
    known_since = at - KNOWN_BEFORE
    return frozenset(
        item.provider_payment_id
        for item in latest.values()
        if item.unclear_failure
        and item.at <= known_since
        and _was_one_purchase(group, item.order, order, at=known_since)
    )


@dataclass(frozen=True, slots=True)
class _Repeat:
    """A message, a reminder or a notice to the shop, sent although these failures were known."""

    step: _Step
    at: datetime
    unclear: frozenset[str]


async def _without_a_yes(session: AsyncSession, repeats: Sequence[_Repeat]) -> list[_Repeat]:
    """Those for which nobody who saw the failures had said yes in the same case.

    A yes that ended later still counts for what was sent before, and one from before the facts
    were stored counts for everything: in doubt the monitor stays silent.
    """
    if not repeats:
        return []
    yes: dict[UUID, list[tuple[datetime, dict[str, object] | None]]] = defaultdict(list)
    for case_id, decided_at, facts in (
        await session.execute(
            select(
                RecoveryApproval.recovery_case_id,
                RecoveryApproval.decided_at,
                RecoveryApproval.approved_facts,
            ).where(
                RecoveryApproval.recovery_case_id.in_({item.step.case_id for item in repeats}),
                RecoveryApproval.decided_at.is_not(None),
                RecoveryApproval.decided_by.is_not(None),
                RecoveryApproval.status.in_(
                    (
                        RecoveryApprovalStatus.APPROVED.value,
                        RecoveryApprovalStatus.INVALIDATED.value,
                    )
                ),
            )
        )
    ).tuples():
        if decided_at is not None:
            yes[case_id].append((decided_at, facts))
    return [
        item
        for item in repeats
        if not any(
            decided_at <= item.at
            and (
                facts is None
                or all(
                    facts.get(f"payment.{payment_id}.state") == PaymentState.FAILED.value
                    for payment_id in item.unclear
                )
            )
            for decided_at, facts in yes[item.step.case_id]
        )
    ]


async def _asked_without_a_person(
    session: AsyncSession, ids: Sequence[UUID]
) -> list[tuple[UUID, str | None]]:
    steps = await _load_steps(session, ids)
    requests = await _load_requests(session, ids)
    told = await _load_told(
        session, {step.purchase_id for step in steps if step.purchase_id is not None}
    )
    groups = await purchase_groups(session, set(told)) if told else {}

    def known_unclear(step: _Step, at: datetime) -> frozenset[str]:
        if step.purchase_id is None or step.purchase_id not in groups:
            return frozenset()
        return _known_unclear_failures(
            told[step.purchase_id], groups[step.purchase_id], order=step.order, at=at
        )

    found: list[tuple[UUID, str | None]] = []
    repeats: list[_Repeat] = []
    for step in steps:
        if step.asks_for_money and not step.has_approval:
            made = requests[step.action_id]
            if step.started_at is not None and step.started_at not in {item.at for item in made}:
                # A request without its event is one too.
                made.append(_Request(at=step.started_at))
            for request in made:
                threshold = request.threshold_minor or _threshold_in(step, request)
                amount = request.amount_minor or step.amount_minor
                if (
                    request.said_to_need
                    or (threshold is not None and amount is not None and amount >= threshold)
                    or known_unclear(step, request.at)
                ):
                    found.append((step.action_id, step.account_id))
                    break
        at = step.handed_over_at
        if at is not None and (unclear := known_unclear(step, at)):
            repeats.append(_Repeat(step, at, unclear))
    already = {action_id for action_id, _ in found}
    found.extend(
        (item.step.action_id, item.step.account_id)
        for item in await _without_a_yes(session, repeats)
        if item.step.action_id not in already
    )
    return found


async def _asked_for_money_without_a_person(
    session: AsyncSession, *, checked_at: datetime
) -> list[tuple[UUID, str | None]]:
    """Steps that asked for money, needed a person at that moment and had none.

    A link and an address ask for money, and a message, a reminder or a notice to the shop asks
    for the same money again. What counts is what was known at that moment. A failure that came
    later proves nothing against it. The unclear failures are read from the payment events and
    judged again here, not from what the executor wrote about itself, so that an error in the
    executor is found too. The threshold can only come from the request: the setting of today
    says nothing about that day.
    """
    since = checked_at - OPEN_LINK_LOOKBACK
    ids = (
        await session.scalars(
            select(RecoveryAction.id)
            .where(
                or_(
                    and_(
                        RecoveryAction.action_type.in_(
                            [item.value for item in MONEY_REQUEST_ACTIONS]
                        ),
                        # Whatever became of the step: a request that failed was made.
                        RecoveryAction.started_at >= since,
                        ~exists().where(RecoveryApproval.recovery_action_id == RecoveryAction.id),
                    ),
                    RecoveryAction.delivery_started_at >= since,
                )
            )
            .order_by(RecoveryAction.id)
        )
    ).all()
    found: list[tuple[UUID, str | None]] = []
    for start in range(0, len(ids), STEPS_AT_ONCE):
        found.extend(await _asked_without_a_person(session, ids[start : start + STEPS_AT_ONCE]))
    return found


async def find_invariant_violations(
    session: AsyncSession,
    *,
    checked_at: datetime,
) -> tuple[InvariantViolation, ...]:
    cases_with_account = (
        select(RecoveryCase, PaymentAttempt.account_id)
        .join(PaymentAttempt, PaymentAttempt.id == RecoveryCase.payment_attempt_id)
        .subquery()
    )
    link_is_open = (
        RecoveryAction.provider_action_id.is_not(None),
        RecoveryAction.provider_action_status.in_(OPEN_LINK_STATUSES),
        RecoveryAction.created_at >= checked_at - OPEN_LINK_LOOKBACK,
    )
    checks = {
        "purchase_has_two_open_links": (
            select(cases_with_account.c.purchase_id, func.min(cases_with_account.c.account_id))
            .join(RecoveryAction, RecoveryAction.recovery_case_id == cases_with_account.c.id)
            .where(
                *link_is_open,
                cases_with_account.c.purchase_id.is_not(None),
                cases_with_account.c.link_withdrawal_reason.is_(None),
            )
            .group_by(cases_with_account.c.purchase_id)
            .having(func.count() > 1)
        ),
        "closed_case_has_open_link": (
            select(cases_with_account.c.id, cases_with_account.c.account_id)
            .join(RecoveryAction, RecoveryAction.recovery_case_id == cases_with_account.c.id)
            .where(*link_is_open, cases_with_account.c.status.in_(TERMINAL_CASE_STATUS_VALUES))
        ),
        "purchase_recovered_twice": (
            select(cases_with_account.c.purchase_id, func.min(cases_with_account.c.account_id))
            .join(RecoveryOutcome, RecoveryOutcome.recovery_case_id == cases_with_account.c.id)
            .join(Purchase, Purchase.id == cases_with_account.c.purchase_id)
            .where(
                # Two orders can each be recovered before they are found to be one
                # purchase. That is a double payment, already shown to a person.
                Purchase.possible_double_payment_at.is_(None),
                RecoveryOutcome.gross_recovered_minor > RecoveryOutcome.reversed_minor,
            )
            .group_by(cases_with_account.c.purchase_id)
            .having(func.count() > 1)
        ),
        "recovered_case_on_unpaid_purchase": (
            select(cases_with_account.c.id, cases_with_account.c.account_id)
            .join(Purchase, Purchase.id == cases_with_account.c.purchase_id)
            .where(
                cases_with_account.c.status == RecoveryCaseStatus.RECOVERED.value,
                Purchase.status == PurchaseStatus.UNPAID.value,
            )
        ),
        "action_ran_without_approval": (
            select(RecoveryAction.id, cases_with_account.c.account_id)
            .join(cases_with_account, cases_with_account.c.id == RecoveryAction.recovery_case_id)
            .join(RecoveryApproval, RecoveryApproval.recovery_action_id == RecoveryAction.id)
            .where(
                RecoveryAction.status.in_(
                    (
                        RecoveryActionStatus.EXECUTING.value,
                        RecoveryActionStatus.NEEDS_CHECK.value,
                        RecoveryActionStatus.SUCCEEDED.value,
                    ),
                ),
                RecoveryApproval.status != RecoveryApprovalStatus.APPROVED.value,
            )
        ),
    }
    violations: list[InvariantViolation] = []
    for code, statement in checks.items():
        violations.extend(
            InvariantViolation(code=code, subject_id=subject_id, account_id=account_id)
            for subject_id, account_id in (await session.execute(statement)).tuples()
        )
    violations.extend(
        InvariantViolation("action_ran_without_approval", action_id, account_id)
        for action_id, account_id in await _asked_for_money_without_a_person(
            session, checked_at=checked_at
        )
    )
    return tuple(violations)


async def monitor_recovery_invariants(
    session_factory: SessionFactory,
    *,
    checked_at: datetime,
) -> tuple[InvariantViolation, ...]:
    """Report every violation and pause recovery for the shops concerned.

    A released stop comes back while the violation is still there.
    """
    if checked_at.tzinfo is None or checked_at.utcoffset() is None:
        raise ValueError("Invariant check time must be timezone-aware")
    async with session_factory() as session:
        violations = await find_invariant_violations(session, checked_at=checked_at)
    by_account: dict[str | None, list[InvariantViolation]] = defaultdict(list)
    for violation in violations:
        by_account[violation.account_id].append(violation)
    for account_id, found in by_account.items():
        LOGGER.error(
            "Recovery stopped, impossible state found: %s",
            ", ".join(f"{item.code}={item.subject_id}" for item in found),
        )
        shown = "; ".join(f"{item.code} ({item.subject_id})" for item in found[:REPORTED_IDS])
        more = f"; and {len(found) - REPORTED_IDS} more" if len(found) > REPORTED_IDS else ""
        try:
            async with session_factory.begin() as session:
                await activate_recovery_stop(
                    session,
                    account_id=account_id,
                    reason=f"Impossible state found: {shown}{more}",
                    activated_by=MONITOR_NAME,
                    activated_at=checked_at,
                )
        except RecoveryStopConflictError:
            continue
    return violations
