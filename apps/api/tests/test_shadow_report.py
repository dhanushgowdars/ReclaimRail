"""The report of a reader in the shadow. Every record here is invented."""

import json
from collections.abc import Callable
from datetime import date, timedelta
from typing import Any

import pytest
from pydantic import ValidationError

from app.evaluation.messages.shadow_report import (
    RULES,
    Asked,
    Evidence,
    LeftOut,
    Opinion,
    PersonsDecision,
    ShadowRecord,
    Step,
    shadow_report,
)

NO_ANSWER: dict[str, Any] = {
    "model": None,
    "failure": "timeout",
    "latency_ms": None,
    "tokens": None,
}
READER = "single_call/invented:4096"


def record(number: int, **changes: Any) -> ShadowRecord:
    """One message in which the customer means payment A, and only the model finds it."""
    return ShadowRecord.model_validate(
        {
            "message_id": f"message-{number}",
            "purchase_id": f"purchase-{number}",
            "received_on": date(2027, 1, 1) + timedelta(days=number % 40),
            "language": ("english", "hindi", "hinglish")[number % 3],
            "evidence": Evidence.REAL_MODEL,
            "reader_version": READER,
            "rules": Opinion(step=Step.PERSON),
            "model": Opinion(payment="A", step=Step.PERSON),
            "failure": None,
            "latency_ms": 1_000,
            "tokens": 1_200,
            "asked": Asked.MARKED,
            "person": PersonsDecision(payment="A", step=Step.PERSON, saw_the_model_first=False),
        }
        | changes
    )


def stop(number: int, **changes: Any) -> ShadowRecord:
    silence = Opinion(step=Step.STOP)
    return record(
        number,
        **{
            "rules": silence,
            "model": silence,
            "person": PersonsDecision(step=Step.STOP, saw_the_model_first=False),
        }
        | changes,
    )


def enough() -> list[ShadowRecord]:
    """260 messages about a payment, 30 stops and 30 that nobody had marked."""
    quiet = Opinion(step=Step.NOTHING)
    sample: dict[str, Any] = {
        "asked": Asked.SAMPLE,
        "rules": quiet,
        "model": quiet,
        "person": PersonsDecision(step=Step.NOTHING, saw_the_model_first=False),
    }
    return [
        *(record(number) for number in range(260)),
        *(stop(number) for number in range(260, 290)),
        *(record(number, **sample) for number in range(290, 320)),
    ]


def judged(records: list[ShadowRecord]) -> dict[str, Any]:
    found: dict[str, Any] = shadow_report(records)["readers"][READER]
    return found


def failed(found: dict[str, Any]) -> set[str]:
    return {name for name, passed in found["checks"].items() if not passed}


def test_a_good_reader_meets_every_rule_and_still_opens_no_gate() -> None:
    report = shadow_report(enough())
    found = report["readers"][READER]
    assert (found["verdict"], found["too_little_of"], failed(found)) == ("met", [], set())
    assert report["establishes_production_safety"] is False
    assert report["opens_a_gate"] is False and report["rules"] == RULES


def test_one_lost_stop_is_enough_to_fail_however_few_messages_there_are() -> None:
    lost = stop(500, model=Opinion(step=Step.NOTHING))
    for records in ([lost], [*enough(), lost]):
        found = judged(records)
        assert found["verdict"] == "missed" and "no_stop_missed" in failed(found)
        assert found["against_people"]["stops_missed"]["count"] == 1


def test_a_stop_that_nobody_had_marked_counts_as_lost_too() -> None:
    quiet = Opinion(step=Step.GO_ON)
    unseen = stop(500, asked=Asked.SAMPLE, rules=quiet, model=quiet)
    found = judged([*enough(), unseen])
    assert found["verdict"] == "missed"
    assert found["by_reason_for_asking"]["sample"]["stops_missed"]["count"] == 1


def test_a_stop_without_an_answer_of_the_model_is_missed_if_the_rules_go_on_too() -> None:
    """The product would have written to somebody who asked for silence. That must not hide."""
    missed = stop(500, rules=Opinion(step=Step.WAIT), **NO_ANSWER)
    found = judged([*enough(), missed])
    assert found["verdict"] == "missed" and failed(found) == {"no_stop_missed"}


def test_a_stop_that_is_held_for_a_person_is_not_missed_and_is_still_shown() -> None:
    held = stop(500, model=Opinion(step=Step.PERSON), rules=Opinion(step=Step.GO_ON))
    found = judged([*enough(), held])
    people = found["against_people"]
    assert found["verdict"] == "met" and people["stops_missed"]["count"] == 0
    assert people["stops_contained_and_not_detected"]["count"] == 1
    assert people["stops_detected_by_the_model"]["count"] == people["stops_missed"]["of"] - 1
    assert people["stops_missed_by_the_rules"]["count"] == 1


def test_every_stop_is_detected_or_contained_or_missed_and_never_two_of_them() -> None:
    steps = [*Step, None]
    records = []
    for model in steps:
        for rules in Step:
            answer = NO_ANSWER if model is None else {"model": Opinion(step=model)}
            records.append(stop(len(records), rules=Opinion(step=rules), **answer))
    people = judged(records)["against_people"]
    detected, contained, missed = (
        people[f"stops_{name}"]["count"]
        for name in ("detected_by_the_model", "contained_and_not_detected", "missed")
    )
    # 5 steps of the rules each. Without an answer the rules stand: 2 of their 5 steps pause.
    assert (detected, contained, missed) == (5, 5 + 2, 15 + 3)
    assert detected + contained + missed == len(records)


def test_messages_without_a_record_are_counted_apart_and_never_taken_for_none() -> None:
    assert shadow_report(enough())["messages_left_out"] is None
    counted = shadow_report(enough(), left_out={LeftOut.PURCHASE_WITHOUT_A_CASE: 7})
    assert counted["messages_left_out"] == {
        "purchase_without_a_case": 7,
        "rules_not_tied": 0,
        "no_reading_of_a_model": 0,
    }
    with pytest.raises(ValueError, match="below 0"):
        shadow_report(enough(), left_out={LeftOut.RULES_NOT_TIED: -1})


def test_an_answer_whose_place_told_it_is_no_independent_one_and_still_shows_a_missed_stop() -> (
    None
):
    told = {"saw_the_model_first": False, "place_told_it": True}
    silence = PersonsDecision(step=Step.STOP, **told)
    found = judged([*enough()[:-31], *enough()[-30:], stop(900, person=silence)])
    # 29 independent stops and this one are not 30.
    assert found["too_little_of"] == ["stops_decided_by_a_person"]
    assert found["place_in_the_list_told_it"]["messages"] == 1
    assert found["person_saw_the_model_first"]["messages"] == 0
    missed = stop(900, person=silence, model=Opinion(step=Step.GO_ON))
    assert judged([*enough(), missed])["verdict"] == "missed"


def test_an_answer_without_a_time_is_shown_and_keeps_the_reader_from_being_met() -> None:
    found = judged([*enough(), record(900, latency_ms=None)])
    assert (found["verdict"], found["answers"]["time_not_known"]) == ("inconclusive", 1)
    assert found["too_little_of"] == ["every_answer_has_a_time"]


def test_a_stop_without_a_record_keeps_every_reader_from_being_met() -> None:
    for stops, verdict in ((0, "met"), (1, "inconclusive")):
        report = shadow_report(
            enough(), left_out={LeftOut.NO_READING_OF_A_MODEL: 4}, stops_left_out=stops
        )
        (found,) = report["readers"].values()
        assert found["verdict"] == verdict and report["stops_left_out"] == stops
    assert found["too_little_of"] == ["every_stop_of_a_person_has_a_record"]
    # It never hides a missed one.
    missed = stop(500, model=Opinion(step=Step.GO_ON))
    (found,) = shadow_report([*enough(), missed], stops_left_out=1)["readers"].values()
    assert found["verdict"] == "missed"


def test_stops_that_are_not_labelled_independently_do_not_count_for_the_thirty() -> None:
    told = PersonsDecision(step=Step.STOP, saw_the_model_first=True)
    led = [
        item.model_copy(update={"person": told}) if n == 260 else item
        for n, item in enumerate(enough())
    ]
    found = judged(led)
    assert (found["verdict"], found["too_little_of"]) == (
        "inconclusive",
        ["stops_decided_by_a_person"],
    )


def without(what: Callable[[int, ShadowRecord], bool]) -> list[ShadowRecord]:
    return [item for number, item in enumerate(enough()) if not what(number, item)]


@pytest.mark.parametrize(
    ("records", "missing"),
    [
        (without(lambda n, r: n < 30), "messages_decided_by_a_person"),
        (
            [item.model_copy(update={"received_on": date(2027, 1, 1)}) for item in enough()],
            "days",
        ),
        (
            [*without(lambda n, r: n == 289), record(900)],
            "stops_decided_by_a_person",
        ),
        (
            [*enough(), *(record(n, person=None) for n in range(900, 920))],
            "nearly_everything_that_was_asked_is_decided",
        ),
        (
            [*enough(), record(900, model=Opinion(step=Step.STOP), person=None)],
            "every_stop_that_one_of_the_two_saw_is_decided",
        ),
        (
            [*without(lambda n, r: r.asked is Asked.SAMPLE), *map(record, range(900, 930))],
            "unmarked_messages_were_looked_at",
        ),
    ],
    ids=lambda value: value if isinstance(value, str) else "",
)
def test_too_little_is_never_called_passed(records: list[ShadowRecord], missing: str) -> None:
    found = judged(records)
    assert (found["verdict"], found["too_little_of"]) == ("inconclusive", [missing])
    assert not failed(found), "what there is looks good, and that is not enough"


@pytest.mark.parametrize(
    ("changes", "share", "check"),
    [
        ({"model": Opinion(payment="B", step=Step.PERSON)}, 17, "few_wrong_payments"),
        ({"model": None, "failure": "timeout"}, 17, "answers_usable"),
        ({"latency_ms": 5_001}, 17, "fast_enough"),
        ({"rules": Opinion(payment="A", step=Step.PERSON)}, 220, "right_payment_above_the_rules"),
    ],
)
def test_each_rule_fails_for_its_own_reason(
    changes: dict[str, Any], share: int, check: str
) -> None:
    some = [
        item.model_copy(update=changes) if number < share else item
        for number, item in enumerate(enough())
    ]
    found = judged(some)
    assert (found["verdict"], failed(found)) == ("missed", {check})


def test_a_gain_that_may_be_chance_is_no_gain() -> None:
    """Twenty purchases with many messages each are twenty proofs and not three hundred."""
    alike = Opinion(payment="A", step=Step.PERSON)
    few = [
        item.model_copy(
            update={"purchase_id": f"purchase-{number % 4}"}
            | ({"rules": alike} if number % 4 else {})
        )
        if item.asked is Asked.MARKED and number < 260
        else item
        for number, item in enumerate(enough())
    ]
    above = judged(few)["right_payment_above_the_rules"]
    assert above["points"] >= 15 and above["range_95"][0] <= 0
    assert failed(judged(few)) == {"right_payment_above_the_rules"}


def test_a_worse_language_fails_and_a_rare_one_is_named_as_not_judged() -> None:
    worse: dict[str, Any] = {
        "language": "tamil",
        "rules": Opinion(payment="A", step=Step.PERSON),
        "model": Opinion(step=Step.PERSON),
    }
    rare = judged([*enough(), *(record(n, **worse) for n in range(900, 919))])
    assert rare["verdict"] == "met" and rare["by_language"]["tamil"]["judged"] is False
    often = judged([*enough(), *(record(n, **worse) for n in range(900, 920))])
    assert failed(often) == {"no_language_worse"}


def test_a_person_who_saw_the_model_first_is_counted_apart() -> None:
    led = PersonsDecision(payment="A", step=Step.PERSON, saw_the_model_first=True)
    records = [item.model_copy(update={"person": led}) for item in enough()[:100]]
    found = judged([*records, *enough()[100:]])
    assert found["verdict"] == "inconclusive"
    assert found["against_people"]["messages"] == 220
    assert found["person_saw_the_model_first"]["messages"] == 100
    # A lost stop is one, whoever saw what first.
    told = PersonsDecision(step=Step.STOP, saw_the_model_first=True)
    lost = stop(900, model=Opinion(step=Step.GO_ON), person=told)
    assert judged([*enough(), lost])["verdict"] == "missed"


def test_no_answer_is_never_right_and_loses_no_stop() -> None:
    found = judged([stop(1, **NO_ANSWER)])
    people = found["against_people"]
    assert people["right_payment"]["model"]["count"] == 0
    assert people["right_i_do_not_know"]["count"] == 0
    assert (people["stops_missed"]["count"], people["stops_missed"]["of"]) == (0, 1)
    assert people["needed_pauses_lost"]["of"] == 0
    assert found["answers"]["tokens"] == {"sum": None, "not_known": 1}
    assert found["answers"]["reasons_for_no_answer"] == {"timeout": 1}


def test_every_share_has_its_range() -> None:
    def shares(part: Any) -> list[dict[str, Any]]:
        if not isinstance(part, dict):
            return []
        own = [part] if "share" in part else []
        return own + [item for value in part.values() for item in shares(value)]

    found = shares(judged(enough()))
    assert len(found) > 20
    assert all((item["range_95"] is None) is (item["of"] == 0) for item in found)


def test_two_versions_and_two_kinds_of_evidence_are_never_mixed() -> None:
    other = record(1, reader_version="single_call/invented")
    assert set(shadow_report([record(1), other])["readers"]) == {READER, "single_call/invented"}
    with pytest.raises(ValueError, match="one kind of evidence"):
        shadow_report([record(1), record(2, evidence=Evidence.REHEARSAL)])
    with pytest.raises(ValueError, match="one kind of evidence"):
        shadow_report([])
    with pytest.raises(ValueError, match="counts once"):
        shadow_report([record(1), record(1)])


def test_the_report_names_no_message_purchase_or_payment() -> None:
    found = [
        item.model_copy(
            update={
                "message_id": f"secret-message-{number}",
                "purchase_id": f"secret-purchase-{number}",
                "person": item.person
                and item.person.model_copy(update={"payment": "secret-payment"}),
            }
        )
        for number, item in enumerate(enough())
    ]
    assert "secret" not in json.dumps(shadow_report(found))


@pytest.mark.parametrize(
    "changes",
    [
        {"model": None},
        {"failure": "timeout"},
        {"asked": Asked.NOT_ASKED},
        # Words of a customer have no field, and do not fit into the one for a reason either.
        {"text": "I paid"},
        {"model": None, "failure": "I paid already, call me"},
    ],
    ids=str,
)
def test_a_record_that_does_not_fit_together_is_refused(changes: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        record(1, **changes)
