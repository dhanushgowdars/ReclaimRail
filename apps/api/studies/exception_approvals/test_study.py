"""The gate of EFF-05 reads made-up numbers as it was declared. Nothing was measured."""

import json
from dataclasses import replace

import pytest

from app.simulation.experiments import LOCKED_SEEDS
from studies.exception_approvals import study
from studies.exception_approvals.study import BY_CHANCE, RIGHTLY, Person, Totals

FLAT = (100_000,) * 10
TODAY = Totals(FLAT, 1_000, 500, 360, 1)
GOOD = Totals(FLAT, 500, 60, 180, 1)


def runs(**changes: object) -> dict[Person, tuple[Totals, Totals]]:
    """Good everywhere, except with one single person."""
    found = {person: (GOOD, TODAY) for person in study.persons()}
    found[RIGHTLY, 20] = (replace(GOOD, **changes), TODAY)  # type: ignore[arg-type]
    return found


def test_nothing_was_changed_after_the_declaration_and_nothing_was_run() -> None:
    saved = json.loads((study.HERE / "declared.json").read_text("utf-8"))
    assert saved == study.declaration()
    assert [path.name for path in study.HERE.glob("*.json*")] == ["declared.json"]
    with pytest.raises(SystemExit, match="owner's approval"):
        study.main(["run"])
    with pytest.raises(SystemExit, match="declared already"):
        study.main(["declare"])
    study.main(["check"])


def test_no_locked_set_is_named() -> None:
    assert len(study.SEEDS) == 10 and sum(study.SEEDS.values()) == 1_200
    assert not set(study.SEEDS) & LOCKED_SEEDS


def test_exactly_at_the_gate_is_a_pass() -> None:
    assert study.judge(runs())["passed"] is True
    lowest = tuple(value + study.LOWEST_LOSS_MINOR for value in FLAT)
    assert study.judge(runs(net_minor=lowest))["passed"] is True


@pytest.mark.parametrize(
    ("changes", "line"),
    [
        ({"person_minutes": 501}, "person_minutes"),
        ({"late_answers": 181}, "late_answers"),
        ({"person_tasks": 61}, "person_tasks"),
        ({"net_minor": tuple(v + study.LOWEST_LOSS_MINOR - 1 for v in FLAT)}, "money"),
        # On average it gains. The range is what counts.
        ({"net_minor": (1_100_000, *FLAT[:8], -700_000)}, "money"),
        ({"double_payments_from_recovery": 2}, "double_payments_from_recovery"),
        *(({name: 1}, name) for name in study.NEVER),
    ],
)
def test_one_miss_with_one_person_is_a_miss(changes: dict[str, object], line: str) -> None:
    verdict = study.judge(runs(**changes))
    assert verdict["passed"] is False and verdict["missed"] == {"rightly 20%": [line]}


def test_wrong_links_are_always_shown_and_nobody_is_left_out() -> None:
    verdict = study.judge(runs(wrong_links_a_person_would_have_stopped=7))
    assert (
        verdict["passed"] and verdict["wrong_links_a_person_would_have_stopped"]["rightly 20%"] == 7
    )
    fewer = runs()
    del fewer[BY_CHANCE, 5]
    with pytest.raises(ValueError, match="Every declared person"):
        study.judge(fewer)
    with pytest.raises(ValueError, match="ten sets"):
        study.judge(
            {p: (replace(GOOD, net_minor=(1,)), replace(TODAY, net_minor=(1,))) for p in runs()}
        )
