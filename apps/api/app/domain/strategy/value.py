"""Expected value of an option: chance of payment times the amount, less what the option costs.

NOT CALIBRATED. It orders options. It is no forecast and never shown as money that was earned.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from random import Random
from typing import Final

from app.domain.experiments.draws import ONE
from app.domain.strategy.beliefs import Belief
from app.domain.strategy.options import RecoveryOption, Route

DRAWS: Final = 2_000
STATUS: Final = "NOT_CALIBRATED"


@dataclass(frozen=True, slots=True)
class Costs:
    """All in minor units. The caller sets them; none is known from a real shop."""

    fee_ppm: int = 0
    message_minor: int = 0
    # Expected, not certain: minutes of people and complaints caused by one contact.
    person_minor: int = 0
    complaint_minor: int = 0

    def __post_init__(self) -> None:
        if (
            not 0 <= self.fee_ppm < ONE
            or min(self.message_minor, self.person_minor, self.complaint_minor) < 0
        ):
            raise ValueError("Costs are not negative and the fee is below the price")

    def of(self, option: RecoveryOption) -> int:
        if option.route is Route.NO_CONTACT:
            return 0
        return self.message_minor + self.person_minor + self.complaint_minor


def value_minor(chance: float, option: RecoveryOption, amount_minor: int, costs: Costs) -> float:
    return chance * amount_minor * (ONE - costs.fee_ppm) / ONE - costs.of(option)


def times_best(
    options: Sequence[RecoveryOption],
    beliefs: Mapping[str, Belief],
    *,
    amount_minor: int,
    costs: Costs,
    seed: str,
    draws: int = DRAWS,
) -> tuple[int, ...]:
    """In how many draws each option had the highest value. They add up to `draws`."""
    if not options or draws < 1 or amount_minor <= 0:
        raise ValueError("Options, an amount and at least one draw are needed")
    chance = Random(seed)
    wins = [0] * len(options)
    known = [(beliefs[option.key], option) for option in options]
    for _ in range(draws):
        values = [
            value_minor(chance.betavariate(item.alpha, item.beta), option, amount_minor, costs)
            for item, option in known
        ]
        wins[values.index(max(values))] += 1
    return tuple(wins)
