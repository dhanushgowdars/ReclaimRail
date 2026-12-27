"""Draw one option from exactly the probabilities that are stored.

Whole parts per million, so they add up to one without rounding. The draw belongs to the purchase:
a repeat gives the same option. After the draw the policy looks again. If it refuses, nothing new
is drawn, and the purchase still counts for this option.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from app.domain.experiments.assignment import aware
from app.domain.experiments.draws import ONE, draw_below
from app.domain.strategy.beliefs import Belief
from app.domain.strategy.options import MAX_OPTIONS, RecoveryOption
from app.domain.strategy.states import LearningState


def _shared(total: int, wins: Sequence[int]) -> list[int]:
    """`total` divided like `wins`. What rounding leaves goes to the largest remainders."""
    everything = sum(wins)
    parts = [total * item // everything for item in wins]
    rest = [(-(total * item % everything), number) for number, item in enumerate(wins)]
    for _, number in sorted(rest)[: total - sum(parts)]:
        parts[number] += 1
    return parts


def exploring(count: int, *, floor_ppm: int, favourite: int = 0) -> tuple[int, ...]:
    """`floor_ppm` for every option and the rest for one of them."""
    _check(count, floor_ppm)
    return tuple(
        ONE - (count - 1) * floor_ppm if number == favourite else floor_ppm
        for number in range(count)
    )


def learned(wins: Sequence[int], enough: Sequence[bool], *, floor_ppm: int) -> tuple[int, ...]:
    """The first option is the fixed rule. One with too few outcomes keeps exactly the floor.

    `wins` are worked out among the others only, so an option without enough has none.
    """
    _check(len(wins), floor_ppm)
    if len(enough) != len(wins) or min(wins) < 0 or not sum(wins):
        raise ValueError("Every option needs its number of wins")
    if any(
        won and not (known or not number)
        for number, (won, known) in enumerate(zip(wins, enough, strict=True))
    ):
        raise ValueError("An option with too few outcomes cannot win")
    extra = _shared(ONE - len(wins) * floor_ppm, wins)
    return tuple(floor_ppm + item for item in extra)


def _check(count: int, floor_ppm: int) -> None:
    if not 1 <= count <= MAX_OPTIONS or floor_ppm <= 0 or count * floor_ppm >= ONE:
        raise ValueError("The list or the floor is outside its limits")


@dataclass(frozen=True, slots=True)
class Choice:
    """To be stored before anything is done with it."""

    purchase_id: str
    state: LearningState
    options: tuple[RecoveryOption, ...]
    probabilities_ppm: tuple[int, ...]
    draw: int
    drawn: RecoveryOption
    chosen_at: datetime

    def __post_init__(self) -> None:
        aware(self.chosen_at, "The choice")
        if not 1 <= len(self.options) <= MAX_OPTIONS or len(set(self.options)) != len(self.options):
            raise ValueError("A choice has one to four different options")
        if len(self.probabilities_ppm) != len(self.options) or min(self.probabilities_ppm) < 0:
            raise ValueError("Every option has a probability")
        if sum(self.probabilities_ppm) != ONE:
            raise ValueError("The probabilities do not add up to one")
        if self.drawn != at(self.options, self.probabilities_ppm, self.draw):
            raise ValueError("The option does not follow from the draw")

    @property
    def drawn_ppm(self) -> int:
        return self.probabilities_ppm[self.options.index(self.drawn)]

    def by_key(self) -> dict[str, int]:
        return {
            option.key: chance
            for option, chance in zip(self.options, self.probabilities_ppm, strict=True)
        }


def at(
    options: Sequence[RecoveryOption], probabilities_ppm: Sequence[int], draw: int
) -> RecoveryOption:
    if not 0 <= draw < ONE:
        raise ValueError("The draw is outside its limits")
    for option, chance in zip(options, probabilities_ppm, strict=True):
        if draw < chance:
            return option
        draw -= chance
    raise ValueError("The probabilities do not add up to one")


def choose(
    options: Sequence[RecoveryOption],
    probabilities_ppm: Sequence[int],
    *,
    shop_id: str,
    purchase_id: str,
    state: LearningState,
    secret: str,
    now: datetime,
) -> Choice:
    draw = draw_below(ONE, secret=secret, purpose="recovery-option", names=(shop_id, purchase_id))
    return Choice(
        purchase_id=purchase_id,
        state=state,
        options=tuple(options),
        probabilities_ppm=tuple(probabilities_ppm),
        draw=draw,
        drawn=at(options, probabilities_ppm, draw),
        chosen_at=now,
    )


def has_enough(options: Sequence[RecoveryOption], beliefs: Mapping[str, Belief]) -> list[bool]:
    """The fixed rule always takes part."""
    return [not number or beliefs[option.key].enough for number, option in enumerate(options)]
