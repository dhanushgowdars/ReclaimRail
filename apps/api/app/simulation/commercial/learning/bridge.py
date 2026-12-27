"""The product's choice inside the commercial simulation, with its customers, gate and messages.

For tests of the joint only. The purchases come from the small world of M2, and no result about
money is taken from it: a larger run needs the owner's approval.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Final

from app.domain.experiments.draws import ONE
from app.domain.experiments.estimate import amount_band
from app.domain.strategy import options as product
from app.domain.strategy.beliefs import Observation
from app.domain.strategy.selection import Choice, choose, exploring
from app.domain.strategy.states import FLOOR_PPM, LearningState
from app.domain.strategy.table import learn
from app.domain.strategy.value import Costs
from app.simulation.commercial.assumptions import CommercialAssumptions
from app.simulation.commercial.learning.worlds import SECRET, START
from app.simulation.commercial.scoring import CaseScore
from app.simulation.commercial.strategies import Option, Strategy, Timing, group_of
from app.simulation.commercial.tools import Hint, PurchaseSeen, Route

FIXED: Final = product.RecoveryOption(product.Route.ORIGINAL_ORDER)
# What both sides know. The simulation has no hint for wrong details and no "after an event".
ALLOWED: Final = tuple(
    product.RecoveryOption(route, hint, timing)
    for route in (product.Route.ORIGINAL_ORDER, product.Route.PAYMENT_LINK)
    for hint in (product.Hint.NONE, product.Hint.OTHER_METHOD)
    for timing in (product.Timing.FIRST_ALLOWED, product.Timing.NEXT_WINDOW)
) + (product.NO_CONTACT,)


def costs_of(a: CommercialAssumptions, *, needs_person: bool) -> Costs:
    """The same prices as `ValueTable`: a message with its reminder, and an approval if needed."""
    return Costs(
        fee_ppm=round(a.payment_fee * ONE),
        message_minor=2 * a.message_cost_minor,
        person_minor=round(a.approval_minutes * a.person_cost_minor_per_minute)
        if needs_person
        else 0,
    )


def simulated(option: product.RecoveryOption) -> Option | None:
    if option == product.NO_CONTACT:
        return None
    later = option.timing is product.Timing.NEXT_WINDOW
    return Option(
        Route(option.route.value),
        Hint(option.hint.value),
        Timing.EVENING if later else Timing.FIRST_ALLOWED,
    )


@dataclass(slots=True)
class ProductChoice(Strategy):
    """Exploring without observations, learned with them."""

    assumptions: CommercialAssumptions = field(default_factory=CommercialAssumptions)
    observations: Sequence[Observation] = ()
    choices: dict[str, tuple[Choice, str, int]] = field(default_factory=dict)

    async def choose(
        self, purchase: PurchaseSeen, now: float, *, needs_person: bool
    ) -> Option | None:
        cause = group_of(purchase)
        listed = product.short_list(fixed=FIXED, allowed=ALLOWED, cause=cause)
        ppm = exploring(len(listed), floor_ppm=FLOOR_PPM)
        if self.observations:
            ppm = learn(
                self.observations,
                listed,
                cause=cause,
                amount_minor=purchase.amount_minor,
                costs=costs_of(self.assumptions, needs_person=needs_person),
                floor_ppm=FLOOR_PPM,
            ).probabilities_ppm
        choice = choose(
            listed,
            ppm,
            shop_id="shop",
            purchase_id=purchase.reference,
            state=LearningState.LEARNED if self.observations else LearningState.EXPLORING,
            secret=SECRET,
            now=START + timedelta(minutes=now),
        )
        self.choices[purchase.reference] = (choice, cause, purchase.amount_minor)
        return simulated(choice.drawn)

    def observed(self, sales: dict[str, CaseScore]) -> tuple[Observation, ...]:
        return tuple(
            Observation(
                reference,
                cause,
                amount_band(amount),
                choice.by_key(),
                choice.drawn.key,
                bool(sales[reference].sales),
            )
            for reference, (choice, cause, amount) in self.choices.items()
        )
