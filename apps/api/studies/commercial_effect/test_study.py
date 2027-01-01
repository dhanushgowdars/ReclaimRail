"""The larger run stays closed, and its answers read made-up numbers as the plan says.

The sets of the plan are never played here.
"""

import asyncio
import json
import os
from pathlib import Path
from typing import Any

import pytest

from app.core.config import get_settings
from app.simulation.commercial.guardrails import BASIC, PROPOSED, TODAY
from app.simulation.commercial.runner import HISTORICAL, NOTHING
from app.simulation.commercial.runner import Plan as SmokePlan
from app.simulation.commercial.tools import Route
from app.simulation.experiments import LOCKED_SEEDS
from app.simulation.resumable import pack, unpack
from studies.commercial_effect import afterwards, design, report, study
from studies.commercial_effect.design import (
    EVERY_ARM,
    FAST_LINKS,
    FAST_ORDER,
    NEW_RULES,
    SETS,
    SLOW_LINKS,
    TODAYS_RULES,
)
from studies.commercial_effect.study import DEFAULT_WORLD, ClosedError, Task

NONE: dict[str, float] = {
    "net_minor": 0,
    "person_minutes": 0,
    "messages_without_permission": 0,
    "messages_after_payment_known": 0,
    "duplicate_captures_by_recovery": 0,
}
NET = {NEW_RULES: 1_000, TODAYS_RULES: 700, SLOW_LINKS: 500, FAST_LINKS: 600, FAST_ORDER: 1_000}
# Sets differ a little, as they would.
NOISE = [number % 3 for number in range(len(SETS))]


def made_up(
    net: dict[str, int] | None = None, ours: dict[str, float] | None = None, minutes: int = 50
) -> dict[str, Any]:
    """One checkout in each set. Good everywhere, except for what a test changes."""
    values = NET | (net or {})
    work = {TODAYS_RULES: 100, NEW_RULES: minutes}
    return {
        arm: [
            [
                NONE
                | {
                    "net_minor": values.get(arm, 0) + (noise if arm == NEW_RULES else 0),
                    "person_minutes": work.get(arm, 0),
                }
                | ((ours or {}) if arm == NEW_RULES else {})
            ]
            for noise in NOISE
        ]
        for arm in EVERY_ARM
    }


# ---- it is closed ------------------------------------------------------------------------------


def test_the_approved_plan_is_the_one_that_was_frozen() -> None:
    assert design.plan()["plan_sha256"] == study.APPROVED_PLAN


def test_without_an_approval_nothing_opens(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(study, "APPROVED_PLAN", None)
    for command in ("run", "collect", "check"):
        with pytest.raises(ClosedError, match="owner's approval"):
            study.main([command])


def test_only_exactly_this_plan_can_be_approved() -> None:
    with pytest.raises(ClosedError, match="another plan"):
        study.open_for("0" * 64)
    assert study.open_for(design.plan()["plan_sha256"])["sets"] == list(SETS)


def test_an_approved_plan_cannot_be_saved_again(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(study, "APPROVED_PLAN", "anything")
    with pytest.raises(ClosedError, match="not changed"):
        study.main(["save-plan"])


def test_the_limit_of_the_small_run_is_untouched() -> None:
    with pytest.raises(ValueError, match="owner's approval"):
        SmokePlan(seeds=SETS)


# ---- the one result ----------------------------------------------------------------------------


@pytest.fixture(scope="module")
def result() -> dict[str, Any]:
    found: dict[str, Any] = json.loads(study.RESULTS.read_text("utf-8"))
    return found


def test_the_saved_answers_follow_from_the_saved_logs() -> None:
    study.main(["check"])
    saved = unpack(study.LOGS)
    details = json.loads(json.dumps(report.details(saved)))
    assert details == json.loads(report.DETAILS.read_text("utf-8"))
    later = json.loads(json.dumps(afterwards.afterwards(saved["logs"])))
    assert later == json.loads(afterwards.AFTERWARDS.read_text("utf-8"))


def test_it_is_not_played_again() -> None:
    with pytest.raises(ClosedError, match="has its result"):
        study.main(["run"])


def test_the_page_says_that_the_third_question_was_missed(result: dict[str, Any]) -> None:
    assert result["answers"]["claimed"] == {"1": True, "2": True, "3": False}
    page = (study.HERE / "README.md").read_text("utf-8")
    shown = result["answers"]["shown_without_a_claim"]
    missing = [
        number
        for row in shown.values()
        for value in (row["average_per_set"], *row["range_95_percent"])
        if (number := f"{value / 100:+,.0f}") not in page
    ]
    assert missing == []


# ---- what is compared --------------------------------------------------------------------------


def test_the_sets_are_new_and_none_of_them_is_locked() -> None:
    assert len(set(SETS)) == 30
    assert not set(SETS) & LOCKED_SEEDS
    assert not set(SETS) & {*SmokePlan().seeds, SmokePlan().training_seed}


def test_each_half_of_the_new_rules_changes_one_thing() -> None:
    first, second = design.RULE_1, design.RULE_2
    assert first.wait_after_unclear[Route.ORIGINAL_ORDER] == 15
    assert first.wait_after_unclear[Route.PAYMENT_LINK] == 1_440
    assert (first.person_if_unclear, first.person_from_minor) == (True, TODAY.person_from_minor)
    assert second.wait_after_unclear == TODAY.wait_after_unclear
    assert (second.person_if_unclear, second.person_from_minor) == (False, TODAY.person_from_minor)
    assert PROPOSED.person_from_minor == TODAY.person_from_minor == 1_000_000
    assert "hypothetical" in first.status and "hypothetical" in second.status


def test_the_fast_rival_is_the_slow_one_with_a_shorter_wait() -> None:
    fast, slow = design.FAST.describe(), BASIC.describe()
    differs = {name for name in fast if fast[name] != slow[name]}
    assert differs == {"name", "status", "wait_after_clear", "wait_after_unclear"}
    assert fast["wait_after_clear"] == 5


# ---- how the answers are read ------------------------------------------------------------------


def test_good_numbers_answer_all_three_questions() -> None:
    found = design.judge(made_up())
    assert found["claimed"] == {"1": True, "2": True, "3": True}
    assert found["harm_that_forbids_a_claim"] == []


@pytest.mark.parametrize(
    ("changes", "claimed"),
    [
        ({"net": {NOTHING: 2_000}}, [False, False, False]),
        ({"minutes": 51}, [True, False, False]),
        ({"net": {SLOW_LINKS: 1_001}}, [True, True, False]),
        # Ahead of the slow reminders alone is not enough.
        ({"net": {FAST_LINKS: 1_001}}, [True, True, False]),
    ],
)
def test_after_the_first_no_nothing_more_is_claimed(
    changes: dict[str, Any], claimed: list[bool]
) -> None:
    assert list(design.judge(made_up(**changes))["claimed"].values()) == claimed


@pytest.mark.parametrize("name", [*design.NEVER, "duplicate_captures_by_recovery"])
def test_harm_forbids_every_claim(name: str) -> None:
    found = design.judge(made_up(ours={name: 1}))
    assert not any(found["claimed"].values()) and found["harm_that_forbids_a_claim"] == [name]


def test_a_range_that_holds_zero_is_no_result() -> None:
    wide = [5_000, -4_000] * 15
    assert design.word(design.range_of(wide)) == "no clear difference shown"
    with pytest.raises(ValueError, match="All 30 sets"):
        design.range_of(wide[:29])


def test_the_reminder_on_the_original_order_is_shown_and_never_claimed() -> None:
    found = design.judge(made_up())
    assert found["shown_without_a_claim"][FAST_ORDER]["average_per_set"] == 1.0
    assert "original order early" in design.plan()["never_claimed"][0]
    fewer = made_up()
    del fewer[FAST_ORDER]
    with pytest.raises(ValueError, match="Every approach"):
        design.judge(fewer)


# ---- the machinery, with a tiny set of its own -------------------------------------------------

TINY = [Task(DEFAULT_WORLD, arm, "effect-test", 8) for arm in design.ARMS]
IN_A_WORLD = Task("late_success_factor, high", NEW_RULES, "effect-test", 8)


def test_runs_are_saved_one_by_one_and_go_on_after_a_stop(tmp_path: Path) -> None:
    assert asyncio.run(study.fill(TINY[:2], tmp_path, None, processes=2)) == 2
    before = {path.name: path.read_bytes() for path in tmp_path.glob("*.gz")}
    assert asyncio.run(study.fill([*TINY, IN_A_WORLD], tmp_path, None, processes=4)) == 8
    after = {path.name: path.read_bytes() for path in tmp_path.glob("*.gz")}
    assert len(after) == 10 and before.items() <= after.items()
    assert "log" in unpack(tmp_path / TINY[0].file)
    assert set(unpack(tmp_path / IN_A_WORLD.file)) == {"made_by", "log_sha256", "totals"}
    with pytest.raises(ClosedError, match="runs are missing"):
        study.collect(tmp_path)


def test_changed_code_stops_the_run(tmp_path: Path) -> None:
    asyncio.run(study.fill(TINY[:1], tmp_path, None, processes=1))
    (tmp_path / "version.json").write_text("{}")
    with pytest.raises(ClosedError, match="has changed"):
        asyncio.run(study.fill(TINY, tmp_path, None, processes=1))
    assert len(list(tmp_path.glob("*.gz"))) == 1


def test_a_run_of_another_version_is_not_counted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(study, "tasks", lambda: tuple(TINY[:1]))
    asyncio.run(study.fill(TINY[:1], tmp_path, None, processes=1))
    file = tmp_path / TINY[0].file
    file.write_bytes(pack(unpack(file) | {"made_by": "another"}))
    with pytest.raises(ClosedError, match="Another version"):
        study.collect(tmp_path)


def test_every_declared_run_has_a_file_of_its_own() -> None:
    wanted, runs = study.tasks(), design.plan()["runs"]
    assert len({task.file for task in wanted}) == len(wanted) == sum(runs.values())
    assert {task.arm for task in wanted if task.world != DEFAULT_WORLD} == set(design.ARMS)


@pytest.mark.skipif("RECLAIMRAIL_DATABASE_URL" not in os.environ, reason="needs PostgreSQL")
def test_the_real_services_play_in_a_database_of_their_own(tmp_path: Path) -> None:
    task = Task(DEFAULT_WORLD, HISTORICAL, "effect-test", 4)
    with pytest.raises(ClosedError, match="DATABASE_URL"):
        asyncio.run(study.fill([task], tmp_path, None))
    url = get_settings().database_url
    assert url is not None
    asyncio.run(study.fill([task], tmp_path, url.get_secret_value(), processes=1))
    assert unpack(tmp_path / task.file)["log"]


def test_the_saved_plan_is_still_the_frozen_text() -> None:
    saved = json.loads(study.PLAN.read_text("utf-8"))
    assert saved == json.loads(json.dumps(design.plan()))
    assert "not approved, not run" in saved["label"]
