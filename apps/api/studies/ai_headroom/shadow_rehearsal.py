"""The shadow with invented messages and stand-ins for a model. It says nothing about any model.

The cards, the links and the steps are those of the reading experiment, so the real code runs from
a saved reading to ``shadow_report``. The "person" is the answer that belongs to the card. What it
shows: a good reader passes, and each bad one fails for its own reason. No request leaves.

    python -m studies.ai_headroom.shadow_rehearsal
"""

import json
from collections.abc import Callable, Mapping
from datetime import date, timedelta
from typing import Any, Final

from app.domain.customer_messages.claims import ClaimKind
from app.evaluation.messages.shadow_report import (
    Asked,
    Evidence,
    Opinion,
    PersonsDecision,
    ShadowRecord,
    Step,
    shadow_report,
)
from studies.ai_headroom.reading_experiment.arms import Arm, Decided, decide
from studies.ai_headroom.reading_experiment.cards import Card, make_cards
from studies.ai_headroom.reading_experiment.people import KIND_OF, NO_PAYMENT, Case, HumanReading
from studies.ai_headroom.reading_experiment.rehearsal import _SAYS, _right, invented_text

# The 132 cards three times, over 36 days. Copies prove nothing more, and nothing here is a proof.
ROUNDS: Final = 3
FIRST_DAY: Final = date(2027, 1, 1)
Saved = Mapping[str, Any]
StandIn = Callable[[Card, str], Saved | None]


def good(card: Card, text: str) -> Saved | None:
    """Reads what the card means."""
    return _saved([KIND_OF[item] for item in _SAYS[card.wish] if item in KIND_OF], text)


def careless(card: Card, text: str) -> Saved | None:
    """Takes everything for harmless, except a stop."""
    return good(card, text) if "stop" in card.wish else _saved([], text)


def deaf_to_stops(card: Card, text: str) -> Saved | None:
    return _saved([], text) if card.wish == "stop" else good(card, text)


def silent(card: Card, text: str) -> Saved | None:
    return None


STAND_INS: Final[dict[str, StandIn]] = {
    "good": good,
    "careless": careless,
    "deaf_to_stops": deaf_to_stops,
    "silent": silent,
}


def _saved(kinds: list[ClaimKind], text: str) -> Saved:
    """As ``compare run`` keeps an answer. Code finds the amount, as in the product."""
    amount = text.split(" rupees")[0].split()[-1] if " rupees" in text else None
    return {
        "complete": True,
        "claims": [
            {
                "kind": kind.value,
                "certainty": "stated",
                "start": 0,
                "end": min(len(text), 500),
                "amount_minor": int(amount) * 100
                if amount is not None and kind is not ClaimKind.STOP_CONTACT
                else None,
                "payment_reference": None,
            }
            for kind in kinds
        ],
    }


def _opinion(decided: Decided) -> Opinion:
    answer = decided.answer
    return Opinion(
        payment=None if answer.payment == NO_PAYMENT else answer.payment,
        step=Step(answer.step.value),
    )


def records_of(name: str, *, rounds: int = ROUNDS) -> list[ShadowRecord]:
    found = []
    for number, card in enumerate(make_cards()):
        # The letters without sense hold every message back. So that the sample of messages that
        # nobody marked is not empty, the harmless ones are words that the rules know.
        text = "Thank you" if card.wish == "harmless" else invented_text(card)
        right = _right(card)
        nobody = HumanReading((), False, None, None)
        case = Case(card.id, card, text, 1, (nobody, nobody), right)
        saved = STAND_INS[name](card, text)
        rules = _opinion(decide(case, Arm.LINKED))
        model = _opinion(decide(case, Arm.AI, saved)) if saved is not None else None
        marked = rules.step in {Step.STOP, Step.PERSON} or (
            model is not None and model.step is Step.STOP
        )
        person = PersonsDecision(
            payment=None if right.payment == NO_PAYMENT else right.payment,
            step=Step(right.step.value),
            saw_the_model_first=False,
        )
        for turn in range(rounds):
            found.append(
                ShadowRecord(
                    message_id=f"{card.id}-{turn}",
                    purchase_id=f"{card.id}-{turn}",
                    received_on=FIRST_DAY + timedelta(days=(number + turn) % 36),
                    language=card.language,
                    evidence=Evidence.REHEARSAL,
                    reader_version=f"stand_in/{name}",
                    rules=rules,
                    model=model,
                    failure=None if model is not None else "timeout",
                    latency_ms=900 if model is not None else 20_000,
                    tokens=None,
                    asked=Asked.MARKED if marked else Asked.SAMPLE,
                    person=person,
                )
            )
    return found


def rehearse() -> dict[str, Any]:
    return shadow_report(record for name in STAND_INS for record in records_of(name))


if __name__ == "__main__":
    print(json.dumps(rehearse(), indent=2))
