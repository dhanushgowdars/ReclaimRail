"""What finished outcomes say about each option: a Beta distribution of "paid in time".

Three levels: cause and band of amounts, class of causes, whole shop. A level starts from what the
other purchases of the level above say, worth at most 30 purchases, so a purchase never counts
twice. Everything is worked out again from all rows each time.

Two things keep the comparison fair. Only purchases for which chance could have picked every
option that is compared now are used. And a purchase counts by the inverse of its stored
probability, because options are not chosen equally often in all groups, amounts and weeks. When
all were equally likely this is plain counting.

NOT CALIBRATED: no real customer has confirmed any of these chances.
"""

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from app.domain.experiments.draws import ONE
from app.domain.strategy.options import class_of

BORROWED: Final = 30
MIN_OF_OPTION: Final = 30


@dataclass(frozen=True, slots=True)
class Observation:
    """One finished choice. It counts for what was drawn, also when nothing was carried out."""

    purchase_id: str
    cause: str
    band: str
    # Every option of the list with its stored probability.
    probabilities_ppm: Mapping[str, int]
    drawn: str
    # None: unknown at the provider.
    success: bool | None
    # The chance that the table decided and not the strategist: 1, or one half after the coin.
    table_ppm: int = ONE
    # The coin gave it to the strategist. Its reasons are not in our groups, so the row is skipped.
    by_strategist: bool = False

    def __post_init__(self) -> None:
        if sum(self.probabilities_ppm.values()) != ONE or not self.probabilities_ppm.get(
            self.drawn
        ):
            raise ValueError("The drawn option had no probability, or they do not add up to one")
        if not 0 < self.table_ppm <= ONE or (self.by_strategist and self.table_ppm == ONE):
            raise ValueError("The chance of the table does not fit")


@dataclass(frozen=True, slots=True)
class Belief:
    alpha: float
    beta: float
    # Finished outcomes of this option in the shop, and those in the same group.
    outcomes: int
    outcomes_in_group: int
    unknown: int

    @property
    def mean(self) -> float:
        return self.alpha / (self.alpha + self.beta)

    @property
    def enough(self) -> bool:
        return self.outcomes >= MIN_OF_OPTION


Counts = tuple[float, float]


def _weighted(rows: Sequence[Observation], key: str) -> Counts:
    """The share in the whole mix of purchases, with as many purchases as it is really worth."""
    drawn = [
        (ONE / row.probabilities_ppm[key] * ONE / row.table_ppm, row.success)
        for row in rows
        if row.drawn == key
    ]
    if not drawn:
        return 0.0, 0.0
    total = sum(weight for weight, _ in drawn)
    worth = total**2 / sum(weight**2 for weight, _ in drawn)
    share = sum(weight for weight, success in drawn if success) / total
    return worth * share, worth * (1 - share)


def _on_top(start: Counts, seen: Counts) -> Counts:
    """`start` counts for at most `BORROWED` purchases."""
    weight = min(1.0, BORROWED / sum(start))
    return start[0] * weight + seen[0], start[1] * weight + seen[1]


def beliefs(
    observations: Iterable[Observation], *, options: Sequence[str], cause: str, band: str
) -> dict[str, Belief]:
    """One belief for each option of this list, for a purchase of this cause and band."""
    rows = tuple(observations)
    if len({row.purchase_id for row in rows}) != len(rows):
        raise ValueError("A purchase counts once, with its newest outcome")
    fair = [
        row
        for row in rows
        if not row.by_strategist and all(row.probabilities_ppm.get(option) for option in options)
    ]
    known = [row for row in fair if row.success is not None]
    unknown = Counter(row.drawn for row in fair if row.success is None)
    kind = class_of(cause)
    elsewhere, same_class, group = [], [], []
    for row in known:
        if class_of(row.cause) is not kind:
            elsewhere.append(row)
        elif (row.cause, row.band) != (cause, band):
            same_class.append(row)
        else:
            group.append(row)
    found = {}
    for key in options:
        shop = _on_top((1.0, 1.0), _weighted(elsewhere, key))
        alpha, beta = _on_top(_on_top(shop, _weighted(same_class, key)), _weighted(group, key))
        found[key] = Belief(
            alpha=alpha,
            beta=beta,
            outcomes=sum(row.drawn == key for row in known),
            outcomes_in_group=sum(row.drawn == key for row in group),
            unknown=unknown[key],
        )
    return found
