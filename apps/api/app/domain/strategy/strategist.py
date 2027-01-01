"""The Recovery Strategist, a model that may name one option, and the adjudicator over it.

It is asked only where a table has little to say, only for the half of these purchases that a
stored coin gives it, and only in state `learned` with a permission of its own. Its answer counts
only if the option is on the list and every piece of evidence it names was shown to it. A reason
about the customer's words also needs evidence of that kind among them. That proves that the
evidence exists, not that the conclusion is right (DEC-204).

Even an accepted answer decides no purchase by itself. The named option gets the largest
probability and every other one keeps the floor, so the stored probabilities stay true. Anything
else leaves the table's probabilities as they are. It sees and sets no amount and no wait.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.domain.experiments.draws import draw_below
from app.domain.strategy.selection import exploring

# Two options are close when they differ by at most this share of the draws. Start value.
CLOSE: Final = 0.2


class StrategistMode(StrEnum):
    OFF = "off"
    # Saved answers or a stand-in. No choice asks a model: that happens beside a finished choice
    # (services/decision_intelligence.py).
    RECORDED = "recorded"


class Why(StrEnum):
    STATEMENT = "a_statement_is_attached"
    UNCERTAIN_AND_CLOSE = "uncertain_cause_and_close_options"
    LARGE_AND_CLOSE = "large_amount_and_close_options"


class DecidedBy(StrEnum):
    TABLE = "table"
    STRATEGIST = "strategist"


class Ruling(StrEnum):
    NOT_ELIGIBLE = "not_eligible"
    TABLE_HALF = "coin_gave_it_to_the_table"
    ACCEPTED = "accepted"
    NO_ANSWER = "no_answer"
    BAD_FORM = "not_the_required_form"
    NOT_ON_LIST = "option_not_on_the_list"
    TOO_FEW_OUTCOMES = "option_has_too_few_outcomes"
    UNKNOWN_EVIDENCE = "evidence_was_not_shown"
    REASON_WITHOUT_EVIDENCE = "reason_without_its_evidence"


class Reason(StrEnum):
    CUSTOMER_NAMED_METHOD = "customer_named_method"
    CUSTOMER_NAMED_TIME = "customer_named_time"
    METHOD_FAILED_BEFORE = "method_failed_before"
    CAUSE_FITS_HINT = "cause_fits_hint"
    CONTACT_UNLIKELY_TO_HELP = "contact_unlikely_to_help"


NAMED_METHOD: Final = "named_method"
NAMED_TIME: Final = "named_time"
# The only values of these two kinds. Anything else came from somewhere else and is not sent.
CLOSED_WORDS: Final[Mapping[str, frozenset[str]]] = {
    NAMED_METHOD: frozenset({"upi", "card", "netbanking", "wallet"}),
    NAMED_TIME: frozenset({"today", "evening", "later_day"}),
}
# What a reason about the customer's words has to rest on.
_RESTS_ON: Final[Mapping[Reason, str]] = {
    Reason.CUSTOMER_NAMED_METHOD: NAMED_METHOD,
    Reason.CUSTOMER_NAMED_TIME: NAMED_TIME,
}


@dataclass(frozen=True, slots=True)
class Evidence:
    """A checked field or claim, in a closed vocabulary. Never the customer's own words."""

    evidence_id: str
    kind: str
    value: str


@dataclass(frozen=True, slots=True)
class Packet:
    """All that the strategist sees. No contact, no provider ID, no exact amount."""

    cause: str
    amount_band: str
    options: tuple[str, ...]
    evidence: tuple[Evidence, ...]


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    option: str = Field(max_length=120)
    reasons: tuple[Reason, ...] = Field(min_length=1, max_length=4)
    evidence_ids: tuple[str, ...] = Field(min_length=1, max_length=20)


class Strategist(Protocol):
    async def propose(self, packet: Packet) -> str:
        """The answer as JSON text, exactly as it came."""
        ...


def eligible(
    wins: Sequence[int], *, statement: bool, cause_is_certain: bool, large_amount: bool
) -> Why | None:
    if len(wins) < 2:
        return None
    if statement:
        return Why.STATEMENT
    first, second = sorted(wins, reverse=True)[:2]
    if first - second > CLOSE * sum(wins):
        return None
    if not cause_is_certain:
        return Why.UNCERTAIN_AND_CLOSE
    return Why.LARGE_AND_CLOSE if large_amount else None


def half_of(*, shop_id: str, purchase_id: str, secret: str) -> DecidedBy:
    """One half each, so that both can be compared. The table learns only from its own half."""
    coin = draw_below(2, secret=secret, purpose="strategist-half", names=(shop_id, purchase_id))
    return DecidedBy.STRATEGIST if coin else DecidedBy.TABLE


@dataclass(frozen=True, slots=True)
class Adjudication:
    ruling: Ruling
    probabilities_ppm: tuple[int, ...]
    answer: Answer | None = None


def adjudicate(
    text: str | None,
    packet: Packet,
    *,
    by_table_ppm: tuple[int, ...],
    enough: Sequence[bool],
    floor_ppm: int,
) -> Adjudication:
    """Whether the answer may change the probabilities, and to what."""
    if text is None:
        return Adjudication(Ruling.NO_ANSWER, by_table_ppm)
    try:
        answer = Answer.model_validate_json(text)
    except ValidationError:
        return Adjudication(Ruling.BAD_FORM, by_table_ppm)
    if answer.option not in packet.options:
        return Adjudication(Ruling.NOT_ON_LIST, by_table_ppm, answer)
    if not set(answer.evidence_ids) <= {item.evidence_id for item in packet.evidence}:
        return Adjudication(Ruling.UNKNOWN_EVIDENCE, by_table_ppm, answer)
    cited = {item.kind for item in packet.evidence if item.evidence_id in answer.evidence_ids}
    if any(_RESTS_ON.get(reason, None) not in {None, *cited} for reason in answer.reasons):
        return Adjudication(Ruling.REASON_WITHOUT_EVIDENCE, by_table_ppm, answer)
    number = packet.options.index(answer.option)
    if not enough[number]:
        return Adjudication(Ruling.TOO_FEW_OUTCOMES, by_table_ppm, answer)
    return Adjudication(
        Ruling.ACCEPTED,
        exploring(len(packet.options), floor_ppm=floor_ppm, favourite=number),
        answer,
    )


@dataclass(frozen=True, slots=True)
class RecordedStrategist:
    """Plays saved answers. A packet without one has no answer; nothing is ever asked."""

    answers: dict[Packet, str]

    async def propose(self, packet: Packet) -> str:
        return self.answers[packet]
