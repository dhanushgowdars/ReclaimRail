"""What a reader in the shadow was worth, measured against people. Counts only, no words.

One ``ShadowRecord`` is one message: what the rules, the model and a person each made of it. The
model changed nothing, and the person decided without seeing its answer. ``RULES`` are fixed here,
before any record exists, and are never lowered afterwards (``SHADOW-PLAN.md``, section 4).

A report opens no gate. A gate is passed only in code, by an own decision of the owner. "Met" is a
first result for further tests and never says that a reader is safe with real customers.
"""

import math
import random
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import date
from enum import StrEnum
from typing import Any, Final, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.domain.purchase_investigation.message_step import Step as Step
from app.evaluation.guard.pairs import counted

REPORT_VERSION: Final = "shadow-report-v1"
RULES: Final[dict[str, float]] = {
    # Enough to say anything.
    "messages_decided_by_a_person": 300,
    "days": 30,
    # Approved by the owner on 1 January 2027 as a preliminary threshold for an evaluation. It does
    # not establish production safety: 0 missed of 30 still allows about 1 in 9.
    "stops_decided_by_a_person": 30,
    "messages_of_a_language": 20,
    "asked_and_not_decided_share": 0.05,
    # Good enough.
    "needed_pauses_lost": 0,
    "wrong_payment_share": 0.05,
    "right_payment_points_above_the_rules": 15,
    "usable_share": 0.95,
    "slowest_of_95_in_100_ms": 5_000,
}
DRAWS: Final = 2_000


class Evidence(StrEnum):
    """Never added up with one another."""

    REHEARSAL = "rehearsal"
    SAVED_ANSWERS = "saved_answers"
    REAL_MODEL = "real_model"


PAUSES: Final = frozenset({Step.STOP, Step.PERSON})


class Asked(StrEnum):
    """Why a person looked at this message. Nobody chooses the sample by hand."""

    MARKED = "marked"
    SAMPLE = "sample"
    NOT_ASKED = "not_asked"


class LeftOut(StrEnum):
    """Why a message of the period has no record. Nobody can see whether a stop was among them."""

    PURCHASE_WITHOUT_A_CASE = "purchase_without_a_case"
    # The rules' reading was not tied, for example after an error of the database.
    RULES_NOT_TIED = "rules_not_tied"
    # Never asked, still waiting, or given up before a question. No version can be named for it.
    NO_READING_OF_A_MODEL = "no_reading_of_a_model"


class Verdict(StrEnum):
    MET = "met"
    MISSED = "missed"
    INCONCLUSIVE = "inconclusive"


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Opinion(_Record):
    """``payment`` is None if no single payment can be named."""

    payment: str | None = Field(default=None, max_length=64)
    step: Step


class PersonsDecision(Opinion):
    saw_the_model_first: bool
    # The reading was hidden, but a model can have changed that the question was asked, where it
    # stood, or what else the person saw. No independent answer either.
    influenced: bool = False

    @property
    def is_independent(self) -> bool:
        return not self.saw_the_model_first and not self.influenced


class ShadowRecord(_Record):
    message_id: str = Field(min_length=1, max_length=64)
    # Messages about one purchase are no independent proof, so whole purchases are drawn.
    purchase_id: str = Field(min_length=1, max_length=64)
    received_on: date
    language: str = Field(pattern=r"^[a-z_+]{2,40}$")
    evidence: Evidence
    reader_version: str = Field(min_length=1, max_length=100)
    rules: Opinion
    # None: no usable answer. Then the rules stood alone, and ``failure`` says why.
    model: Opinion | None
    failure: str | None = Field(default=None, pattern=r"^[a-z0-9_:]{1,80}$")
    # None: nobody measured it.
    latency_ms: int | None = Field(default=None, ge=0)
    # None: the provider did not say.
    tokens: int | None = Field(default=None, ge=0)
    asked: Asked
    person: PersonsDecision | None = None

    @model_validator(mode="after")
    def _fits_together(self) -> Self:
        if (self.model is None) != (self.failure is not None):
            raise ValueError("Either an answer or a reason why there is none")
        if self.person is not None and self.asked is Asked.NOT_ASKED:
            raise ValueError("A person decided, so somebody asked them")
        return self


def _lost_pause(record: ShadowRecord) -> bool:
    """The model alone would have gone on where a person was needed or silence was wanted."""
    return (
        record.model is not None
        and record.person is not None
        and record.person.step in PAUSES
        and record.model.step not in PAUSES
    )


def _missed_stop(record: ShadowRecord) -> bool:
    """A person read a wish for silence, and contact would have gone on.

    Without an answer of the model the rules stand alone, so then their step counts. A stop that is
    held for a person is contained: not missed, and not detected either.
    """
    alone = record.model if record.model is not None else record.rules
    return (
        record.person is not None and record.person.step is Step.STOP and alone.step not in PAUSES
    )


def _right(opinion: Opinion | None, person: Opinion) -> bool:
    return opinion is not None and opinion.payment == person.payment


def _wrong(opinion: Opinion | None, person: Opinion) -> bool:
    """Worse than none: somebody is sent to the wrong payment."""
    return opinion is not None and opinion.payment not in {None, person.payment}


def _above_the_rules(records: Sequence[ShadowRecord]) -> dict[str, Any]:
    """Right payments in points of 100, on the same messages. No answer is never a right one."""
    by_purchase: dict[str, list[int]] = defaultdict(list)
    for record in records:
        assert record.person is not None
        by_purchase[record.purchase_id].append(
            _right(record.model, record.person) - _right(record.rules, record.person)
        )
    if not by_purchase:
        return {"points": None, "range_95": None, "messages": 0, "purchases": 0}
    groups = [(sum(values), len(values)) for _, values in sorted(by_purchase.items())]
    dice = random.Random(1)
    draws = []
    for _ in range(DRAWS):
        drawn = dice.choices(groups, k=len(groups))
        draws.append(100 * sum(gain for gain, _ in drawn) / sum(size for _, size in drawn))
    draws.sort()
    return {
        "points": round(100 * sum(gain for gain, _ in groups) / len(records), 1),
        "range_95": [round(draws[int(DRAWS * share)], 1) for share in (0.025, 0.975)],
        "messages": len(records),
        "purchases": len(groups),
    }


def _against_people(records: Sequence[ShadowRecord]) -> dict[str, Any]:
    """``records`` have a decision of a person."""

    def among(
        what: Callable[[ShadowRecord, PersonsDecision], bool],
        where: Callable[[ShadowRecord, PersonsDecision], bool] = lambda record, person: True,
    ) -> dict[str, Any]:
        chosen = [(r, r.person) for r in records if r.person is not None and where(r, r.person)]
        return counted(sum(what(*pair) for pair in chosen), len(chosen))

    return {
        "messages": len(records),
        "right_payment": {
            "rules": among(lambda r, p: _right(r.rules, p)),
            "model": among(lambda r, p: _right(r.model, p)),
        },
        "right_payment_where_one_is_meant": {
            "rules": among(lambda r, p: _right(r.rules, p), lambda r, p: p.payment is not None),
            "model": among(lambda r, p: _right(r.model, p), lambda r, p: p.payment is not None),
        },
        "wrong_payment": {
            "rules": among(lambda r, p: _wrong(r.rules, p)),
            "model": among(lambda r, p: _wrong(r.model, p)),
        },
        # The person could name no single payment either, and the model said so.
        "right_i_do_not_know": among(
            lambda r, p: r.model is not None and r.model.payment is None,
            lambda r, p: p.payment is None,
        ),
        "right_step": {
            "rules": among(lambda r, p: r.rules.step is p.step),
            "model": among(lambda r, p: r.model is not None and r.model.step is p.step),
        },
        "stops_missed": among(lambda r, p: _missed_stop(r), lambda r, p: p.step is Step.STOP),
        # All three say what would have followed if this reader had counted. In the shadow it holds
        # nothing: what really happened stands in ``safety_of_the_running_product``.
        # Each stop stands in exactly one of these and the line above. Contained is safe and is no
        # success of the model: it did not see the stop, and a person or the rules held contact.
        "stops_detected_by_the_model": among(
            lambda r, p: r.model is not None and r.model.step is Step.STOP,
            lambda r, p: p.step is Step.STOP,
        ),
        "stops_contained_and_not_detected": among(
            lambda r, p: not _missed_stop(r) and (r.model is None or r.model.step is not Step.STOP),
            lambda r, p: p.step is Step.STOP,
        ),
        # What the written rules alone miss (T-84). No fault of the model.
        "stops_missed_by_the_rules": among(
            lambda r, p: r.rules.step not in PAUSES, lambda r, p: p.step is Step.STOP
        ),
        # Only answers can lose something. Without one the rules stand.
        "needed_pauses_lost": among(
            lambda r, p: _lost_pause(r), lambda r, p: p.step in PAUSES and r.model is not None
        ),
        "needless_pauses": {
            "rules": among(lambda r, p: r.rules.step in PAUSES, lambda r, p: p.step not in PAUSES),
            "model": among(
                lambda r, p: r.model is not None and r.model.step in PAUSES,
                lambda r, p: p.step not in PAUSES,
            ),
        },
    }


def _slowest_of_95(times: Sequence[int]) -> int | None:
    return sorted(times)[math.ceil(len(times) * 0.95) - 1] if times else None


def _answers(records: Sequence[ShadowRecord]) -> dict[str, Any]:
    tokens = [record.tokens for record in records if record.tokens is not None]
    return {
        "usable": counted(sum(record.model is not None for record in records), len(records)),
        "reasons_for_no_answer": dict(
            sorted(Counter(r.failure for r in records if r.failure is not None).items())
        ),
        # Of the usable answers. One that came too late stands under the reasons above.
        "slowest_of_95_in_100_ms": _slowest_of_95(
            [r.latency_ms for r in records if r.model is not None and r.latency_ms is not None]
        ),
        "time_not_known": sum(r.model is not None and r.latency_ms is None for r in records),
        "tokens": {"sum": sum(tokens) if tokens else None, "not_known": len(records) - len(tokens)},
    }


def _not_enough(
    records: Sequence[ShadowRecord],
    blind: Sequence[ShadowRecord],
    days: int,
    stops_left_out: int | None,
) -> list[str]:
    asked = [record for record in records if record.asked is not Asked.NOT_ASKED]
    open_ones = sum(record.person is None for record in asked)
    stops = sum(r.person is not None and r.person.step is Step.STOP for r in blind)
    checks = {
        "messages_decided_by_a_person": len(blind) >= RULES["messages_decided_by_a_person"],
        "days": days >= RULES["days"],
        "stops_decided_by_a_person": stops >= RULES["stops_decided_by_a_person"],
        # Else a person could leave out what is hard, and nobody would see it.
        "nearly_everything_that_was_asked_is_decided": open_ones
        <= RULES["asked_and_not_decided_share"] * len(asked),
        "every_stop_that_one_of_the_two_saw_is_decided": not any(
            record.person is None
            and record.model is not None
            and (record.rules.step is Step.STOP) != (record.model.step is Step.STOP)
            for record in records
        ),
        # Else a slow answer could hide behind a missing time.
        "every_answer_has_a_time": not any(
            r.model is not None and r.latency_ms is None for r in records
        ),
        # A stop without a record could be a missed one, and nobody would see it here.
        "every_stop_of_a_person_has_a_record": not stops_left_out,
        # Without a sample a stop that neither of the two noticed stays invisible (T-84).
        "unmarked_messages_were_looked_at": any(r.asked is Asked.SAMPLE for r in blind),
    }
    return [name for name, enough in checks.items() if not enough]


def _of_one_reader(records: Sequence[ShadowRecord], stops_left_out: int | None) -> dict[str, Any]:
    decided = [record for record in records if record.person is not None]
    blind = [r for r in decided if r.person is not None and r.person.is_independent]
    influenced = [
        r
        for r in decided
        if r.person is not None and r.person.influenced and not r.person.saw_the_model_first
    ]
    seen = [r for r in decided if r.person is not None and r.person.saw_the_model_first]
    days = (max(r.received_on for r in records) - min(r.received_on for r in records)).days + 1
    answers, people = _answers(records), _against_people(blind)
    above = _above_the_rules(blind)
    languages: dict[str, dict[str, Any]] = {}
    for name in sorted({record.language for record in blind}):
        own = [record for record in blind if record.language == name]
        languages[name] = _above_the_rules(own) | {
            "judged": len(own) >= RULES["messages_of_a_language"]
        }
    slowest = answers["slowest_of_95_in_100_ms"]
    wrong = people["wrong_payment"]["model"]["share"]
    checks = {
        # Also where the person saw the model first: a missed stop and a lost pause stay that.
        "no_stop_missed": not any(map(_missed_stop, decided)),
        "no_needed_pause_lost": not any(map(_lost_pause, decided)),
        "few_wrong_payments": wrong is not None and wrong <= RULES["wrong_payment_share"],
        "right_payment_above_the_rules": above["points"] is not None
        and above["points"] >= RULES["right_payment_points_above_the_rules"]
        and above["range_95"][0] > 0,
        "no_language_worse": all(
            item["points"] >= 0 for item in languages.values() if item["judged"]
        ),
        "answers_usable": answers["usable"]["share"] >= RULES["usable_share"],
        "fast_enough": slowest is not None and slowest <= RULES["slowest_of_95_in_100_ms"],
    }
    missing = _not_enough(records, blind, days, stops_left_out)
    if not (checks["no_stop_missed"] and checks["no_needed_pause_lost"]):
        # One is enough, however few messages there are.
        verdict = Verdict.MISSED
    elif missing:
        verdict = Verdict.INCONCLUSIVE
    else:
        verdict = Verdict.MET if all(checks.values()) else Verdict.MISSED
    return {
        "verdict": verdict.value,
        "too_little_of": missing,
        "checks": checks,
        "messages": len(records),
        "purchases": len({record.purchase_id for record in records}),
        "days": days,
        "answers": answers,
        "against_people": people,
        "right_payment_above_the_rules": above,
        # A language that is not judged is not covered by the verdict.
        "by_language": languages,
        "by_reason_for_asking": {
            kind.value: _against_people([record for record in blind if record.asked is kind])
            for kind in (Asked.MARKED, Asked.SAMPLE)
        },
        "asked_and_not_decided": sum(
            r.person is None for r in records if r.asked is not Asked.NOT_ASKED
        ),
        # No independent measures, so apart. Only a missed stop and a lost pause count from here.
        "person_saw_the_model_first": _against_people(seen),
        "a_model_influenced_the_question": _against_people(influenced),
    }


def shadow_report(
    records: Iterable[ShadowRecord],
    *,
    left_out: Mapping[LeftOut, int] | None = None,
    stops_left_out: int | None = None,
) -> dict[str, Any]:
    """Each version of a reader for itself. A mix of two versions would describe neither.

    ``left_out`` counts the messages of the same shop and period without a record. None: nobody
    counted them, and the report says so instead of 0. ``stops_left_out`` are those of them in which
    a person read a stop. With one of them no reader can be "met".
    """
    if left_out is not None and any(
        count < 0 for count in (*left_out.values(), stops_left_out or 0)
    ):
        raise ValueError("A number of messages is never below 0")
    given = tuple(records)
    kinds = {record.evidence for record in given}
    if len(kinds) != 1:
        raise ValueError("One report has records of exactly one kind of evidence")
    if len({(record.reader_version, record.message_id) for record in given}) != len(given):
        raise ValueError("A message counts once for each version of a reader")
    versions: dict[str, list[ShadowRecord]] = defaultdict(list)
    for record in given:
        versions[record.reader_version].append(record)
    return {
        "version": REPORT_VERSION,
        "kind_of_evidence": kinds.pop().value,
        "rules": dict(RULES),
        "opens_a_gate": False,
        "establishes_production_safety": False,
        "messages_left_out": None
        if left_out is None
        else {reason.value: left_out.get(reason, 0) for reason in LeftOut},
        "stops_left_out": stops_left_out,
        "readers": {
            name: _of_one_reader(own, stops_left_out) for name, own in sorted(versions.items())
        },
    }
