"""Look for states that must never exist, and stop recovery when one does.

Locks and constraints already prevent these. This check assumes they can still fail,
for example after a manual database change, and then pauses new links and messages.
Safety work (withdrawing links, looking up lost answers) continues.
"""

import logging
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models.payment import PaymentAttempt
from app.db.models.purchase import Purchase, PurchaseStatus
from app.db.models.recovery import (
    RecoveryAction,
    RecoveryActionStatus,
    RecoveryApproval,
    RecoveryApprovalStatus,
    RecoveryCase,
)
from app.db.models.recovery_outcome import RecoveryOutcome
from app.domain.recovery import RecoveryCaseStatus
from app.services.purchase_service import TERMINAL_CASE_STATUS_VALUES
from app.services.recovery_stop_service import RecoveryStopConflictError, activate_recovery_stop

LOGGER = logging.getLogger("reclaimrail.invariant-monitor")
SessionFactory = async_sessionmaker[AsyncSession]

MONITOR_NAME: Final = "invariant-monitor"
OPEN_LINK_STATUSES: Final = ("created", "partially_paid")
# Payment links live for at most a week, so an older one can no longer be paid.
OPEN_LINK_LOOKBACK: Final = timedelta(days=8)
REPORTED_IDS: Final = 5


@dataclass(frozen=True, slots=True)
class InvariantViolation:
    code: str
    subject_id: UUID
    account_id: str | None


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
