"""What can be said today about extra money for one shop, and what cannot (AR-11, DEC-203).

Three things that are never added together: the estimate from a control group that was in force,
plain counts from the shadow, and what was paid through our own ways. In the shadow both groups
are treated alike, so a difference between them would be chance: only counts are given.

Read only. Nobody decides anything from it.
"""

from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import Any, Final

from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.intelligence import ExperimentAssignment, ShadowJob, StrategyChoice
from app.db.models.original_order import RecoveryCredit
from app.db.models.payment import PaymentAttempt
from app.db.models.purchase import Purchase, PurchaseStatus
from app.db.models.recovery_decision import RecoveryDecisionRecord
from app.domain.experiments.assignment import Group
from app.domain.experiments.estimate import ExtraMoney, Finding, GroupCount, count, estimate
from app.domain.experiments.outcomes import DEFAULT_RULE
from app.domain.experiments.through_us import PaidThroughUs, RouteCredit, paid_through_us
from app.services.assigned_purchases import StoredAssignment, load_assigned
from app.services.shadow_parts import MAXIMUM_TRIES

REPORT_VERSION: Final = "commercial-measurement-v1"
# The part of the hour may be late by its own retries. Later than this, something is wrong.
LATE: Final = timedelta(hours=3)
SAYS: Final[dict[Finding, str]] = {
    Finding.NO_CONTROL_GROUP: "Not measured against a control group.",
    Finding.NOT_ENOUGH: "Too few finished purchases in one of the groups. Only counts are shown.",
    Finding.NOT_KNOWN: "The range contains zero: not known. This is no proof of no effect.",
    Finding.MORE: "More was paid than by customers who were left alone, with this range.",
    Finding.LESS: "Less was paid than by customers who were left alone, with this range.",
}


@dataclass(frozen=True, slots=True)
class Measurement:
    """Of one shop, at one time."""

    account_id: str
    as_of: datetime
    # One for each currency. Empty: no group was ever in force.
    extra: tuple[ExtraMoney, ...]
    # Assigned in the shadow, where nobody was left alone. Counts only.
    shadow: dict[str, GroupCount]
    # Several draws for what turned out to be one purchase. In no estimate until there is a rule.
    joined_unresolved_in_force: dict[str, int]
    joined_unresolved_shadow: dict[str, int]
    # Should have an outcome by now and has none. They stand under "waiting" in the counts.
    overdue: int
    without_choice: int
    # Decisions that the part of learning gave up on. Some of them may be missing above.
    given_up: int
    # Counted as paid, by a payment that only the link names. Its outcome stays unknown, and only
    # contacted purchases have links. So this makes the two groups unlike.
    payment_missing: dict[str, int]
    # Not extra, not earned, not caused by us.
    through_us: tuple[PaidThroughUs, ...]

    def _nothing_to_say(self) -> str | None:
        if self.extra:
            return None
        if any(self.joined_unresolved_in_force.values()):
            return "Not known: every purchase of the groups has more than one draw."
        return SAYS[Finding.NO_CONTROL_GROUP]

    def as_record(self) -> dict[str, Any]:
        """Plain values, with the words that belong to each number."""
        return {
            "version": REPORT_VERSION,
            "account_id": self.account_id,
            "as_of": self.as_of.isoformat(),
            "extra_money": [{**asdict(item), "says": SAYS[item.finding]} for item in self.extra],
            "extra_money_says": self._nothing_to_say(),
            "shadow": {name: asdict(item) for name, item in self.shadow.items()},
            "shadow_says": "Drawn and followed, but every customer was treated as today. "
            "No effect can be read from these counts.",
            "joined_unresolved_in_force": self.joined_unresolved_in_force,
            "joined_unresolved_shadow": self.joined_unresolved_shadow,
            "joined_unresolved_says": "Purchases with more than one draw. Which one counts is not "
            "decided. They are in no estimate, and leaving them out can shift it.",
            "overdue": self.overdue,
            "without_choice": self.without_choice,
            "given_up": self.given_up,
            "payment_missing": self.payment_missing,
            "paid_through_us": [asdict(item) for item in self.through_us],
            "paid_through_us_says": "Payments that came through our address or link. "
            "They might have come without us.",
            "known_orders_only": True,
        }


def extra_money(stored: Iterable[StoredAssignment]) -> tuple[ExtraMoney, ...]:
    """The only way from stored rows to an estimate. Nothing from the shadow gets through."""
    by_currency = defaultdict(list)
    for row in stored:
        if row.in_force and not row.joined_unresolved:
            by_currency[row.item.currency].append(row.item)
    return tuple(estimate(by_currency[currency]) for currency in sorted(by_currency))


def _joined(stored: Sequence[StoredAssignment], *, in_force: bool) -> dict[str, int]:
    seen = Counter(
        row.item.assignment.group
        for row in stored
        if row.joined_unresolved and row.in_force is in_force
    )
    return {group.value: seen[group] for group in Group}


async def measure_shop(session: AsyncSession, account_id: str, *, as_of: datetime) -> Measurement:
    stored = await load_assigned(session, account_id)
    shadow = [row for row in stored if not row.in_force]
    late = as_of - LATE
    credits = await session.scalars(
        select(RecoveryCredit)
        .join(Purchase, Purchase.id == RecoveryCredit.purchase_id)
        .where(Purchase.account_id == account_id)
    )
    without_choice = await session.scalar(
        select(func.count())
        .select_from(ExperimentAssignment)
        .where(
            ExperimentAssignment.account_id == account_id,
            ~exists().where(StrategyChoice.purchase_id == ExperimentAssignment.purchase_id),
        )
    )
    missing = {
        arm: number
        for arm, number in (
            await session.execute(
                select(ExperimentAssignment.arm, func.count())
                .join(Purchase, Purchase.id == ExperimentAssignment.purchase_id)
                .where(
                    ExperimentAssignment.account_id == account_id,
                    Purchase.status == PurchaseStatus.PAID.value,
                    ~exists().where(
                        PaymentAttempt.provider == Purchase.provider,
                        PaymentAttempt.provider_payment_id == Purchase.paid_provider_payment_id,
                    ),
                )
                .group_by(ExperimentAssignment.arm)
            )
        ).tuples()
    }
    given_up = await session.scalar(
        select(func.count())
        .select_from(ShadowJob)
        .join(RecoveryDecisionRecord, RecoveryDecisionRecord.id == ShadowJob.subject_id)
        .join(Purchase, Purchase.id == RecoveryDecisionRecord.purchase_id)
        .where(
            Purchase.account_id == account_id,
            ShadowJob.part == "after_decision",
            ShadowJob.done_at.is_(None),
            ShadowJob.tries >= MAXIMUM_TRIES,
        )
    )
    return Measurement(
        account_id=account_id,
        as_of=as_of,
        extra=extra_money(stored),
        shadow={
            group.value: count(row.item for row in shadow if row.item.assignment.group is group)
            for group in Group
        },
        joined_unresolved_in_force=_joined(stored, in_force=True),
        joined_unresolved_shadow=_joined(stored, in_force=False),
        overdue=sum(
            row.item.outcome is None and DEFAULT_RULE.ready_at(row.item.assignment) <= late
            for row in stored
        ),
        without_choice=int(without_choice or 0),
        given_up=int(given_up or 0),
        payment_missing={group.value: missing.get(group.value, 0) for group in Group},
        through_us=paid_through_us(
            RouteCredit(str(item.purchase_id), item.route, item.amount_minor, item.currency)
            for item in credits
        ),
    )
