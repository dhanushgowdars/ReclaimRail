"""Three shops whose true chances are known. SYNTHETIC: every number here is invented."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from random import Random
from typing import Final

from app.domain.experiments.outcomes import Capture, PurchaseMoney, Return
from app.domain.strategy.options import (
    NO_CONTACT,
    Hint,
    RecoveryOption,
    Route,
    Timing,
    short_list,
)

START: Final = datetime(2026, 1, 1, tzinfo=UTC)
SECRET: Final = "synthetic-secret-for-the-learning-study"
FIXED: Final = RecoveryOption(Route.ORIGINAL_ORDER)
LATER: Final = RecoveryOption(Route.ORIGINAL_ORDER, timing=Timing.NEXT_WINDOW)
LINK: Final = RecoveryOption(Route.PAYMENT_LINK)
METHOD: Final = RecoveryOption(Route.ORIGINAL_ORDER, Hint.OTHER_METHOD)
DETAILS: Final = RecoveryOption(Route.ORIGINAL_ORDER, Hint.CORRECT_DETAILS)
ALLOWED: Final = (FIXED, METHOD, DETAILS, NO_CONTACT, LATER, LINK)
# One price in each band, in paise, with its share of the purchases.
PRICES: Final = ((50_000, 0.45), (250_000, 0.40), (1_500_000, 0.15))
# Of the payments in time: given back in full, given back by half, paid twice and one returned.
RETURNED: Final = 0.05
HALF_RETURNED: Final = 0.04
TWICE: Final = 0.02
# Of the others: paid after the seven days, which no longer counts.
LATE: Final = 0.02
# What is left of a payment in time, on average.
KEPT: Final = 1 - RETURNED - HALF_RETURNED / 2


@dataclass(frozen=True, slots=True)
class CauseIn:
    share: float
    alone: float
    fixed: float
    hint: float | None
    later: float
    link: float | None = None


@dataclass(frozen=True, slots=True)
class World:
    name: str
    what: str
    causes: Mapping[str, CauseIn]

    def options(self, cause: str) -> tuple[RecoveryOption, ...]:
        return short_list(fixed=FIXED, allowed=ALLOWED, cause=cause)

    def chance(self, cause: str, option: RecoveryOption) -> float:
        """The true chance that the purchase is paid in time, before returns."""
        here = self.causes[cause]
        found = (
            here.alone
            if option == NO_CONTACT
            else here.hint
            if option.hint is not Hint.NONE
            else {FIXED: here.fixed, LATER: here.later, LINK: here.link}[option]
        )
        if found is None:
            raise ValueError("This option does not exist for this cause")
        return found


DIFFERENT: Final = World(
    "causes_differ",
    "Each cause has another best step",
    {
        "wrong_details": CauseIn(0.25, 0.12, 0.18, 0.28, 0.14),
        "insufficient_funds": CauseIn(0.25, 0.06, 0.08, 0.10, 0.20),
        "declined_by_bank": CauseIn(0.30, 0.08, 0.10, 0.22, 0.10),
        "cannot_be_known": CauseIn(0.20, 0.12, 0.20, None, 0.15, 0.13),
    },
)
WRONG_START: Final = World(
    "wrong_starting_belief",
    "The fixed rule is worse than no contact, and what the large group teaches is wrong for the "
    "small one",
    {
        "declined_by_bank": CauseIn(0.55, 0.14, 0.08, 0.26, 0.15),
        "insufficient_funds": CauseIn(0.15, 0.14, 0.08, 0.05, 0.24),
        "cannot_be_known": CauseIn(0.30, 0.14, 0.08, None, 0.14, 0.22),
    },
)
NO_EFFECT: Final = World(
    "no_effect",
    "Nothing we do changes whether somebody pays",
    {
        "wrong_details": CauseIn(0.30, 0.20, 0.20, 0.20, 0.20),
        "insufficient_funds": CauseIn(0.30, 0.08, 0.08, 0.08, 0.08),
        "declined_by_bank": CauseIn(0.20, 0.12, 0.12, 0.12, 0.12),
        "cannot_be_known": CauseIn(0.20, 0.15, 0.15, None, 0.15, 0.15),
    },
)
WORLDS: Final = {world.name: world for world in (DIFFERENT, WRONG_START, NO_EFFECT)}


def money_of(
    purchase_id: str, price: int, paid: bool, assigned_at: datetime, luck: Random
) -> PurchaseMoney:
    """What the shop's records say after 8 days: also returns, double and late payments."""
    captures: list[Capture] = []
    returns: list[Return] = []

    def after(at: datetime) -> datetime:
        return at + luck.random() * (assigned_at + timedelta(days=8) - at)

    if paid:
        at = assigned_at + timedelta(days=7 * luck.random())
        captures.append(Capture(f"pay-{purchase_id}", price, at))
        what = luck.random()
        if what < RETURNED:
            returns.append(Return("r", f"pay-{purchase_id}", price, after(at)))
        elif what < RETURNED + HALF_RETURNED:
            returns.append(Return("r", f"pay-{purchase_id}", (price + 1) // 2, after(at)))
        elif what < RETURNED + HALF_RETURNED + TWICE:
            captures.append(Capture(f"again-{purchase_id}", price, at + timedelta(minutes=5)))
            back = luck.choice(captures)
            returns.append(Return("r", back.payment_id, price, at + timedelta(minutes=9)))
    elif luck.random() < LATE:
        captures.append(Capture(f"late-{purchase_id}", price, assigned_at + timedelta(days=7.5)))
    return PurchaseMoney(purchase_id, price, "INR", tuple(captures), tuple(returns))
