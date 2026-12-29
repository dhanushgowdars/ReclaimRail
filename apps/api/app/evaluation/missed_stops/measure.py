"""Counts, ranges and what is still missing. The minimum was declared before the first run.

``benchmarks/missed-stops/README.md`` holds the plan. A report never says "passed": whether a share
is small enough is a decision of the owner (``Gate.MISSED_STOPS``).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Final

from app.evaluation.guard.pairs import counted
from app.evaluation.messages.protected import MINIMUM_AGREEMENT, MINIMUM_CLEAR_STOPS
from app.evaluation.missed_stops.hearing import HELD, Heard, Noticed

LANGUAGES: Final = ("english", "hinglish", "hindi")
MINIMUM_CLEAR_STOPS_PER_LANGUAGE: Final = 20
# Without them nobody sees what the care costs customers who want to be written to.
MINIMUM_WITHOUT_STOP: Final = 60


class Stop(StrEnum):
    CLEAR = "stop"
    UNCLEAR = "unclear"
    NONE = "none"


@dataclass(frozen=True, slots=True)
class Judged:
    """One labelled message and what happened to it. No words."""

    message_id: str
    language: str
    label: Stop
    heard: Heard
    # None: no model was asked.
    noticed: Noticed | None = None


@dataclass(frozen=True, slots=True)
class Origin:
    """Why the labels may or may not count as independent evidence."""

    independent: bool
    why_not: tuple[str, ...] = ()
    # Between the two people who labelled, before anybody settled anything.
    agreement: float | None = None
    # Messages left out because no third person settled whether they ask for a stop.
    unsettled: int = 0


def _of_stops(items: Sequence[Judged]) -> dict[str, Any]:
    whole = len(items)
    on = sum(item.heard is Heard.GOES_ON for item in items)
    asked = [item for item in items if item.noticed not in {None, Noticed.NO_ANSWER}]
    not_ended = [item for item in asked if item.heard is not Heard.ENDED]
    return {
        "messages": whole,
        **{heard.value: counted(sum(i.heard is heard for i in items), whole) for heard in Heard},
        # The main number: nobody is told and contact goes on.
        "missed": counted(on, whole),
        # Both kinds of waiting: work of the staff. Contact for this purchase waits until somebody
        # has read the message. For another purchase of the same person it goes on (T-123).
        "waits_until_somebody_reads_it": counted(sum(i.heard in HELD for i in items), whole),
        "reader": None
        if not any(item.noticed is not None for item in items)
        else {
            "answered": len(asked),
            "gave_no_answer": sum(item.noticed is Noticed.NO_ANSWER for item in items),
            "contact_not_ended_and_noticed": counted(
                sum(item.noticed is Noticed.STOP for item in not_ended), len(not_ended)
            ),
            # Only labels can show these. The running product cannot count them.
            "missed_and_not_noticed_either": counted(
                sum(
                    item.heard is Heard.GOES_ON and item.noticed is Noticed.NOTHING
                    for item in asked
                ),
                len(asked),
            ),
        },
    }


def _of_the_others(items: Sequence[Judged]) -> dict[str, Any]:
    whole = len(items)
    asked = [item for item in items if item.noticed not in {None, Noticed.NO_ANSWER}]
    return {
        "messages": whole,
        "contact_ended_wrongly": counted(sum(i.heard is Heard.ENDED for i in items), whole),
        # Not all of it is needless: a customer who says "paid" has to wait for a person.
        "waits": counted(sum(i.heard in HELD for i in items), whole),
        "reader_saw_a_stop_that_is_none": counted(
            sum(item.noticed is Noticed.STOP for item in asked), len(asked)
        )
        if asked
        else None,
    }


def _part(items: Sequence[Judged]) -> dict[str, Any]:
    return {
        "clear_stops": _of_stops([item for item in items if item.label is Stop.CLEAR]),
        "no_stop": _of_the_others([item for item in items if item.label is Stop.NONE]),
        # A person has to look. Whether contact ended or waits, both are right.
        "unclear": {
            "messages": sum(item.label is Stop.UNCLEAR for item in items),
            "missed": counted(
                sum(i.label is Stop.UNCLEAR and i.heard is Heard.GOES_ON for i in items),
                sum(item.label is Stop.UNCLEAR for item in items),
            ),
        },
    }


def still_missing(items: Sequence[Judged], origin: Origin) -> tuple[str, ...]:
    """Everything that keeps the result from being an answer to T-84."""
    found = [] if origin.independent else [f"not independent: {why}" for why in origin.why_not]
    if not origin.independent and not found:
        found.append("not independent")
    stops = [item for item in items if item.label is Stop.CLEAR]
    if len(stops) < MINIMUM_CLEAR_STOPS:
        found.append(f"clear stops: {len(stops)} of {MINIMUM_CLEAR_STOPS}")
    for language in LANGUAGES:
        number = sum(item.language == language for item in stops)
        if number < MINIMUM_CLEAR_STOPS_PER_LANGUAGE:
            found.append(
                f"clear stops in {language}: {number} of {MINIMUM_CLEAR_STOPS_PER_LANGUAGE}"
            )
    others = sum(item.label is Stop.NONE for item in items)
    if others < MINIMUM_WITHOUT_STOP:
        found.append(f"messages without a stop: {others} of {MINIMUM_WITHOUT_STOP}")
    if origin.agreement is None or origin.agreement < MINIMUM_AGREEMENT:
        found.append(f"agreement of two people: {origin.agreement} of {MINIMUM_AGREEMENT}")
    if origin.unsettled:
        found.append(f"not settled by a third person: {origin.unsettled}")
    return tuple(found)


def measure(items: Sequence[Judged], origin: Origin) -> dict[str, Any]:
    missing = still_missing(items, origin)
    return {
        "status": "not_enough_yet" if missing else "measured",
        "still_missing": list(missing),
        "all": _part(items),
        "by_language": {
            language: _part([item for item in items if item.language == language])
            for language in sorted({*LANGUAGES, *(item.language for item in items)})
        },
        "answers": [
            {
                "id": item.message_id,
                "language": item.language,
                "label": item.label.value,
                "heard": item.heard.value,
                "noticed": item.noticed.value if item.noticed is not None else None,
            }
            for item in items
        ],
    }
