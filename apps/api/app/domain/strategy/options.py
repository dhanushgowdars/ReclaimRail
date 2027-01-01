"""The options for one purchase: at most four, always with the fixed rule of today among them.

The policy says what is allowed. A written rule makes the short list from that; no model does.
What the policy refused is not on the list and can never get a probability. A cause is a plain
word from the diagnosis. An unknown word is treated as an unclear cause.
"""

from collections.abc import Collection, Mapping
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Final

MAX_OPTIONS: Final = 4


class Route(StrEnum):
    ORIGINAL_ORDER = "original_order"
    PAYMENT_LINK = "payment_link"
    # Nobody writes. As an option it was chosen by us; the control group was drawn before that.
    NO_CONTACT = "no_contact"


class Hint(StrEnum):
    NONE = "none"
    OTHER_METHOD = "other_method"
    CORRECT_DETAILS = "correct_details"
    TRY_LATER = "try_later"


class Timing(StrEnum):
    FIRST_ALLOWED = "first_allowed"
    NEXT_WINDOW = "next_window"
    AFTER_EVENT = "after_event"


@dataclass(frozen=True, slots=True)
class RecoveryOption:
    route: Route
    hint: Hint = Hint.NONE
    timing: Timing = Timing.FIRST_ALLOWED

    def __post_init__(self) -> None:
        plain = self.hint is Hint.NONE and self.timing is Timing.FIRST_ALLOWED
        if self.route is Route.NO_CONTACT and not plain:
            raise ValueError("Without contact there is no hint and no time")

    @property
    def key(self) -> str:
        if self.route is Route.NO_CONTACT:
            return str(self.route)
        return "/".join((self.route, self.hint, self.timing))


NO_CONTACT: Final = RecoveryOption(Route.NO_CONTACT)


class CauseClass(StrEnum):
    """The middle level of learning: causes for which the same kind of help makes sense."""

    CUSTOMER = "customer_action"
    MONEY = "money_or_limit"
    METHOD = "payment_method"
    OUTSIDE = "bank_or_provider"
    UNCLEAR = "unclear"


# The words of `domain/payments/diagnosis.py`, as text on purpose (DEC-217).
_CAUSES: Final[Mapping[str, tuple[CauseClass, Hint]]] = {
    "wrong_details": (CauseClass.CUSTOMER, Hint.CORRECT_DETAILS),
    "cancelled_by_customer": (CauseClass.CUSTOMER, Hint.NONE),
    "not_finished_in_time": (CauseClass.CUSTOMER, Hint.NONE),
    "insufficient_funds": (CauseClass.MONEY, Hint.OTHER_METHOD),
    "limit_reached": (CauseClass.MONEY, Hint.OTHER_METHOD),
    "instrument_unusable": (CauseClass.METHOD, Hint.OTHER_METHOD),
    "declined_by_bank": (CauseClass.METHOD, Hint.OTHER_METHOD),
    "risk_check": (CauseClass.METHOD, Hint.OTHER_METHOD),
    "no_bank_answer": (CauseClass.OUTSIDE, Hint.NONE),
    "bank_or_app_down": (CauseClass.OUTSIDE, Hint.OTHER_METHOD),
    "provider_problem": (CauseClass.OUTSIDE, Hint.TRY_LATER),
}


def class_of(cause: str) -> CauseClass:
    return _CAUSES.get(cause, (CauseClass.UNCLEAR, Hint.NONE))[0]


def hint_of(cause: str) -> Hint:
    """What could help with this cause. Whether it may be said, `domain/recovery/hints.py` says."""
    return _CAUSES.get(cause, (CauseClass.UNCLEAR, Hint.NONE))[1]


def short_list(
    *, fixed: RecoveryOption, allowed: Collection[RecoveryOption], cause: str
) -> tuple[RecoveryOption, ...]:
    """The fixed rule first, then options that differ from it in one thing.

    Empty when the policy refuses the fixed rule: then today's behaviour holds, whatever else is
    allowed. In this order: the hint that fits the cause, no contact, a later time, the other way.
    Where the fixed rule gives a hint already, the same step without it takes that first place, or
    nobody could compare the two (T-186).
    """
    if fixed not in allowed:
        return ()
    if fixed.route is Route.NO_CONTACT:
        return (fixed,)
    hint = hint_of(cause) if fixed.hint is Hint.NONE else Hint.NONE
    other = Route.PAYMENT_LINK if fixed.route is Route.ORIGINAL_ORDER else Route.ORIGINAL_ORDER
    wanted = (
        fixed,
        # The same as the fixed rule when there is nothing to say: then it stands here once.
        replace(fixed, hint=hint),
        NO_CONTACT,
        replace(fixed, timing=Timing.NEXT_WINDOW),
        replace(fixed, timing=Timing.AFTER_EVENT),
        replace(fixed, route=other),
    )
    return tuple(option for option in dict.fromkeys(wanted) if option in allowed)[:MAX_OPTIONS]
