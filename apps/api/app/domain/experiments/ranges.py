"""Ranges for a difference between two groups, also when one group is small.

Shares: Wilson limits for each group, summed over the parts, joined with Newcombe's method.
Money: the same with every amount measured against the size-weighted mean price of its part. With
one price for all it is exactly the range for shares. Usual resampling is too sure of itself here:
a small control group often holds no large payment, so its average and its spread are both too
low. `MEASUREMENT-PLAN.md` asks for a range and names no method.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from math import sqrt
from statistics import NormalDist


@dataclass(frozen=True, slots=True)
class Range:
    low: float
    middle: float
    high: float


@dataclass(frozen=True, slots=True)
class Part:
    """One group inside one part of the purchases, for example one band of amounts."""

    # The share of all purchases of both groups that belong to this part.
    weight: float
    size: int
    # The sum of what was measured: payments, or kept money.
    total: float
    # 1 for payments. For money: the size-weighted mean of what one payment brings.
    unit: float = 1.0


def z_value(confidence: float) -> float:
    if not 0.5 <= confidence < 1:
        raise ValueError("The confidence is at least one half and below one")
    return NormalDist().inv_cdf(0.5 + confidence / 2)


def wilson(share: float, size: int, z: float) -> tuple[float, float]:
    below = 1 + z * z / size
    middle = (share + z * z / (2 * size)) / below
    half = z / below * sqrt(max(share * (1 - share), 0) / size + z * z / (4 * size * size))
    return middle - half, middle + half


def _limits(parts: Sequence[Part], z: float) -> tuple[float, float, float]:
    """Low, middle and high of one group over all its parts."""
    spreads = []
    for part in parts:
        # Kept money can lie above `unit` for each purchase when a group is small.
        near = (min(part.total / part.unit, part.size) + 2) / (part.size + 4)
        spreads.append(part.weight * part.unit * sqrt(near * (1 - near) / part.size))
    # Parts err independently, so the limits of each must be narrower than those of the sum.
    z *= sqrt(sum(item * item for item in spreads)) / sum(spreads)
    low = middle = high = 0.0
    for part in parts:
        share = part.total / part.unit / part.size
        bottom, top = wilson(share, part.size, z)
        scale = part.weight * part.unit
        low, middle, high = low + scale * bottom, middle + scale * share, high + scale * top
    return low, middle, high


def difference(first: Sequence[Part], second: Sequence[Part], *, confidence: float) -> Range:
    """`first` minus `second`."""
    z = z_value(confidence)
    low_1, middle_1, high_1 = _limits(first, z)
    low_2, middle_2, high_2 = _limits(second, z)
    middle = middle_1 - middle_2
    return Range(
        middle - sqrt((middle_1 - low_1) ** 2 + (high_2 - middle_2) ** 2),
        middle,
        middle + sqrt((high_1 - middle_1) ** 2 + (middle_2 - low_2) ** 2),
    )


@dataclass(frozen=True, slots=True)
class Size:
    """One part of a comparison: its weight, both groups, and the share that pays anyway."""

    weight: float
    control: int
    contacted: int
    base: float


def smallest_visible_rise(
    parts: Sequence[Size], *, confidence: float = 0.95, power: float = 0.8
) -> float | None:
    """The smallest rise, the same in every part, that would show with this chance.

    None: not even a rise to everybody would show. An approximation for planning.
    """
    if not parts or not 0.5 <= power < 1 or any(not 0 <= part.base < 1 for part in parts):
        raise ValueError("Parts with a share below one and a power are needed")
    needed = z_value(confidence) + NormalDist().inv_cdf(power)
    everything = sum(part.weight for part in parts)

    def visible(rise: float) -> bool:
        shown = spread = 0.0
        for part in parts:
            after, weight = min(part.base + rise, 1.0), part.weight / everything
            shown += weight * (after - part.base)
            before = part.base * (1 - part.base) / part.control
            spread += weight**2 * (before + after * (1 - after) / part.contacted)
        return shown >= needed * sqrt(spread)

    low, high = 0.0, 1 - min(part.base for part in parts)
    if not visible(high):
        return None
    for _ in range(60):
        middle = (low + high) / 2
        low, high = (low, middle) if visible(middle) else (middle, high)
    return high


def purchases_needed(
    base: float,
    after: float,
    *,
    control_share: float,
    confidence: float = 0.95,
    power: float = 0.8,
) -> tuple[float, float]:
    """Control and contacted purchases needed to see `base` become `after`. Not rounded."""
    if not (0 < base < 1 and 0 < after < 1 and base != after and 0 < control_share < 1):
        raise ValueError("Two different shares and a control group are needed")
    needed = z_value(confidence) + NormalDist().inv_cdf(power)
    ratio = (1 - control_share) / control_share
    control = needed**2 * (base * (1 - base) + after * (1 - after) / ratio) / (after - base) ** 2
    return control, control * ratio
