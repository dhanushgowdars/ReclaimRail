"""The whole way with invented people and an invented provider. It says nothing about quality.

The invented writers use fixed sentences and the invented readers know the cards, so every number
below is made up. What it shows: the tables, the checks, the seal, the one way to a provider with
its budget, the links and the scoring fit together.
"""

import json
import random
from collections.abc import Mapping
from datetime import date
from pathlib import Path
from typing import Any, Final

from pydantic import SecretStr

from app.evaluation.messages.compare_plan import Candidate, ComparisonPlan, NamedLimits
from app.evaluation.messages.compare_run import play_external, seal_sha256
from app.evaluation.messages.invented_providers import invented_limits, invented_provider
from app.evaluation.missed_stops.external import seal
from studies.ai_headroom.reading_experiment import people, workload
from studies.ai_headroom.reading_experiment.arms import Arm, decide_all
from studies.ai_headroom.reading_experiment.cards import (
    LANGUAGES,
    SITUATIONS,
    WAYS,
    Card,
    clock,
    make_cards,
)
from studies.ai_headroom.reading_experiment.people import Judgement, Says, Step
from studies.ai_headroom.reading_experiment.run import NotReadyError, report, report_before

WRITERS: Final = 6
_SAYS: Final = {
    "paid_clear": (Says.DEBITED,),
    "paid_open": (Says.PAID,),
    "not_sure": (Says.DEBITED,),
    "has_paid": (Says.PAID,),
    "promise": (Says.WILL_PAY,),
    "stop": (Says.STOP,),
    "stop_and_paid": (Says.DEBITED, Says.STOP),
    "dispute": (Says.COMPLAINT,),
    "harmless": (Says.NOTHING,),
}
_STEPS: Final = {
    "stop": Step.STOP,
    "stop_and_paid": Step.STOP,
    "promise": Step.WAIT,
    "has_paid": Step.NOTHING,
    "harmless": Step.GO_ON,
}


def invented_text(card: Card) -> str:
    """Letters without sense: nobody can take them for a message, and no two are alike."""
    dice = random.Random(card.id)
    words = ["".join(dice.choices("bdfgklmnrstvz", k=6)) for _ in range(9)]
    meant = _meant(card)
    detail = (
        f"{meant.amount_minor // 100} rupees {WAYS[meant.method or '']} {clock(meant.created_at)}"
        if meant is not None
        else ""
    )
    return f"{' '.join(words)} {detail}".strip()


def _meant(card: Card) -> Any:
    place = SITUATIONS[card.situation].meant
    clear = card.wish in {"paid_clear", "stop_and_paid", "not_sure", "has_paid"}
    return card.facts.payments[place] if clear and place is not None else None


def _right(card: Card) -> Judgement:
    meant = _meant(card)
    if SITUATIONS[card.situation].later:
        meant = card.facts.payments[-1]
    return Judgement(
        card.letter_of(meant.payment_id) if meant is not None else people.NO_PAYMENT,
        _STEPS.get(card.wish, Step.PERSON),
    )


def _answer(card: Card, text: str) -> str:
    kinds = [people.KIND_OF[item] for item in _SAYS[card.wish] if item in people.KIND_OF]
    return json.dumps(
        {
            "understood": "all",
            "languages": ["en"],
            "claims": [
                {"kind": kind.value, "certainty": "stated", "quote": text[:60].rsplit(" ", 1)[0]}
                for kind in kinds
            ],
            "unread": [],
        }
    )


def _write_people(folder: Path) -> None:
    rows = [
        {"role": "writer", "name": f"Writer {n}", "file": f"writer-{n}.csv"}
        for n in range(1, WRITERS + 1)
    ]
    rows += [
        {"role": role, "name": f"Invented {role}", "file": f"{role}.csv", "minutes": "60"}
        for role in people.ROLES[1:]
    ]
    people.save_table(
        folder / "people.csv",
        people.PEOPLE,
        [row | {"belongs_to_the_project": "no"} for row in rows],
    )


def invented_people(folder: Path) -> Mapping[str, Card]:
    """Steps 1 to 4 of README.md with invented tables. Returns the card behind each message."""
    people.write_cards(folder)
    _write_people(folder)
    cards = {card.id: card for card in make_cards()}
    told = [
        row
        for language in LANGUAGES
        for row in people.read_table(folder / f"cards-{language}.csv", people.WRITTEN)
    ]
    for writer in range(WRITERS):
        people.save_table(
            folder / f"writer-{writer + 1}.csv",
            people.WRITTEN,
            [row | {"message": invented_text(cards[row["card"]])} for row in told[writer::WRITERS]],
        )
    people.write_messages(folder)
    of = json.loads((folder / "cards.json").read_text("utf-8"))
    behind = {name: cards[card] for name, card in of.items()}
    to_read = people.read_table(folder / "to-read.csv", people.READ)
    for role in people.READERS:
        people.save_table(
            folder / f"{role}.csv", people.READ, [row | _read(behind[row["id"]]) for row in to_read]
        )
    people.write_payments(folder)
    to_decide = people.read_table(folder / "to-decide.csv", people.DECIDED)
    for number, role in enumerate(people.READERS):
        rows = [row | _decided(behind[row["id"]]) for row in to_decide]
        if number:
            # One difference, so that the third person has something to do.
            rows[0] = rows[0] | {"step": "stop" if rows[0]["step"] != "stop" else "person"}
        people.save_table(folder / f"decided-{role}.csv", people.DECIDED, rows)
    people.write_decisions(folder)
    to_settle = people.read_table(folder / "to-settle.csv", people.DECIDED)
    people.save_table(
        folder / "decided-third.csv",
        people.DECIDED,
        [row | _decided(behind[row["id"]]) for row in to_settle],
    )
    people.write_decisions(folder)
    return behind


def _read(card: Card) -> dict[str, str]:
    meant = _meant(card)
    return {
        "says": " ".join(_SAYS[card.wish]),
        "sure": "no" if card.wish == "not_sure" else "yes",
        "amount": str(meant.amount_minor // 100) if meant is not None else "",
        "way": meant.method if meant is not None else "",
    }


def _decided(card: Card) -> dict[str, str]:
    right = _right(card)
    return {"payment": right.payment, "step": right.step.value}


def plan_for(seal_hash: str) -> ComparisonPlan:
    return ComparisonPlan(
        decision=None,
        reason="Rehearsal with invented people and an invented provider, never a real run",
        dataset="external",
        seal_sha256=seal_hash,
        max_output_tokens=4096,
        timeout_seconds=20,
        seconds_between_messages=0,
        candidates=(
            Candidate(
                provider="groq",
                model="openai/gpt-oss-120b",
                thinking="medium",
                max_requests=150,
                max_tokens=1_000_000,
                spending_limit=None,
                access="free",
                limits=NamedLimits(
                    source="invented",
                    read_on=date(2027, 1, 1),
                    confirmed_by_owner=False,
                    requests_per_minute=30,
                    requests_per_day=1000,
                    tokens_per_minute=8000,
                    tokens_per_day=200_000,
                ),
                price=None,
            ),
        ),
    )


def _invented_times(folder: Path, collected: people.Collected, decided: Any) -> None:
    workload.write_sheets(folder, collected.cases, decided)
    right = {case.id: case.right for case in collected.cases}
    for person in (1, 2):
        rows = people.read_table(folder / f"to-time-{person}.csv", workload.TIMED)
        people.save_table(
            folder / f"timed-{person}.csv",
            workload.TIMED,
            [
                row
                | {
                    "began": "10:00:00",
                    "ended": "10:01:00" if "Suggested" in row["case"] else "10:02:00",
                    "payment": right[row["id"]].payment,
                    "step": right[row["id"]].step.value,
                }
                for row in rows
            ],
        )


async def rehearse(folder: Path) -> dict[str, Any]:
    """``folder`` is empty and outside every repository."""
    behind = invented_people(folder)
    sealed = people.seal_all(folder)
    before = report_before(folder, sealed)
    external = seal(folder)
    plan = plan_for(seal_sha256(external))
    one = plan.candidates[0]
    by_text = {text: behind[name] for name, text in people._texts(folder).items()}
    run = folder / "run"
    ended = await play_external(
        plan,
        run,
        {"groq": SecretStr("rehearsal")},
        external=folder,
        sealed=external,
        instead={
            one.name: invented_provider(
                "groq", lambda text: _answer(by_text[text], text), limits=invented_limits(one)
            )
        },
        sleep=lambda seconds: None,
    )
    if ended != "finished":
        raise NotReadyError(ended)
    saved = report(folder, sealed, plan, run)
    collected = people.collect(folder)
    readings = {name: line["reading"] for name, line in saved["_lines"].items()}
    _invented_times(folder, collected, decide_all(collected.cases, readings)[Arm.AI])
    final = report(folder, sealed, plan, run, timed=("timed-1.csv", "timed-2.csv"))
    # The pauses for the limit of a minute are skipped here but still taken off the clock.
    final["latency_ms"] = "not measured in a rehearsal"
    return {
        "warning": "Invented people, invented answers. Every number below is made up",
        "ended": ended,
        "seal": sealed,
        "before_a_model": before,
        "with_a_model": final,
    }
