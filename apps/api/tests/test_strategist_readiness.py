"""What keeps an answer of the strategist without effect, beside the short list (T-159, AR-03).

These tests hold today's behaviour. The proposal in ``studies/ai_headroom/OPTIONS-PROPOSAL.md``
names the step that changes each one. They use plain values: no database, no provider, no model.
"""

import json

import pytest

from app.domain.experiments.draws import ONE
from app.domain.strategy.options import (
    _CAUSES,
    NO_CONTACT,
    Hint,
    RecoveryOption,
    Route,
    Timing,
    short_list,
)
from app.domain.strategy.states import FLOOR_PPM
from app.domain.strategy.strategist import Evidence, Packet, Ruling, Why, adjudicate, eligible
from app.domain.strategy.table import Learned, learn
from app.domain.strategy.value import Costs

FIXED = RecoveryOption(Route.ORIGINAL_ORDER)
# Everything that the proposal wants to make possible, and more than one list can hold.
WIDE = tuple(
    RecoveryOption(route, hint, timing)
    for route in (Route.ORIGINAL_ORDER, Route.PAYMENT_LINK)
    for hint in Hint
    for timing in Timing
) + (NO_CONTACT,)
EVERY_CAUSE = (*_CAUSES, "unclear")


def _without_outcomes(cause: str) -> tuple[tuple[RecoveryOption, ...], Learned]:
    """A shop as every shop is today: nothing that was chosen was ever in force."""
    options = short_list(fixed=FIXED, allowed=WIDE, cause=cause)
    return options, learn(
        (), options, cause=cause, amount_minor=250_000, costs=Costs(), floor_ppm=FLOOR_PPM
    )


@pytest.mark.parametrize("cause", EVERY_CAUSE)
def test_a_longer_list_alone_does_not_make_anybody_ask(cause: str) -> None:
    """Without outcomes only the fixed rule can win, so no two options are ever close."""
    options, table = _without_outcomes(cause)
    assert len(options) > 2
    assert table.enough == (True, *(False for _ in options[1:]))

    def why(*, statement: bool) -> Why | None:
        return eligible(table.wins, statement=statement, cause_is_certain=False, large_amount=True)

    assert why(statement=False) is None
    assert why(statement=True) is Why.STATEMENT


@pytest.mark.parametrize("cause", EVERY_CAUSE)
def test_without_outcomes_only_the_fixed_rule_can_be_accepted(cause: str) -> None:
    options, table = _without_outcomes(cause)
    packet = Packet(
        cause=cause,
        amount_band="1000_to_9999",
        options=tuple(option.key for option in options),
        evidence=(Evidence("message:1", "customer_claim", "payment_not_made"),),
    )
    rulings = [
        adjudicate(
            json.dumps(
                {
                    "option": option.key,
                    "reasons": ["cause_fits_hint"],
                    "evidence_ids": ["message:1"],
                }
            ),
            packet,
            by_table_ppm=table.probabilities_ppm,
            enough=table.enough,
            floor_ppm=FLOOR_PPM,
        )
        for option in options
    ]
    assert [item.ruling for item in rulings] == [
        Ruling.ACCEPTED,
        *(Ruling.TOO_FEW_OUTCOMES for _ in options[1:]),
    ]
    # What was named is kept all the same, so a shadow can be compared afterwards.
    assert [item.answer.option for item in rulings if item.answer] == list(packet.options)
    assert all(sum(item.probabilities_ppm) == ONE for item in rulings)


def test_a_reason_about_the_customers_words_is_not_checked_against_them() -> None:
    """The packet has no word for a method or a time that a customer named, yet both reasons are
    allowed. The evidence is checked for having been shown, not for carrying the reason."""
    packet = Packet(
        cause="limit_reached",
        amount_band="1000_to_9999",
        options=(FIXED.key, NO_CONTACT.key),
        evidence=(Evidence("message:1", "customer_claim", "payment_not_made"),),
    )
    for reason in ("customer_named_method", "customer_named_time"):
        ruled = adjudicate(
            json.dumps({"option": FIXED.key, "reasons": [reason], "evidence_ids": ["message:1"]}),
            packet,
            by_table_ppm=(ONE, 0),
            enough=(True, False),
            floor_ppm=FLOOR_PPM,
        )
        assert ruled.ruling is Ruling.ACCEPTED


def test_four_places_are_full_before_the_other_way_comes() -> None:
    """With everything allowed, a cause with a hint gets no outage timing and no other route."""
    with_hint = short_list(fixed=FIXED, allowed=WIDE, cause="limit_reached")
    assert [option.key for option in with_hint] == [
        "original_order/none/first_allowed",
        "original_order/other_method/first_allowed",
        "no_contact",
        "original_order/none/next_window",
    ]
    without = short_list(fixed=FIXED, allowed=WIDE, cause="unclear")
    assert [option.key for option in without][-1] == "original_order/none/after_event"
