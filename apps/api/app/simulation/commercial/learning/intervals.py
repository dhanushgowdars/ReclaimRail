"""Does the range for extra money contain the truth, and how often does it find nothing?

Prices are lognormal, so a few purchases carry much of the money. The chance to pay depends on
the price: by band, or without steps, so that it also changes inside the bands of the estimate.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from math import exp, log, pi, sqrt
from random import Random
from typing import Any, Final

from app.domain.experiments.assignment import ControlSettings, Group, assign
from app.domain.experiments.estimate import ExtraMoney, Finding, estimate
from app.domain.experiments.outcomes import AssignedPurchase, PurchaseMoney, Result, finish
from app.simulation.commercial.learning.worlds import KEPT, RETURNED, SECRET, START, money_of

# Median Rs 1,480 and a long tail. In paise.
LOG_MEAN: Final = 11.905
LOG_SPREAD: Final = 1.1
# How the chance to pay changes with the band of the price.
BY_PRICE: Final = ((100_000.0, 1.3), (1_000_000.0, 1.0), (float("inf"), 0.6))
# Looks at 1,300, 1,600, ... 4,000 purchases, so that each has enough controls.
LOOKS: Final = tuple(range(1300, 4001, 300))


@dataclass(frozen=True, slots=True)
class Period:
    """Purchases with one share of the control group: one generation."""

    purchases: int
    control_ppm: int
    alone: float
    contacted: float


@dataclass(frozen=True, slots=True)
class Scenario:
    what: str
    periods: tuple[Period, ...]
    # Payments whose state stays unknown, in the control group and among the contacted.
    unknown: tuple[float, float] = (0.0, 0.0)
    # Large purchases are paid more often, also inside a band: the price to this power.
    steep: float = 0.0

    @property
    def no_effect(self) -> bool:
        return all(item.alone == item.contacted for item in self.periods)


def _one(purchases: int, control: int, alone: float, contacted: float) -> tuple[Period, ...]:
    return (Period(purchases, control * 10_000, alone, contacted),)


SCENARIOS: Final[Mapping[str, Scenario]] = {
    "small_rise": Scenario(
        "1,000 purchases, 10% left alone, 8% to 12%", _one(1000, 10, 0.08, 0.12)
    ),
    "small_none": Scenario(
        "1,000 purchases, 10% left alone, no effect", _one(1000, 10, 0.08, 0.08)
    ),
    "rare_none": Scenario("the same, only 2% pay, no effect", _one(1000, 10, 0.02, 0.02)),
    "planned_10": Scenario(
        "4,190 purchases, 10% left alone, 8% to 12%", _one(4190, 10, 0.08, 0.12)
    ),
    "planned_50": Scenario(
        "1,760 purchases, 50% left alone, 8% to 12%", _one(1760, 50, 0.08, 0.12)
    ),
    "harm": Scenario("2,000 purchases, 25% left alone, 12% to 8%", _one(2000, 25, 0.12, 0.08)),
    "two_shares": Scenario(
        "no effect; the control share goes from 10% to 40% while more people pay anyway",
        (Period(1500, 100_000, 0.06, 0.06), Period(1500, 400_000, 0.16, 0.16)),
    ),
    "steep_none": Scenario(
        "1,000 purchases, 10% left alone, no effect; large purchases are paid more often",
        _one(1000, 10, 0.08, 0.08),
        steep=0.7,
    ),
    "steep_rise": Scenario(
        "2,000 purchases, 20% left alone, 8% to 12%; large purchases are paid more often",
        _one(2000, 20, 0.08, 0.12),
        steep=0.7,
    ),
    "unknown": Scenario(
        "8% to 12%, but the state of some payments stays unknown, more often after contact",
        _one(1000, 10, 0.08, 0.12),
        unknown=(0.05, 0.20),
    ),
}


def chance_of(scenario: Scenario, base: float, price: float) -> float:
    if scenario.steep:
        return min(base * exp(scenario.steep * (log(price) - LOG_MEAN)), 1.0)
    return base * next(factor for limit, factor in BY_PRICE if price < limit)


def truth(scenario: Scenario, *, steps: int = 40_000) -> tuple[float, float]:
    """True difference of the share that paid and kept, and of the money for each purchase."""
    everybody = sum(item.purchases for item in scenario.periods)
    share = money = 0.0
    if not scenario.no_effect:
        width = 16 / steps
        for number in range(steps):
            z = -8 + (number + 0.5) * width
            price = exp(LOG_MEAN + LOG_SPREAD * z)
            rise = sum(
                (chance_of(scenario, p.contacted, price) - chance_of(scenario, p.alone, price))
                * p.purchases
                for p in scenario.periods
            )
            part = rise / everybody * exp(-z * z / 2) / sqrt(2 * pi) * width
            share, money = share + part, money + part * price
    return share * (1 - RETURNED), money * KEPT


def purchases_of(scenario: Scenario, seed: str) -> tuple[AssignedPurchase, ...]:
    luck = Random(f"intervals/{seed}")
    items: list[AssignedPurchase] = []
    money: dict[str, PurchaseMoney] = {}
    for generation, period in enumerate(scenario.periods, start=1):
        settings = ControlSettings("shop", period.control_ppm, generation)
        for number in range(period.purchases):
            purchase = f"{seed}-{generation}-{number}"
            price = max(round(luck.lognormvariate(LOG_MEAN, LOG_SPREAD)), 1)
            assignment = assign(settings, purchase_id=purchase, secret=SECRET, now=START)
            contacted = assignment.group is Group.CONTACTED
            base = period.contacted if contacted else period.alone
            chance = chance_of(scenario, base, price)
            seen = money_of(purchase, price, luck.random() < chance, START, luck)
            if seen.captures and luck.random() < scenario.unknown[contacted]:
                seen = PurchaseMoney(purchase, price, "INR", state_known=False)
            money[purchase] = seen
            items.append(AssignedPurchase(assignment, price, "INR"))
    return finish(items, money, read_at=START + timedelta(days=8))


def _money(result: ExtraMoney) -> tuple[float, float, str]:
    assert result.money_per_purchase_minor is not None
    spread = result.money_per_purchase_minor
    return round(spread.whole.low, 2), round(spread.whole.high, 2), spread.finding.value


def by_resampling(
    items: Sequence[AssignedPurchase], seed: str, *, repeats: int = 400
) -> tuple[float, float]:
    """For comparison only: the usual percentile method, without bands, on the first generation."""
    luck = Random(f"resampling/{seed}")
    kept: dict[Group, list[int]] = {group: [] for group in Group}
    for item in items:
        if item.outcome is not None and item.assignment.generation == 1:
            kept[item.assignment.group].append(item.outcome.kept_minor)
    found = sorted(
        sum(luck.choices(kept[Group.CONTACTED], k=len(kept[Group.CONTACTED])))
        / len(kept[Group.CONTACTED])
        - sum(luck.choices(kept[Group.CONTROL], k=len(kept[Group.CONTROL])))
        / len(kept[Group.CONTROL])
        for _ in range(repeats)
    )
    cut = round(repeats * 0.025)
    return found[cut - 1], found[repeats - cut]


def repetition(name: str, seed: str) -> dict[str, Any]:
    """The raw result of one repetition. Whether it is right is judged later from this."""
    items = purchases_of(SCENARIOS[name], seed)
    found = estimate(items)
    unknown = sum(
        item.outcome is not None and item.outcome.result is Result.UNKNOWN for item in items
    )
    raw: dict[str, Any] = {"finding": found.finding.value, "unknown": unknown}
    if found.share is not None:
        raw["share"] = [
            round(found.share.whole.low, 6),
            round(found.share.whole.high, 6),
            found.share.finding.value,
        ]
        raw["money"] = list(_money(found))
        if name in {"small_rise", "small_none", "steep_none"}:
            raw["resampled"] = [round(value, 2) for value in by_resampling(items, seed)]
    return raw


def looks(seed: str) -> dict[str, bool]:
    """No effect, looked at ten times while 4,000 purchases arrive. Was it ever "found"?"""
    items = purchases_of(Scenario("looks", _one(4000, 10, 0.08, 0.08)), seed)

    def ever(confidence: float) -> bool:
        return any(
            estimate(items[:look], confidence=confidence).finding in {Finding.MORE, Finding.LESS}
            for look in LOOKS
        )

    return {"each_95": ever(0.95), "each_99_5": ever(1 - 0.05 / len(LOOKS))}
