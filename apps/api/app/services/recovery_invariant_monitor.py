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

from sqlalchemy import exists, func, select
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

    payment_id: UUID
    order: str
    at: datetime
    unclear_failure: bool


def _number(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _threshold_in(checks: Sequence[dict[str, str]] | None) -> int | None:
    """Requests from before the threshold was written into the event have it in their check."""
    for check in checks or ():
        found = _THRESHOLD_IN_RULE.match(str(check.get("rule")))
        if check.get("code") == APPROVAL_BOUNDARY_CHECK and found is not None:
            return int(found.group(1))
    return None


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


async def _asked_for_money_without_a_person(
    session: AsyncSession, *, checked_at: datetime
) -> tuple[tuple[UUID, str | None], ...]:
    """Steps that asked for money, needed a person at that moment and never had an approval.

    What counts is what was known at the request. A failure that came later proves nothing
    against it. The unclear failures are read from the payment events and judged again here, not
    from what the executor wrote about itself, so that an error in the executor is found too. The
    threshold can only come from the request: the setting of today says nothing about that day.
    """
    asked = (
        select(
            RecoveryAction.id,
            RecoveryCase.purchase_id,
            PaymentAttempt.account_id,
            PaymentAttempt.provider_order_id,
            PaymentAttempt.provider_payment_id,
            RecoveryAction.started_at,
            RecoveryAction.amount_minor,
            RecoveryAction.policy_check_results,
        )
        .join(RecoveryCase, RecoveryCase.id == RecoveryAction.recovery_case_id)
        .join(PaymentAttempt, PaymentAttempt.id == RecoveryCase.payment_attempt_id)
        .where(
            RecoveryAction.action_type.in_([item.value for item in MONEY_REQUEST_ACTIONS]),
            # Whatever became of the step: a request that failed or was cancelled was made.
            RecoveryAction.started_at >= checked_at - OPEN_LINK_LOOKBACK,
            ~exists().where(RecoveryApproval.recovery_action_id == RecoveryAction.id),
        )
    )
    steps = (await session.execute(asked)).tuples().all()
    if not steps:
        return ()
    asked_steps = asked.subquery()

    requests: dict[UUID, list[_Request]] = defaultdict(list)
    for action_id, occurred_at, data in (
        await session.execute(
            select(
                RecoveryAuditEvent.recovery_action_id,
                RecoveryAuditEvent.occurred_at,
                RecoveryAuditEvent.event_data,
            ).where(
                RecoveryAuditEvent.recovery_action_id.in_(select(asked_steps.c.id)),
                RecoveryAuditEvent.event_type.in_(MONEY_REQUESTED),
            )
        )
    ).tuples():
        if action_id is not None:
            requests[action_id].append(
                _Request(
                    at=occurred_at,
                    said_to_need=bool(data.get("person_needed_for")),
                    amount_minor=_number(data.get("amount_minor")),
                    threshold_minor=_number(data.get("approval_threshold_minor")),
                )
            )

    policy = failure_policy_of(session)
    told: dict[UUID, list[_Told]] = defaultdict(list)
    orders: dict[UUID, str] = {}
    for purchase_id, payment_id, provider_payment_id, state, at, entity in (
        await session.execute(
            select(
                PaymentAttempt.purchase_id,
                PaymentAttempt.id,
                PaymentAttempt.provider_payment_id,
                PaymentStateTransition.resulting_state,
                PaymentStateTransition.processed_at,
                WebhookEvent.payload["payload"]["payment"]["entity"],
            )
            .join(PaymentAttempt, PaymentAttempt.id == PaymentStateTransition.payment_attempt_id)
            .join(WebhookEvent, WebhookEvent.id == PaymentStateTransition.webhook_event_id)
            .where(
                PaymentAttempt.purchase_id.in_(select(asked_steps.c.purchase_id)),
                PaymentStateTransition.outcome == PaymentTransitionOutcome.APPLIED.value,
            )
            .order_by(PaymentStateTransition.processed_at, PaymentStateTransition.resulting_version)
        )
    ).tuples():
        if purchase_id is None:
            continue
        # The payment itself keeps no reason after a late success, but its events do.
        unclear = (
            state == PaymentState.FAILED.value
            and isinstance(entity, dict)
            and policy.classify(
                error_code=entity.get("error_code"),
                error_reason=entity.get("error_reason"),
                error_source=entity.get("error_source"),
                method=entity.get("method"),
            )
            is not FailureClass.DEFINITE
        )
        # A payment can get its order only with a later event. Until then it was a purchase alone.
        named = entity.get("order_id") if isinstance(entity, dict) else None
        orders[payment_id] = named or orders.get(payment_id) or provider_payment_id
        told[purchase_id].append(_Told(payment_id, orders[payment_id], at, unclear))

    groups = await purchase_groups(
        session, {step[1] for step in steps if step[1] is not None and step[1] in told}
    )

    def an_unclear_failure_was_known(purchase_id: UUID, order: str, at: datetime) -> bool:
        latest = {item.payment_id: item for item in told[purchase_id] if item.at <= at}
        known_since = at - KNOWN_BEFORE
        return any(
            item.unclear_failure
            and item.at <= known_since
            and _was_one_purchase(groups[purchase_id], item.order, order, at=known_since)
            for item in latest.values()
        )

    found: list[tuple[UUID, str | None]] = []
    for (
        action_id,
        purchase_id,
        account_id,
        order_id,
        provider_payment_id,
        started_at,
        amount,
        checks,
    ) in steps:
        made = requests[action_id]
        if started_at is not None and started_at not in {request.at for request in made}:
            # A request without its event is one too.
            made.append(_Request(at=started_at))
        order = _order_of(order_id, provider_payment_id)
        for request in made:
            threshold = request.threshold_minor or _threshold_in(checks)
            asked_for = request.amount_minor or amount
            if (
                request.said_to_need
                or (threshold is not None and asked_for is not None and asked_for >= threshold)
                or (
                    purchase_id in groups
                    and an_unclear_failure_was_known(purchase_id, order, request.at)
                )
            ):
                found.append((action_id, account_id))
                break
    return tuple(found)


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
