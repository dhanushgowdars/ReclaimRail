"""How a shop chooses: by the fixed rule, exploring, or by what was learned.

A shop starts with the fixed rule and never leaves it by itself. Exploring and learning need the
owner's recorded decision and enough finished outcomes. If either is missing the fixed rule
decides, and the reason is stored with the choice.
"""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Final

from app.domain.experiments.assignment import aware
from app.domain.experiments.draws import ONE
from app.domain.strategy.options import MAX_OPTIONS

MIN_OUTCOMES: Final = 100
FLOOR_PPM: Final = 50_000


class LearningState(StrEnum):
    FIXED = "fixed"
    EXPLORING = "exploring"
    LEARNED = "learned"


class WhyFixed(StrEnum):
    SET_BY_SHOP = "set_by_shop"
    NOT_AUTHORIZED = "not_authorized_by_owner"
    TOO_FEW_OUTCOMES = "too_few_finished_outcomes"


@dataclass(frozen=True, slots=True)
class Authorization:
    """The owner's yes to one state of one shop. A yes to exploring is none to `learned`."""

    shop_id: str
    state: LearningState
    given_by: str
    given_at: datetime

    def __post_init__(self) -> None:
        aware(self.given_at, "The authorization")
        if not self.shop_id or not self.given_by:
            raise ValueError("An authorization names the shop and the person")


@dataclass(frozen=True, slots=True)
class LearningSettings:
    shop_id: str
    state: LearningState = LearningState.FIXED
    authorization: Authorization | None = None
    floor_ppm: int = FLOOR_PPM

    def __post_init__(self) -> None:
        if not self.shop_id:
            raise ValueError("The settings belong to a shop")
        if type(self.floor_ppm) is not int or not 0 < self.floor_ppm * MAX_OPTIONS < ONE:
            raise ValueError("The floor of all options together must stay above 0 and below 1")


@dataclass(frozen=True, slots=True)
class Effective:
    state: LearningState
    why_fixed: WhyFixed | None = None


def effective_state(
    settings: LearningSettings, *, finished_outcomes: int, now: datetime
) -> Effective:
    """`finished_outcomes` are contacted purchases with a known result after the waiting time."""
    if settings.state is LearningState.FIXED:
        return Effective(LearningState.FIXED, WhyFixed.SET_BY_SHOP)
    given = settings.authorization
    if (
        given is None
        or given.shop_id != settings.shop_id
        or given.state is not settings.state
        or given.given_at > now
    ):
        return Effective(LearningState.FIXED, WhyFixed.NOT_AUTHORIZED)
    if finished_outcomes < MIN_OUTCOMES:
        return Effective(LearningState.FIXED, WhyFixed.TOO_FEW_OUTCOMES)
    return Effective(settings.state)
