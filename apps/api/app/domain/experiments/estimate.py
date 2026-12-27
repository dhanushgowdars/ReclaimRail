"""Extra money: how much more was paid than by customers who were left alone.

Everybody who was assigned counts in the group that was drawn, whatever happened afterwards. The
answer is always a range, with the size of both groups and the smallest rise that this many
purchases could show. A range that contains zero says "not known", never "no effect".

The range holds for one planned look. Looking every day and stopping at the first good one finds
an effect far too often where there is none: plan the looks and give each a part of the doubt.
"""

from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from app.domain.experiments.assignment import Group
from app.domain.experiments.outcomes import AssignedPurchase, Outcome, Result
from app.domain.experiments.ranges import Part, Range, Size, difference, smallest_visible_rise

MIN_FINISHED: Final = 100
# With fewer in either group a band of amounts is not looked at on its own.
MIN_IN_PART: Final = 20
_BANDS: Final = ((100_000, "below_1000"), (1_000_000, "1000_to_9999"))


def amount_band(price_minor: int) -> str:
    """The same bands as the simulation. For currencies with 100 minor units."""
    return next((name for limit, name in _BANDS if price_minor < limit), "10000_or_more")


class Finding(StrEnum):
    NO_CONTROL_GROUP = "no_control_group"
    NOT_ENOUGH = "not_enough_to_estimate"
    # The range contains zero. This is not proof that there is no effect.
    NOT_KNOWN = "difference_not_known"
    MORE = "more_than_left_alone"
    LESS = "less_than_left_alone"


@dataclass(frozen=True, slots=True)
class GroupCount:
    assigned: int
    waiting: int
    paid: int
    returned: int
    not_paid: int
    unknown: int

    @property
    def finished(self) -> int:
        """With a known result. Unknown ones are shown apart."""
        return self.paid + self.returned + self.not_paid


@dataclass(frozen=True, slots=True)
class Spread:
    """`whole` holds for whatever the unknown purchases were. Only it supports a finding."""

    whole: Range
    unknown_not_paid: Range
    unknown_paid: Range
    finding: Finding


@dataclass(frozen=True, slots=True)
class ExtraMoney:
    finding: Finding
    control: GroupCount
    contacted: GroupCount
    confidence: float
    currency: str | None = None
    # Difference of the shares that paid, from -1 to 1.
    share: Spread | None = None
    # Kept money for each purchase, in minor units.
    money_per_purchase_minor: Spread | None = None
    # For all finished contacted purchases together. With several control shares this is not the
    # number above times their count, because the shares contain different purchases.
    money_minor: Range | None = None
    smallest_visible_rise: float | None = None
    # Purchases of generations that had too few in one of the groups.
    left_out: int = 0


def count(purchases: Iterable[AssignedPurchase]) -> GroupCount:
    seen = Counter(item.outcome.result if item.outcome else None for item in purchases)
    return GroupCount(
        assigned=seen.total(),
        waiting=seen[None],
        paid=seen[Result.PAID],
        returned=seen[Result.RETURNED],
        not_paid=seen[Result.NOT_PAID],
        unknown=seen[Result.UNKNOWN],
    )


Pair = tuple[list[tuple[int, Outcome]], list[tuple[int, Outcome]]]


def _parts(purchases: Sequence[AssignedPurchase]) -> tuple[list[Pair], int]:
    """Control and contacted, for each generation and band. Inside one, the chance is the same."""
    generations: dict[int, dict[str, Pair]] = defaultdict(lambda: defaultdict(lambda: ([], [])))
    chances: dict[int, set[int]] = defaultdict(set)
    for item in purchases:
        if item.outcome is not None:
            assignment = item.assignment
            chances[assignment.generation].add(assignment.control_ppm)
            pair = generations[assignment.generation][amount_band(item.price_minor)]
            pair[assignment.group is Group.CONTACTED].append((item.price_minor, item.outcome))
    if any(len(items) > 1 for items in chances.values()):
        raise ValueError("One generation has two different shares")

    def large(pair: Pair) -> bool:
        return min(map(len, pair)) >= MIN_IN_PART

    parts: list[Pair] = []
    left_out = 0
    for bands in generations.values():
        together: Pair = ([], [])
        for pair in bands.values():
            together[0].extend(pair[0])
            together[1].extend(pair[1])
        if all(map(large, bands.values())):
            parts.extend(bands.values())
        elif large(together):
            parts.append(together)
        else:
            left_out += len(together[0]) + len(together[1])
    return parts, left_out


def _spread(
    pairs: Sequence[Pair], *, money: bool, confidence: float, by_contacted: bool = False
) -> Spread:
    """`by_contacted`: each part counts by its contacted purchases, for the total of the money."""

    def kept(group: Sequence[tuple[int, Outcome]], unknown_paid: bool) -> list[tuple[int, int]]:
        return [
            (
                price,
                price * unknown_paid if outcome.result is Result.UNKNOWN else outcome.kept_minor,
            )
            for price, outcome in group
        ]

    def between(contacted_paid: bool, control_paid: bool) -> Range:
        sides: tuple[list[Part], list[Part]] = ([], [])
        for control, contacted in pairs:
            groups = (kept(contacted, contacted_paid), kept(control, control_paid))
            together = [*groups[0], *groups[1]]
            unit = 1.0
            if money:
                # Of all prices, and of the payments. The larger one, so that the range stays wide
                # enough whether large purchases are paid more or less often than small ones.
                paid = sum(amount for _, amount in together)
                unit = max(
                    sum(price * price for price, _ in together) / sum(p for p, _ in together),
                    sum(price * amount for price, amount in together) / paid if paid else 0.0,
                )
            weight = len(contacted) if by_contacted else len(together)
            for side, group in zip(sides, groups, strict=True):
                total = sum(amount if money else amount > 0 for _, amount in group)
                side.append(Part(weight, len(group), total, unit))
        found = difference(*sides, confidence=confidence)
        size = 1 if by_contacted else sum(part.weight for part in sides[0])
        return Range(found.low / size, found.middle / size, found.high / size)

    worst, best = between(False, True), between(True, False)
    not_paid, paid = between(False, False), between(True, True)
    # With no unknown purchase all four are the same.
    whole = Range(worst.low, (worst.middle + best.middle) / 2, best.high)
    finding = Finding.MORE if whole.low > 0 else Finding.LESS if whole.high < 0 else None
    return Spread(whole, not_paid, paid, finding or Finding.NOT_KNOWN)


def _sizes(pairs: Sequence[Pair]) -> list[Size]:
    """The base is lifted a little: when nobody in a small group paid, that proves no 0%."""
    known = [
        [[o.success for _, o in group if o.result is not Result.UNKNOWN] for group in pair]
        for pair in pairs
    ]
    alone = [paid for control, _ in known for paid in control]
    base, seen = (sum(alone) + 2) / (len(alone) + 4), sum(alone) / len(alone)
    return [
        Size(
            weight=len(control) + len(contacted),
            control=len(control),
            contacted=len(contacted),
            base=min(sum(control) / len(control) * base / seen, 0.999) if seen else base,
        )
        for control, contacted in known
        if control and contacted
    ]


def estimate(purchases: Iterable[AssignedPurchase], *, confidence: float = 0.95) -> ExtraMoney:
    """For one shop. `finding` is about the share that paid; the money has its own."""
    items = tuple(purchases)
    ids = {item.assignment.purchase_id for item in items}
    if len(ids) != len(items):
        raise ValueError("A purchase counts once")
    if len({item.assignment.shop_id for item in items}) > 1:
        raise ValueError("Shops are not added together")
    if len({item.currency for item in items}) > 1:
        raise ValueError("Currencies are not added together")
    groups = {
        group: count(item for item in items if item.assignment.group is group) for group in Group
    }
    control, contacted = groups[Group.CONTROL], groups[Group.CONTACTED]
    currency = items[0].currency if items else None

    def only_counts(finding: Finding, left_out: int = 0) -> ExtraMoney:
        return ExtraMoney(
            finding, control, contacted, confidence, currency=currency, left_out=left_out
        )

    if not control.assigned:
        return only_counts(Finding.NO_CONTROL_GROUP)
    parts, left_out = _parts(items)
    used = [
        sum(outcome.result is not Result.UNKNOWN for pair in parts for _, outcome in pair[side])
        for side in (0, 1)
    ]
    if min(used) < MIN_FINISHED:
        return only_counts(Finding.NOT_ENOUGH, left_out)
    share = _spread(parts, money=False, confidence=confidence)
    money = _spread(parts, money=True, confidence=confidence)
    sizes = _sizes(parts)
    return ExtraMoney(
        finding=share.finding,
        control=control,
        contacted=contacted,
        confidence=confidence,
        currency=currency,
        share=share,
        money_per_purchase_minor=money,
        money_minor=_spread(parts, money=True, confidence=confidence, by_contacted=True).whole,
        smallest_visible_rise=smallest_visible_rise(sizes, confidence=confidence)
        if sizes
        else None,
        left_out=left_out,
    )
