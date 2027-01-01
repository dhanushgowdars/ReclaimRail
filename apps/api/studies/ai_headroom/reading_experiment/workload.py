"""How many minutes does a person need, with the message alone and with a prepared case?

Two people outside the project handle the same messages, each of them half in each form, so that
neither a fast person nor an easy message decides. They write down when they began and ended.
"""

import random
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Final

from app.domain.purchase_investigation.claim_links import Money, money_of
from app.evaluation.missed_stops.external import ExternalSetError
from studies.ai_headroom.reading_experiment.arms import Decided
from studies.ai_headroom.reading_experiment.people import (
    NO_PAYMENT,
    Case,
    Judgement,
    Step,
    read_table,
    save_table,
)
from studies.ai_headroom.reading_experiment.score import mean

TIMED: Final = ("id", "case", "began", "ended", "payment", "step")
HANDLED: Final = 40
_MONEY: Final = {
    Money.KEPT: "The shop has this money.",
    Money.RETURNED: "The money left the account and the shop sent all of it back.",
    Money.PARTLY_RETURNED: "The shop has this money and sent a part back.",
    Money.MAY_STILL_ARRIVE: "The bank has not decided yet. The money may still arrive.",
    Money.DID_NOT_ARRIVE: "The shop did not get this money. A bank may have held it.",
    Money.SOURCES_DISAGREE: "Our sources disagree about it.",
}
_STEP: Final = {
    Step.STOP: "send nothing more",
    Step.PERSON: "answer the customer yourself",
    Step.WAIT: "wait for the bank",
    Step.NOTHING: "nothing, it is paid",
    Step.GO_ON: "recovery may go on",
}


def prepared(case: Case, decided: Decided) -> str:
    """Every line is a stored fact or the answer of a fixed comparison. Nothing is free text."""
    card, answer = case.card, decided.answer
    lines = [f"Message: {case.text}", f"Payments: {card.records}"]
    if answer.payment == NO_PAYMENT:
        lines.append("No single payment fits these words.")
    else:
        meant = card.facts.payment(card.letters[answer.payment])
        assert meant is not None
        lines.append(f"Probably meant: {answer.payment}. {_MONEY[money_of(meant)]}")
    lines.append(f"Suggested: {_STEP[answer.step]}.")
    return " | ".join(lines)


def plain(case: Case) -> str:
    return f"Message: {case.text} | Payments: {case.card.records}"


def chosen(cases: Sequence[Case], decided: Sequence[Decided]) -> list[tuple[Case, Decided]]:
    """Only what reaches a person at all: where people said that one is needed."""
    asked = [pair for pair in zip(cases, decided, strict=True) if pair[0].right.step is Step.PERSON]
    random.Random(2).shuffle(asked)
    # Equal halves, or one person would do more of one form.
    return asked[: min(HANDLED, len(asked) // 2 * 2)]


def write_sheets(folder: Path, cases: Sequence[Case], decided: Sequence[Decided]) -> int:
    pairs = chosen(cases, decided)
    for person in (1, 2):
        save_table(
            folder / f"to-time-{person}.csv",
            TIMED,
            [
                {
                    "id": case.id,
                    "case": prepared(case, item) if _is_prepared(place, person) else plain(case),
                }
                for place, (case, item) in enumerate(pairs)
            ],
        )
    return len(pairs)


def _is_prepared(place: int, person: int) -> bool:
    return (place + person) % 2 == 0


def _minutes(row: Mapping[str, str]) -> float:
    began, ended = (datetime.strptime(row[name], "%H:%M:%S") for name in ("began", "ended"))
    needed = ended - began
    if not timedelta(seconds=1) <= needed <= timedelta(minutes=30):
        raise ValueError
    return needed.total_seconds() / 60


def measure(
    folder: Path,
    files: tuple[str, str],
    cases: Sequence[Case],
    decided: Sequence[Decided],
) -> dict[str, Any]:
    """The difference for each message, both people together. Wrong decisions stand beside it."""
    pairs = chosen(cases, decided)
    times: dict[bool, list[float]] = {True: [], False: []}
    wrong = {True: 0, False: 0}
    for person, name in enumerate(files, start=1):
        rows = read_table(folder / name, TIMED)
        if [row["id"] for row in rows] != [case.id for case, _ in pairs]:
            raise ExternalSetError(f"{name}: not exactly the messages of this table, in order")
        for place, (row, (case, _)) in enumerate(zip(rows, pairs, strict=True)):
            form = _is_prepared(place, person)
            try:
                times[form].append(_minutes(row))
                answer = Judgement(
                    row["payment"].upper() if row["payment"].casefold() != NO_PAYMENT else "none",
                    Step(row["step"].casefold()),
                )
            except ValueError:
                raise ExternalSetError(f"{name}, line {place + 2}: no time or answer") from None
            wrong[form] += answer != case.right
    # Each message was handled once in each form. Sorted by person, so put them together again.
    half = len(pairs) // 2
    differences = _by_message(times[False], times[True], half)
    dice = random.Random(3)
    draws = sorted(mean(dice.choices(differences, k=len(differences))) for _ in range(10_000))
    without, with_it = mean(times[False]), mean(times[True])
    return {
        "handled": len(pairs),
        "minutes_plain": round(without, 2),
        "minutes_prepared": round(with_it, 2),
        "saved_share": round(1 - with_it / without, 3),
        "range_95": [round(draws[250], 2), round(draws[9_750], 2)],
        "wrong_plain": wrong[False],
        "wrong_prepared": wrong[True],
    }


def _by_message(plain_: list[float], prepared_: list[float], half: int) -> list[float]:
    """Person 1 has the prepared form at odd places, person 2 at even ones."""
    odd = [a - b for a, b in zip(plain_[half:], prepared_[:half], strict=True)]
    even = [a - b for a, b in zip(plain_[:half], prepared_[half:], strict=True)]
    return [*odd, *even]
