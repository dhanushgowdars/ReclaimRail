"""Off, recorded, shadow, assist, live: what one part of the AI may do at one shop.

| Mode | Asks a provider | Effect of an answer |
| --- | --- | --- |
| off | no | none. The product runs on its rules |
| recorded | no, saved answers are played again | none. A person sees it |
| shadow | yes | none. A person sees it |
| assist | yes | it can add care, and nothing else: a pause for a person, a look at the payment |
| live | yes | inside the limits of the part |

Each part has its own mode. A shop or part without a stored mode is off; only saved answers to
messages follow the setting. Shadow costs money, so it needs an approved budget. Assist and live
need every gate, and today none has passed. Assist exists for the reader of messages only, and only
beside a Razorpay Test Mode key.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Final


class AIPart(StrEnum):
    MESSAGE_READER = "message_reader"
    PROMISE_READER = "promise_reader"
    FAILURE_EXPLANATION = "failure_explanation"
    PURCHASE_INVESTIGATOR = "purchase_investigator"
    RECOVERY_STRATEGIST = "recovery_strategist"


# The tables of the modes do not know these words yet: their two checks need a migration. Until
# then no shop can choose a mode for such a part, so it is off everywhere, whatever else is set.
NOT_STORED_YET: Final = frozenset({AIPart.RECOVERY_STRATEGIST})


class AIMode(StrEnum):
    OFF = "off"
    RECORDED = "recorded"
    SHADOW = "shadow"
    ASSIST = "assist"
    LIVE = "live"

    @property
    def asks_a_provider(self) -> bool:
        return self in {AIMode.SHADOW, AIMode.ASSIST, AIMode.LIVE}

    @property
    def adds_care(self) -> bool:
        """May an answer make the product more careful? Never less, in no mode."""
        return self in {AIMode.ASSIST, AIMode.LIVE}

    @property
    def answers_count(self) -> bool:
        """May an answer change by itself what the product does? Only after every gate."""
        return self is AIMode.LIVE


_ORDER: Final = tuple(AIMode)


def lower_of(ceiling: AIMode, stored: AIMode) -> AIMode:
    """The setting of the installation is a ceiling. No stored mode can go above it."""
    return min(ceiling, stored, key=_ORDER.index)


class Gate(StrEnum):
    BUDGET = "budget_approved_by_the_owner"
    # On messages that other people wrote and labelled.
    QUALITY = "quality_on_independent_cases"
    # Stops that only a reader saw: how many the written rules miss is measured on independent
    # messages, and a person was shown each one before the next contact.
    MISSED_STOPS = "stops_missed_by_the_rules_are_settled"
    SHADOW_RUN = "shadow_run_reviewed"
    OWNER = "live_approved_by_the_owner"


GATES: Final[Mapping[AIMode, tuple[Gate, ...]]] = {
    AIMode.OFF: (),
    AIMode.RECORDED: (),
    AIMode.SHADOW: (Gate.BUDGET,),
    # The same as live. Whether fewer are enough beside Test Mode is for the owner to decide.
    AIMode.ASSIST: tuple(Gate),
    AIMode.LIVE: tuple(Gate),
}


@dataclass(frozen=True, slots=True)
class GatePass:
    """A gate that was passed: for one part and one version of the reader, with its evidence."""

    gate: Gate
    part: AIPart
    reader_version: str
    # Where the result can be read.
    evidence: str
    approved_by: str
    passed_at: datetime

    def __post_init__(self) -> None:
        if not (self.evidence.strip() and self.approved_by.strip()):
            raise ValueError("A passed gate names its evidence and who approved it")


def missing_gates(
    mode: AIMode, *, part: AIPart, reader_version: str, passed: Sequence[GatePass]
) -> tuple[Gate, ...]:
    """A result of another part or another version of the reader does not count."""
    have = {
        item.gate for item in passed if (item.part, item.reader_version) == (part, reader_version)
    }
    return tuple(gate for gate in GATES[mode] if gate not in have)


# Only what a customer wrote can ask for more care. The other parts have nothing to add it to.
MAY_ASSIST: Final = frozenset({AIPart.MESSAGE_READER})


class ModeRefusal(StrEnum):
    GATES_MISSING = "gates_missing"
    # Live follows on shadow, never on off or recorded.
    NOT_FROM_SHADOW = "live_only_after_shadow"
    ASSIST_NOT_FROM_SHADOW = "assist_only_after_shadow"
    NO_ASSIST_FOR_THIS_PART = "this_part_cannot_assist"
    # The part was sent back to shadow and no person has looked at why.
    NOTICE_OPEN = "a_person_has_to_look_first"
    # No table can keep a mode of this part.
    NOT_STORED_YET = "modes_of_this_part_are_not_stored_yet"


@dataclass(frozen=True, slots=True)
class PartMode:
    """The mode of one part at one shop."""

    account_id: str
    part: AIPart
    mode: AIMode = AIMode.OFF
    # Of the reader that the mode was given to. Another version has to earn its own.
    reader_version: str = ""
    changed_at: datetime | None = None
    changed_by: str | None = None
    reason: str = "never_switched_on"
    # Set when it went back by itself. A person clears it.
    open_notice: str | None = None
    # 0: nothing is stored.
    version: int = 0


def refusal_of(
    current: PartMode, to: AIMode, *, reader_version: str, passed: Sequence[GatePass]
) -> tuple[ModeRefusal, tuple[Gate, ...]] | None:
    """Why the mode may not be set. Going down is always possible."""
    if current.part in NOT_STORED_YET:
        return ModeRefusal.NOT_STORED_YET, ()
    if to is AIMode.ASSIST and current.part not in MAY_ASSIST:
        return ModeRefusal.NO_ASSIST_FOR_THIS_PART, ()
    down = _ORDER.index(current.mode) - _ORDER.index(to)
    if down > 0 or (down == 0 and not to.adds_care):
        return None
    missing = missing_gates(to, part=current.part, reader_version=reader_version, passed=passed)
    if missing:
        return ModeRefusal.GATES_MISSING, missing
    if to.adds_care:
        if current.open_notice is not None:
            return ModeRefusal.NOTICE_OPEN, ()
        if current.mode not in {AIMode.SHADOW, to} or current.reader_version != reader_version:
            return (
                ModeRefusal.NOT_FROM_SHADOW
                if to is AIMode.LIVE
                else ModeRefusal.ASSIST_NOT_FROM_SHADOW
            ), ()
    return None


# --- Answers that had to be refused. ------------------------------------------------------------


class AnswerFate(StrEnum):
    USED = "used"
    # The answer came and could not be used: words that are not in the message, a conclusion
    # that our records do not support, a broken form.
    REFUSED = "refused"
    # No answer: a time limit, a quota, an outage. The rules answer; the reader is not to blame.
    NO_ANSWER = "no_answer"


@dataclass(frozen=True, slots=True)
class DemotionRule:
    """Start values, not measured."""

    window: int = 50
    refused_share: float = 0.2

    def __post_init__(self) -> None:
        if self.window < 1 or not 0 < self.refused_share < 1:
            raise ValueError("The window has answers and the share is between 0 and 1")

    def exceeded(self, latest: Sequence[AnswerFate]) -> bool:
        """``latest``: the last answers that could have an effect, the newest first.

        Counted against the whole window from the first answer on. So a bad start does not have to
        wait for 50 answers, and one bad answer out of two does not end it either.
        """
        answers = [item for item in latest if item is not AnswerFate.NO_ANSWER][: self.window]
        return answers.count(AnswerFate.REFUSED) > self.window * self.refused_share


_REFUSED: Final = ("invalid_reading", "malformed_answer", "limit_reached")


def fate_of(failure: str | None, *, refused_conclusions: int = 0) -> AnswerFate:
    """From what ``attempt_reading`` reports and what the claim checker refused."""
    if failure is None:
        return AnswerFate.REFUSED if refused_conclusions else AnswerFate.USED
    return AnswerFate.REFUSED if failure.startswith(_REFUSED) else AnswerFate.NO_ANSWER


# --- What came of asking, for the person who looks at one message. -------------------------------


class ReaderOutcome(StrEnum):
    # No comparison was asked for when the message came.
    ABSENT = "absent"
    WAITING = "waiting"
    # The mode of the shop or a missing gate kept it here.
    NOT_ALLOWED = "not_allowed"
    # Allowed, and still not sent: the privacy step, an empty budget, a text that is gone.
    NOT_SENT = "not_sent"
    # Asked, and no answer came.
    FAILED = "failed"
    # An answer came and could not be used.
    REFUSED = "refused"
    # It says itself that it did not understand.
    ABSTAINED = "abstained"
    READ = "read"


_NOT_ALLOWED: Final = (
    "gate_missing",
    "mode_cannot_be_read",
    "no_mode_chosen",
    "not_asked",
    "switched_off",
)


def outcome_of(
    *, reading: tuple[str, str | None] | None, job: tuple[str, str | None, int] | None
) -> ReaderOutcome:
    """``reading``: outcome and reason of the stored one. ``job``: state, reason and attempts."""
    if reading is not None:
        outcome, reason = reading
        if outcome != "failed":
            return ReaderOutcome(outcome)
        if (reason or "").startswith(_NOT_ALLOWED):
            return ReaderOutcome.NOT_ALLOWED
        refused = fate_of(reason) is AnswerFate.REFUSED
        return ReaderOutcome.REFUSED if refused else ReaderOutcome.FAILED
    if job is None:
        return ReaderOutcome.ABSENT
    state, reason, attempts = job
    if state in {"queued", "running"}:
        return ReaderOutcome.WAITING
    if (reason or "").startswith(_NOT_ALLOWED):
        return ReaderOutcome.NOT_ALLOWED
    return ReaderOutcome.FAILED if attempts else ReaderOutcome.NOT_SENT
