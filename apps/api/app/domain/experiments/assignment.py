"""Who is left alone, so that we can see what would have been paid without us.

Drawn once for each purchase that qualifies for recovery, before any option is chosen, and stored
with its probability. The control group is a setting of each shop and off at the start.
"""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Final

from app.domain.experiments.draws import ONE, draw_below

MAX_CONTROL_PPM: Final = 500_000
PROPOSED_CONTROL_PPM: Final = 100_000


class Group(StrEnum):
    CONTROL = "control"
    CONTACTED = "contacted"


def aware(moment: datetime, name: str) -> datetime:
    if moment.utcoffset() is None:
        raise ValueError(f"{name} needs a time zone")
    return moment


@dataclass(frozen=True, slots=True)
class ControlSettings:
    """`generation` grows with every change of the share: a new share is a new calculation."""

    shop_id: str
    control_ppm: int = 0
    generation: int = 1

    def __post_init__(self) -> None:
        if not self.shop_id:
            raise ValueError("A control group belongs to a shop")
        if type(self.control_ppm) is not int or not 0 <= self.control_ppm <= MAX_CONTROL_PPM:
            raise ValueError("Between 0 and 50% of the purchases can be left alone")
        if self.generation < 1:
            raise ValueError("Generations are counted from 1")


@dataclass(frozen=True, slots=True)
class Assignment:
    purchase_id: str
    shop_id: str
    generation: int
    group: Group
    # The chance of the control group, whichever group was drawn. Never worked out again later.
    control_ppm: int
    draw: int
    assigned_at: datetime

    def __post_init__(self) -> None:
        aware(self.assigned_at, "The assignment")
        if not 0 <= self.control_ppm <= MAX_CONTROL_PPM or not 0 <= self.draw < ONE:
            raise ValueError("The probability or the draw is outside its limits")
        if (self.group is Group.CONTROL) != (self.draw < self.control_ppm):
            raise ValueError("The group does not follow from the draw")

    @property
    def group_ppm(self) -> int:
        """The chance of the group that was drawn."""
        return self.control_ppm if self.group is Group.CONTROL else ONE - self.control_ppm


def assign(
    settings: ControlSettings, *, purchase_id: str, secret: str, now: datetime
) -> Assignment:
    """The caller stores the first answer for a purchase and never asks again."""
    draw = draw_below(
        ONE,
        secret=secret,
        purpose="control-group",
        names=(settings.shop_id, str(settings.generation), purchase_id),
    )
    return Assignment(
        purchase_id=purchase_id,
        shop_id=settings.shop_id,
        generation=settings.generation,
        group=Group.CONTROL if draw < settings.control_ppm else Group.CONTACTED,
        control_ppm=settings.control_ppm,
        draw=draw,
        assigned_at=now,
    )
