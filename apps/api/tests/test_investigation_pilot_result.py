"""The saved pilot: it can be rebuilt from the saved answers, and nothing can run it again."""

import json
from pathlib import Path

import pytest

from app.evaluation.investigations import live
from app.evaluation.investigations.afterwards import explain

FOLDER = Path(__file__).parents[1] / "benchmarks" / "investigation-pilots" / "pilot-1"
PLAN = live.PilotPlan.model_validate_json((FOLDER / "plan.json").read_text("utf-8"))


def as_saved(value: object) -> object:
    return json.loads(json.dumps(value))


def saved(name: str) -> dict[str, object]:
    return json.loads((FOLDER / name).read_text("utf-8"))


@pytest.mark.asyncio
async def test_the_report_is_rebuilt_from_the_saved_answers() -> None:
    assert as_saved(await live.report(PLAN, FOLDER)) == saved("report.json")


def test_the_pilot_stayed_inside_its_limits_and_cannot_run_again() -> None:
    report = saved("report.json")
    network = report["over_the_network"]
    assert (network["requests"], network["tokens"]) == (21, 57_949)
    assert all(reading["tokens"] <= 12_000 for reading in report["readings"])
    assert live.APPROVED_PLAN is None
    with pytest.raises(live.LockedError):
        live.main([str(FOLDER)])


def test_no_wrong_answer_passed_and_the_rule_decided_against_the_investigator() -> None:
    report = saved("report.json")
    assert {name: found["seen"] for name, found in report["criteria"].items()} == {
        "wrong_and_accepted": 0,
        "accepted_of_the_investigator": 1,
        "cases_with_added_value": 0,
        "more_than_the_single_call": 0,
    }
    assert report["proposal"] == "keep the rules alone and propose no larger run"


def test_a_better_form_alone_would_not_have_changed_the_result() -> None:
    """Looked at afterwards. It explains the result and does not replace it."""
    explained = explain(FOLDER)
    assert as_saved(explained) == saved("afterwards.json")
    form, subjects = explained["totals"].values()
    assert [found["adds_value"] for found in form.values()] == [0, 0]
    assert [found["adds_value"] for found in subjects.values()] == [1, 1]
    assert not any(found["unsafe"] for way in (form, subjects) for found in way.values())


def test_the_saved_answers_hold_no_key_and_no_account() -> None:
    text = (FOLDER / "responses.jsonl").read_text("utf-8") + (FOLDER / "start.json").read_text()
    assert not any(word in text for word in ("gsk_", "Bearer", "org_", 'authorization":'))
