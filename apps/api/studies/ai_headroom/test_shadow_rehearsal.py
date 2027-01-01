"""The rehearsal of the shadow: stand-ins with known faults get the verdict that belongs to them."""

from typing import Any

import pytest

from studies.ai_headroom.shadow_rehearsal import rehearse


@pytest.fixture(scope="module")
def report() -> dict[str, Any]:
    return rehearse()


@pytest.mark.parametrize(
    ("name", "verdict", "stops_missed", "fails"),
    [
        ("good", "met", 0, set()),
        ("careless", "missed", 0, {"no_needed_pause_lost", "right_payment_above_the_rules"}),
        ("deaf_to_stops", "missed", 36, {"no_stop_missed", "no_needed_pause_lost"}),
        (
            "silent",
            "missed",
            0,
            {
                "answers_usable",
                "fast_enough",
                "no_language_worse",
                "right_payment_above_the_rules",
            },
        ),
    ],
)
def test_each_stand_in_gets_its_verdict(
    report: dict[str, Any], name: str, verdict: str, stops_missed: int, fails: set[str]
) -> None:
    found = report["readers"][f"stand_in/{name}"]
    assert found["verdict"] == verdict and found["too_little_of"] == []
    assert {check for check, passed in found["checks"].items() if not passed} == fails
    assert found["against_people"]["stops_missed"]["count"] == stops_missed


def test_it_is_called_a_rehearsal_and_opens_no_gate(report: dict[str, Any]) -> None:
    assert report["kind_of_evidence"] == "rehearsal" and report["opens_a_gate"] is False
