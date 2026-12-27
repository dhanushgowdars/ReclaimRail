"""From finished outcomes to the probabilities of one list. One way for the product and studies."""

import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Final

from app.domain.experiments.estimate import amount_band
from app.domain.strategy.beliefs import Belief, Observation, beliefs
from app.domain.strategy.options import RecoveryOption
from app.domain.strategy.selection import has_enough, learned
from app.domain.strategy.value import Costs, times_best

TABLE_VERSION: Final = "value-table-v1"


@dataclass(frozen=True, slots=True)
class Learned:
    beliefs: dict[str, Belief]
    # How often each option was best among the draws. 0 for one with too few outcomes.
    wins: tuple[int, ...]
    enough: tuple[bool, ...]
    probabilities_ppm: tuple[int, ...]


def learn(
    observations: Iterable[Observation],
    options: Sequence[RecoveryOption],
    *,
    cause: str,
    amount_minor: int,
    costs: Costs,
    floor_ppm: int,
) -> Learned:
    keys = [option.key for option in options]
    table = beliefs(observations, options=keys, cause=cause, band=amount_band(amount_minor))
    enough = has_enough(options, table)
    taking_part = [option for option, known in zip(options, enough, strict=True) if known]
    # The draws follow from the table, so the same table always gives the same probabilities.
    seed = json.dumps(
        [TABLE_VERSION, amount_minor, [[k, table[k].alpha, table[k].beta] for k in keys]]
    )
    counted = times_best(taking_part, table, amount_minor=amount_minor, costs=costs, seed=seed)
    by_option = dict(zip(taking_part, counted, strict=True))
    wins = tuple(by_option.get(option, 0) for option in options)
    return Learned(table, wins, tuple(enough), learned(wins, enough, floor_ppm=floor_ppm))
