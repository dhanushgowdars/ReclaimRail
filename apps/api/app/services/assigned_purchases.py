"""The stored control group, read back as the types of `domain/experiments/`.

A purchase can turn out to be several orders. Everything paid on any of them counts for it. When
two or more of them were drawn, nobody has decided yet which draw counts (contracts, section 37).
Such purchases are marked here, keep all their rows, and enter no estimate and no learning.
"""

from collections import Counter, defaultdict
from collections.abc import Collection, Iterable, Iterator
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.intelligence import ExperimentAssignment, PurchaseOutcome
from app.db.models.purchase import Purchase
from app.domain.experiments.assignment import Assignment, Group
from app.domain.experiments.outcomes import AssignedPurchase, Outcome, Result

# PostgreSQL takes at most 32,767 values in one statement.
CHUNK = 5_000


@dataclass(frozen=True, slots=True)
class PurchaseGroup:
    """One purchase with every order that was joined to it, also when the join is not finished."""

    root: Purchase
    members: tuple[Purchase, ...]

    @property
    def ids(self) -> frozenset[UUID]:
        return frozenset(item.id for item in self.members)


@dataclass(frozen=True, slots=True)
class StoredAssignment:
    item: AssignedPurchase
    in_force: bool
    # Another draw exists for the same purchase. Not usable until there is an approved rule.
    joined_unresolved: bool


def chunks(ids: Collection[UUID]) -> Iterator[list[UUID]]:
    ordered = sorted(ids)
    for start in range(0, len(ordered), CHUNK):
        yield ordered[start : start + CHUNK]


async def purchase_groups(
    session: AsyncSession, purchase_ids: Collection[UUID]
) -> dict[UUID, PurchaseGroup]:
    """For each purchase the whole group it belongs to, however the joins are chained."""
    found: dict[UUID, Purchase] = {}
    asked: set[UUID] = set()
    wanted = set(purchase_ids)
    while wanted:
        near: set[UUID] = set()
        for part in chunks(wanted):
            for row in await session.scalars(
                select(Purchase).where(
                    or_(Purchase.id.in_(part), Purchase.joined_into_id.in_(part))
                )
            ):
                found[row.id] = row
                near |= {row.id} | ({row.joined_into_id} if row.joined_into_id else set())
        asked |= wanted
        wanted = near - asked

    def root_of(row: Purchase) -> Purchase:
        while row.joined_into_id is not None:
            row = found[row.joined_into_id]
        return row

    members: dict[UUID, list[Purchase]] = defaultdict(list)
    for row in found.values():
        members[root_of(row).id].append(row)
    whole = {
        root: PurchaseGroup(found[root], tuple(sorted(rows, key=lambda row: row.id)))
        for root, rows in members.items()
    }
    return {
        purchase_id: whole[root_of(found[purchase_id]).id]
        for purchase_id in purchase_ids
        if purchase_id in found
    }


def assignment_of(row: ExperimentAssignment) -> Assignment:
    return Assignment(
        purchase_id=str(row.purchase_id),
        shop_id=row.account_id,
        generation=row.generation,
        group=Group(row.arm),
        control_ppm=row.control_ppm,
        draw=row.draw,
        assigned_at=row.assigned_at,
    )


def outcome_from(row: PurchaseOutcome) -> Outcome:
    return Outcome(
        purchase_id=str(row.purchase_id),
        result=Result(row.result),
        kept_minor=row.kept_minor,
        price_minor=row.price_minor,
        currency=row.currency,
        read_at=row.read_at,
        version=row.version,
    )


async def newest_outcomes(
    session: AsyncSession, purchase_ids: Collection[UUID]
) -> dict[UUID, Outcome]:
    found = {}
    for part in chunks(purchase_ids):
        for row in await session.scalars(
            select(PurchaseOutcome)
            .where(PurchaseOutcome.purchase_id.in_(part))
            .order_by(PurchaseOutcome.purchase_id, PurchaseOutcome.version.desc())
            .distinct(PurchaseOutcome.purchase_id)
        ):
            found[row.purchase_id] = outcome_from(row)
    return found


def assigned_purchase(row: ExperimentAssignment, outcome: Outcome | None) -> AssignedPurchase:
    return AssignedPurchase(assignment_of(row), row.price_minor, row.currency, outcome)


async def draws_by_root(session: AsyncSession, groups: Iterable[PurchaseGroup]) -> Counter[UUID]:
    """How many draws the orders of each purchase have, those in the shadow included."""
    root_of = {member: group.root.id for group in groups for member in group.ids}
    draws: Counter[UUID] = Counter()
    for part in chunks(root_of):
        draws.update(
            root_of[purchase_id]
            for purchase_id in await session.scalars(
                select(ExperimentAssignment.purchase_id).where(
                    ExperimentAssignment.purchase_id.in_(part)
                )
            )
        )
    return draws


async def load_assigned(
    session: AsyncSession, account_id: str, *, only_in_force: bool = False
) -> tuple[StoredAssignment, ...]:
    """Every purchase of a shop that was drawn, with its newest outcome or none. Nothing is left
    out in silence: a purchase that waits or is not usable is in the answer and says so."""
    rows = (
        await session.scalars(
            select(ExperimentAssignment)
            .where(
                ExperimentAssignment.account_id == account_id,
                *([ExperimentAssignment.in_force.is_(True)] if only_in_force else []),
            )
            .order_by(ExperimentAssignment.assigned_at, ExperimentAssignment.id)
        )
    ).all()
    ids = {row.purchase_id for row in rows}
    groups = await purchase_groups(session, ids)
    draws = await draws_by_root(session, groups.values())
    outcomes = await newest_outcomes(session, ids)
    return tuple(
        StoredAssignment(
            item=assigned_purchase(row, outcomes.get(row.purchase_id)),
            in_force=row.in_force,
            # A purchase that does not exist any more has no other order.
            joined_unresolved=row.purchase_id in groups
            and draws[groups[row.purchase_id].root.id] > 1,
        )
        for row in rows
    )
