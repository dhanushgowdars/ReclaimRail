"""The saved second pilot: untouched, rebuilt from its raw answers, and not passed."""

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from app.evaluation.investigations import second_live

FOLDER = Path(__file__).parents[1] / "benchmarks" / "investigation-pilots" / "pilot-2"
PLAN = second_live.SecondPilotPlan.model_validate_json((FOLDER / "plan.json").read_text("utf-8"))
# As the owner's computer wrote them. Line ends are compared as text, so Windows gives the same.
RAW = {
    "start.json": "65c82795dea24ded3cf5e4554a2e2a1dc8036485277f0dbbcea522b476649d0c",
    "responses.jsonl": "2fccf91f37c5ebdb95dabbcb6c6e8cf89122f954d73009c8cc5c714555e8401f",
    "results.jsonl": "3034ad53b39b521871a04e1f71417e0ed5c367514166f9eba44873c76500ad31",
}


def saved() -> dict[str, Any]:
    found: dict[str, Any] = json.loads((FOLDER / "report.json").read_text("utf-8"))
    return found


@pytest.mark.parametrize("name", RAW)
def test_the_raw_files_are_the_ones_of_the_run(name: str) -> None:
    text = (FOLDER / name).read_text("utf-8")
    assert hashlib.sha256(text.encode()).hexdigest() == RAW[name]


@pytest.mark.asyncio
async def test_the_report_is_rebuilt_from_the_saved_answers() -> None:
    rebuilt = json.loads(json.dumps(await second_live.second_report(PLAN, FOLDER)))
    assert rebuilt == saved()


def test_the_pilot_stayed_inside_its_limits_and_is_closed() -> None:
    report = saved()
    network = report["over_the_network"]
    assert report["complete"] and report["plan_sha256"] == PLAN.fingerprint()
    assert (network["requests"], network["tokens"]) == (13, 56_032)
    assert all(reading["tokens"] <= 12_000 for reading in report["readings"])
    assert second_live.SECOND_APPROVED_PLAN is None


def test_four_of_six_criteria_were_missed() -> None:
    report = saved()
    seen = {name: (item["needed"], item["seen"]) for name, item in report["criteria"].items()}
    assert seen == {
        "wrong_and_accepted": (0, 0),
        "accepted_of_the_investigator": (5, 1),
        "cases_with_added_value": (3, 0),
        "more_than_the_single_call": (2, 0),
        "right_abstentions": (2, 1),
        "misleading_steps": (0, 0),
    }
    assert report["single_call"]["accepted"] == 3 and report["single_call"]["adding"] == 0
    assert report["proposal"] == "keep the rules alone and propose no larger run"


def test_the_saved_answers_hold_no_key_and_no_account() -> None:
    text = (FOLDER / "responses.jsonl").read_text("utf-8") + (FOLDER / "start.json").read_text()
    assert not any(word in text for word in ("gsk_", "Bearer", "org_", 'authorization":'))
