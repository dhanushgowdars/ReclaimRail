"""A shop says: this purchase is cancelled, it expired, or it has another amount now.

The reports about one purchase are read as a **set**. Repeats and any order of arrival therefore
give the same result, and nothing has to be remembered beside the reports themselves:

* One "cancelled" or "expired" ends the purchase for good. A report that contradicts it, or one that
  comes later, does not bring it back. A customer who changes their mind makes a new purchase.
* Of the amounts, the one with the highest number counts.
* Two different amounts with the same highest number: nobody is asked for money until the shop sends
  a newer report. There is no guess.

A report never says that something was paid or not paid.
"""

from collections.abc import Collection
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, Any, Final, Literal, Self
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

# More reports than any purchase needs. Then no amount is trusted. An end is taken even so.
MOST_REPORTS: Final = 50


class PurchaseStatus(StrEnum):
    CANCELLED = "cancelled"
    EXPIRED = "expired"
    AMOUNT_CHANGED = "amount_changed"


ENDS: Final = frozenset({PurchaseStatus.CANCELLED, PurchaseStatus.EXPIRED})


class PurchaseReport(BaseModel):
    """The body a shop signs. No field takes a name, a contact or free text."""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    version: Literal[1]
    event_id: UUID
    purchase_number: str = Field(max_length=256)
    # The shop counts the reports about one purchase upwards. Gaps are allowed.
    sequence: Annotated[int, Field(ge=1, le=2**31 - 1, strict=True)]
    status: PurchaseStatus
    # When it happened at the shop. Shown to a person; no rule uses it, because clocks differ.
    occurred_at: AwareDatetime
    # What the purchase costs now. Only for a changed amount.
    amount_minor: Annotated[int, Field(ge=1, le=10**12, strict=True)] | None = None
    currency: Annotated[str, StringConstraints(pattern=r"^[A-Za-z]{3}$", to_upper=True)] | None = (
        None
    )

    @field_validator("purchase_number")
    @classmethod
    def same_form_as_in_an_order(cls, value: str) -> str:
        number = " ".join(value.split())
        if not 1 <= len(number) <= 128 or not number.isprintable():
            raise ValueError("The purchase number must have 1 to 128 printable characters")
        return number

    @model_validator(mode="after")
    def says_one_thing(self) -> Self:
        changed = self.status is PurchaseStatus.AMOUNT_CHANGED
        if (self.amount_minor is not None) != changed or (self.currency is not None) != changed:
            raise ValueError(
                "An amount and its currency belong to a changed amount, and only there"
            )
        return self

    @property
    def content(self) -> tuple[Any, ...]:
        """What it says. Two reports with the same content are one."""
        return (
            self.event_id,
            self.sequence,
            self.status,
            self.amount_minor,
            self.currency,
            self.occurred_at,
        )


class Heard(StrEnum):
    NEW = "new"
    ALREADY_KNOWN = "already_known"
    # It uses an event or a number a second time for something else. It is kept and it counts.
    CONTRADICTS = "contradicts"


def hear(known: Collection[PurchaseReport], report: PurchaseReport) -> Heard:
    if any(item.purchase_number != report.purchase_number for item in known):
        raise ValueError("These reports are about different purchases")
    if any(item.content == report.content for item in known):
        return Heard.ALREADY_KNOWN
    if any(report.event_id == item.event_id or report.sequence == item.sequence for item in known):
        return Heard.CONTRADICTS
    return Heard.NEW


class StopReason(StrEnum):
    CANCELLED = "cancelled"
    EXPIRED = "expired"
    AMOUNT_CHANGED = "amount_changed"
    AMOUNT_UNCLEAR = "amount_unclear"


@dataclass(frozen=True, slots=True)
class Standing:
    """What all reports about one purchase say together."""

    # Set: over for good.
    ended: StopReason | None = None
    # The newest amount. None: the shop never changed it.
    amount_minor: int | None = None
    currency: str | None = None
    amount_unclear: bool = False


NOTHING_REPORTED: Final = Standing()


def standing(reports: Collection[PurchaseReport]) -> Standing:
    """The same for every order of the reports."""
    ends = [item for item in reports if item.status in ENDS]
    amounts = [item for item in reports if item.status is PurchaseStatus.AMOUNT_CHANGED]
    highest = max((item.sequence for item in amounts), default=0)
    newest = {(i.amount_minor, i.currency) for i in amounts if i.sequence == highest}
    unclear = len(newest) > 1 or len(amounts) >= MOST_REPORTS
    amount, currency = next(iter(newest)) if newest and not unclear else (None, None)
    first = min(ends, key=lambda item: (item.sequence, item.status), default=None)
    return Standing(
        ended=StopReason(first.status.value) if first is not None else None,
        amount_minor=amount,
        currency=currency,
        amount_unclear=unclear,
    )


def why_not_to_ask(found: Standing, *, amount_minor: int, currency: str) -> StopReason | None:
    """**The one check before anybody is asked for the money of this purchase.**

    ``amount_minor`` and ``currency`` are what the step would ask for: those of the case, the link
    or the original order. ``None`` only means that the shop reported nothing against it. It is no
    permission, and every other rule still counts.
    """
    if found.ended is not None:
        return found.ended
    if found.amount_unclear:
        return StopReason.AMOUNT_UNCLEAR
    if found.amount_minor is not None and (found.amount_minor, found.currency) != (
        amount_minor,
        currency,
    ):
        return StopReason.AMOUNT_CHANGED
    return None


def can_change_again(reason: StopReason) -> bool:
    """False: the purchase is over. True: the shop can still report an amount that fits."""
    return reason in {StopReason.AMOUNT_CHANGED, StopReason.AMOUNT_UNCLEAR}
