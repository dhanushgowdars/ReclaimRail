"""Look for states that must never exist, and stop recovery when one does.

Locks and constraints already prevent these. This check assumes they can still fail,
for example after a manual database change, and then pauses new links and messages.
Safety work (withdrawing links, looking up lost answers) continues.

The second calculation of the money (``app/reconciliation``) runs with it. A difference pauses
recovery in the same way until a person has looked. Nothing is corrected here.
"""

import logging
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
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
from app.reconciliation import PageOfPurchases, Verdict, check_page, read_only
from app.services.purchase_service import TERMINAL_CASE_STATUS_VALUES
from app.services.recovery_stop_service import RecoveryStopConflictError, activate_recovery_stop

LOGGER = logging.getLogger("reclaimrail.invariant-monitor")
SessionFactory = async_sessionmaker[AsyncSession]

MONITOR_NAME: Final = "invariant-monitor"
OPEN_LINK_STATUSES: Final = ("created", "partially_paid")
# Payment links live for at most a week, so an older one can no longer be paid.
OPEN_LINK_LOOKBACK: Final = timedelta(days=8)
REPORTED_IDS: Final = 5
# So many purchases are calculated again with each check. The next check takes the next ones.
PURCHASES_AT_ONCE: Final = 200


@dataclass(frozen=True, slots=True)
class InvariantViolation:
    code: str
    subject_id: UUID
    account_id: str | None


@dataclass(slots=True)
class MoneyRound:
    """Where the second calculation stands. A round goes through every purchase once."""

    after: UUID | None = None
    counted: Counter[Verdict] = field(default_factory=Counter)
    # The numbers of the last whole round.
    last: Counter[Verdict] | None = None

    def add(self, page: PageOfPurchases) -> None:
        self.counted.update(check.verdict for check in page.checks)
        self.after = page.next_after
        if self.after is None:
            self.last, self.counted = self.counted, Counter()

    def metrics(self) -> dict[str, int]:
        """The last whole round, or the first one so far."""
        shown = self.counted if self.last is None else self.last
        return {
            "money_matches": shown[Verdict.MATCHES],
            "money_differences": shown[Verdict.DIFFERENCE],
            "money_cannot_be_checked": shown[Verdict.CANNOT_BE_CHECKED],
        }


async def find_money_differences(
    session_factory: SessionFactory, *, checked_at: datetime, money: MoneyRound
) -> tuple[InvariantViolation, ...]:
    """Calculate the next purchases again, from their raw events alone. This only reads."""
    async with read_only(session_factory) as connection:
        page = await check_page(
            connection, checked_at=checked_at, after=money.after, size=PURCHASES_AT_ONCE
        )
    money.add(page)
    found = []
    for check in page.checks:
        for code in dict.fromkeys(item.code.value for item in check.differences):
            found.append(InvariantViolation(f"money_{code}", check.purchase_id, check.account_id))
        for item in check.differences:
            LOGGER.error(
                "The money of purchase %s differs: %s, %s. From the events: %s. Stored: %s. "
                "Events: %s",
                check.purchase_id,
                item.code.value,
                item.about,
                item.calculated,
                item.stored,
                ", ".join(item.events) or "none",
            )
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
    return tuple(violations)


async def monitor_recovery_invariants(
    session_factory: SessionFactory,
    *,
    checked_at: datetime,
    money: MoneyRound | None = None,
) -> tuple[InvariantViolation, ...]:
    """Report every violation and pause recovery for the shops concerned.

    A released stop comes back while the violation is still there. With ``money`` the next purchases
    are calculated again too, and it keeps the place and the numbers.
    """
    if checked_at.tzinfo is None or checked_at.utcoffset() is None:
        raise ValueError("Invariant check time must be timezone-aware")
    async with session_factory() as session:
        violations = await find_invariant_violations(session, checked_at=checked_at)
    await _pause_recovery(session_factory, violations, checked_at=checked_at)
    if money is not None:
        differences = await find_money_differences(
            session_factory, checked_at=checked_at, money=money
        )
        await _pause_recovery(session_factory, differences, checked_at=checked_at)
        violations += differences
    return violations


async def _pause_recovery(
    session_factory: SessionFactory,
    violations: Iterable[InvariantViolation],
    *,
    checked_at: datetime,
) -> None:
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
