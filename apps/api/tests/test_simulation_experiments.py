"""The breakdown of a result, the declared experiments and runs that can be continued."""

import asyncio
import json
from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from app.domain.payments import failures, uncertain_failure_hold_end
from app.simulation import breakdown, experiments, resumable
from app.simulation.breakdown import LostBecause, gap_lines, person_tasks, summarize
from app.simulation.experiments import (
    ACCEPTED_LATE_CHANCE,
    CONTROL,
    DIAGNOSIS,
    RIVALS,
    TIMING,
    Candidate,
    Experiment,
    highest_late_chance,
    hold_by_reason,
    judge_timing,
)
from app.simulation.purchases import SPLIT_SEEDS, Split, build_purchases
from app.simulation.resumable import SavedRunError, Task, describe_progress, load_run
from app.simulation.runner import RunResult, digest
from app.simulation.scoring import CaseScore, score_cases
from app.simulation.versions import read_logs

RESULTS = resumable.RESULTS
PRIMARY = {"hold_hours": 24.0, "settle_minutes": 1.0, "reminder": 1.0}


# --- The breakdown adds up. --------------------------------------------------------------


@pytest.fixture(scope="module")
def saved_runs() -> list[dict[str, Any]]:
    runs: list[dict[str, Any]] = read_logs(RESULTS / "v2" / "development-logs.json.gz")["new"][
        "runs"
    ]
    return runs


@pytest.mark.parametrize(("rival", "gap"), [("simple_rules", -2_535_875), ("basic_agent", None)])
def test_the_parts_add_up_to_the_saved_difference(
    saved_runs: list[dict[str, Any]], rival: str, gap: int | None
) -> None:
    ours = {
        run["seed"]: run
        for run in saved_runs
        if run["approach"] == "reclaimrail" and run["settings"] == PRIMARY
    }
    theirs = {run["seed"]: run for run in saved_runs if run["approach"] == rival}
    lines, difference = [], 0
    for seed, run in ours.items():
        purchases = build_purchases(seed, run["size"])
        lines += gap_lines(purchases, run["log"], theirs[seed]["log"], hold_minutes=1440)
        difference += sum(case.net_minor for case in score_cases(purchases, run["log"]))
        difference -= sum(case.net_minor for case in score_cases(purchases, theirs[seed]["log"]))
    result = summarize(lines)

    assert result["net_minor"] == difference == (gap if gap is not None else difference)
    assert difference == sum(
        result[f"{part}_minor"] for part in ("sales", "fees", "messages", "person", "complaints")
    )
    assert result["sales_minor"] == sum(cause["sales_minor"] for cause in result["causes"].values())
    assert sum(result["net_by_kind_minor"].values()) == difference


def test_a_lost_customer_gets_the_first_cause_that_applies() -> None:
    purchase = build_purchases("scratch-breakdown", 1).purchases[0]
    checkout = replace(
        purchase.checkout,
        failed_at=100.0,
        contact_allowed=True,
        error_code="GATEWAY_ERROR",
        error_reason="payment_timed_out",
    )

    def why(gives_up_after: float, *log: tuple[float, str], **changed: Any) -> LostBecause:
        item = replace(
            purchase,
            checkout=replace(checkout, **changed),
            hidden=replace(purchase.hidden, gives_up_after=gives_up_after),
        )
        entries = [
            {"at": at, "what": "person_worked", "task": what}
            if what == "approval"
            else {"at": at, "what": what}
            for at, what in log
        ]
        return breakdown.why_lost(item, entries, hold_minutes=1440)

    assert why(500) is LostBecause.WAITED_FOR_BANK
    assert why(1500, (1700, "approval"), (1701, "message_sent")) is LostBecause.WAITED_FOR_PERSON
    assert why(1500) is LostBecause.LINK_TROUBLE
    assert why(3000, (1700, "message_sent")) is LostBecause.NOT_ANSWERED
    assert why(3000, (1700, "message_sent"), (1900, "customer_annoyed")) is LostBecause.ANNOYED
    assert why(500, contact_allowed=False) is LostBecause.NO_PERMISSION
    clear = {"error_code": "BAD_REQUEST_ERROR", "error_reason": "incorrect_pin"}
    assert why(30, (200, "approval"), **clear) is LostBecause.WAITED_FOR_PERSON


def test_every_task_of_the_person_is_counted_once(saved_runs: list[dict[str, Any]]) -> None:
    tasks = [
        task
        for run in saved_runs
        if run["approach"] == "reclaimrail" and run["settings"] == PRIMARY
        for task in person_tasks(build_purchases(run["seed"], run["size"]), run["log"])
    ]
    assert len(tasks) == sum(breakdown.count_tasks(tasks).values()) == 132


# --- Another hold can be tried, and the product has none. --------------------------------


def test_the_product_waits_24_hours_after_every_uncertain_failure() -> None:
    assert failures.UNCERTAIN_FAILURE_HOLD_BY_REASON == {}
    assert {
        failures.uncertain_failure_hold(reason) for reason in failures.UNCERTAIN_ERROR_REASONS
    } == {timedelta(hours=24)}


def test_a_shorter_hold_for_one_reason_never_shortens_another() -> None:
    first = datetime(2026, 12, 1, tzinfo=UTC)
    outage = ("GATEWAY_ERROR", "bank_not_available", first + timedelta(hours=1))
    timeout = ("BAD_REQUEST_ERROR", "payment_timed_out", first)
    wrong_pin = ("BAD_REQUEST_ERROR", "incorrect_pin", first)

    with hold_by_reason({"bank_not_available": 10}):
        assert uncertain_failure_hold_end([outage]) == first + timedelta(hours=11)
        assert uncertain_failure_hold_end([outage, timeout]) == first + timedelta(hours=24)
        assert uncertain_failure_hold_end([wrong_pin]) is None
    assert uncertain_failure_hold_end([outage]) == first + timedelta(hours=25)
    with pytest.raises(ValueError, match="incorrect_pin"), hold_by_reason({"incorrect_pin": 1}):
        pass


# --- An experiment is fixed before it is played. ------------------------------------------


def test_no_experiment_may_open_a_closed_set() -> None:
    for split in (Split.FINAL, Split.AFTER_AI):
        with pytest.raises(ValueError, match="stay closed"):
            Experiment("peek", "", {SPLIT_SEEDS[split][0]: 1}, RIVALS, ())
    used = set(DIAGNOSIS.seeds) | {f"development-2026-12-{number}" for number in range(1, 6)}
    assert not used & set(TIMING.seeds), "timing needs purchases nobody has seen"


def test_only_the_waiting_time_differs_between_the_policies() -> None:
    policies = [item for item in TIMING.candidates if item.approach == "reclaimrail"]
    assert {item.settings["settle_minutes"] for item in policies} == {1.0}
    assert not any(item.person_at_once for item in policies)
    assert TIMING.candidate(CONTROL).settings == PRIMARY
    assert highest_late_chance(TIMING.candidate(CONTROL)) <= ACCEPTED_LATE_CHANCE


def test_waiting_longer_leaves_fewer_late_successes() -> None:
    a = experiments.DEFAULT_ASSUMPTIONS
    chances = [
        experiments.late_success_chance(hours, 0.35, a) for hours in (0.001, 1, 6, 24, 48, 72)
    ]
    assert chances[0] == pytest.approx(0.35)
    assert chances == sorted(chances, reverse=True)
    assert chances[-1] == 0


def _case(number: int, net: int, **changed: Any) -> CaseScore:
    empty = {name: 0 for name in CaseScore.__dataclass_fields__}
    return CaseScore(**empty | {"purchase": number, "kind": "clear", "net_minor": net} | changed)


def _judge(name: str, change: Any, problems: Mapping[str, int] | None = None) -> dict[str, Any]:
    """Every policy earns 100 on five purchases of each set; ``change`` edits one policy."""
    scores: dict[tuple[str, str], list[CaseScore]] = {
        (candidate.name, seed): [_case(number, 100) for number in range(5)]
        for candidate in TIMING.candidates
        for seed in TIMING.seeds
    }
    for index, seed in enumerate(TIMING.seeds):
        scores[name, seed] = change(index, scores[name, seed])
    none = {candidate.name: 0 for candidate in TIMING.candidates}
    verdict: dict[str, Any] = judge_timing(scores, none | dict(problems or {}))[name]
    return verdict


LONGER = "Longer: 48 h"
SHORTER = "Shorter for all: 6 h"


def _first(cases: list[CaseScore], **changed: Any) -> list[CaseScore]:
    return [replace(cases[0], **changed), *cases[1:]]


def test_money_never_buys_safety() -> None:
    rich = 1_000_000
    for change in (
        {"double_payments_from_recovery": 1},
        {"messages_after_payment": 1},
        {"messages_without_permission": 1},
    ):
        verdict = _judge(LONGER, lambda _, cases, c=change: _first(cases, net_minor=rich, **c))
        assert verdict["verdict"] == "not safe"
    earning = _judge(LONGER, lambda _, cases: _first(cases, net_minor=rich), {LONGER: 1})
    assert earning["verdict"] == "not safe"
    # Six hours is out by calculation, even in a run where nothing went wrong.
    assert _judge(SHORTER, lambda _, cases: _first(cases, net_minor=rich))["verdict"] == "not safe"


def test_a_gain_must_repeat_and_not_hang_on_three_purchases() -> None:
    assert _judge(LONGER, lambda _, cases: cases)["verdict"] == "no proven gain"
    assert _judge(LONGER, lambda _, cases: _first(cases, net_minor=200))["verdict"] == "better"
    six_sets = _judge(LONGER, lambda i, cases: _first(cases, net_minor=200) if i < 6 else cases)
    assert six_sets["verdict"] == "no proven gain"
    # Three big sales hide a small loss everywhere else.
    lucky = _judge(
        LONGER,
        lambda i, cases: [
            replace(case, net_minor=90_000 if i < 3 and case.purchase == 0 else 99)
            for case in cases
        ],
    )
    assert lucky["against_current"]["total_minor"] > 0
    assert lucky["verdict"] == "no proven gain"


@pytest.mark.parametrize("name", [DIAGNOSIS.name, TIMING.name])
def test_the_saved_experiment_is_what_was_declared_and_rebuilds(name: str) -> None:
    assert resumable.check(experiments.EXPERIMENTS[name]).startswith("OK")


# --- A stopped run continues. ---------------------------------------------------------------

SMALL = Experiment("small", "", {"scratch-1": 4, "scratch-2": 4}, RIVALS[:2], ())


@pytest.fixture
def small(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[Task]:
    """The small experiment played in this process. Returns the runs that were played."""
    monkeypatch.setattr(resumable, "RESULTS", tmp_path / "results")
    resumable.declare(SMALL)
    played: list[Task] = []

    async def run_task(experiment: Experiment, task: Task, folder: Path) -> str | None:
        played.append(task)
        result: RunResult = await experiments.play(
            experiment.candidate(task.candidate), task.seed, task.size, None
        )
        content = {
            "candidate": task.candidate,
            "seed": task.seed,
            "size": task.size,
            "version": resumable.wanted_version(experiment),
            "log": list(result.log),
            "log_sha256": result.log_sha256,
            "problems": [],
        }
        resumable.write_whole(folder / task.file, resumable.pack(content))
        return None

    monkeypatch.setattr(resumable, "run_task", run_task)
    return played


def _play(folder: Path) -> resumable.Progress:
    return asyncio.run(resumable.run(SMALL, folder, 2))


def test_finished_runs_are_used_again_and_only_missing_ones_are_played(
    small: list[Task], tmp_path: Path
) -> None:
    folder = tmp_path / "runs"
    assert (_play(folder).done, len(small)) == (4, 4)
    small.clear()
    assert (_play(folder).reused, small) == (4, [])

    lost, broken, *_ = resumable.tasks_of(SMALL)
    (folder / lost.file).unlink()
    half = (folder / broken.file).read_bytes()[:50]
    (folder / broken.file).write_bytes(half)
    progress = _play(folder)

    assert {task.file for task in small} == {lost.file, broken.file}
    assert (progress.done, progress.reused, progress.failed) == (4, 2, [])
    assert (folder / f"{broken.file}.damaged").read_bytes() == half
    assert not list(folder.glob("*.partial"))


def test_a_changed_log_is_played_again_and_other_code_is_refused(
    small: list[Task], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "runs"
    _play(folder)
    task = resumable.tasks_of(SMALL)[0]
    saved = resumable.unpack(folder / task.file)
    saved["log"][0]["at"] += 1
    resumable.write_whole(folder / task.file, resumable.pack(saved))
    wanted = resumable.wanted_version(SMALL)
    assert load_run(folder / task.file, task, wanted) is None

    small.clear()
    _play(folder)
    assert small == [task]
    monkeypatch.setattr(resumable, "product_hash", lambda: "another version")
    with pytest.raises(SavedRunError, match="product_code_sha256"):
        _play(folder)
    assert len(small) == 1


def test_nothing_is_played_before_or_against_the_declaration(
    small: list[Task], tmp_path: Path
) -> None:
    changed = replace(SMALL, rules=("another rule",))
    with pytest.raises(SavedRunError, match="not what was declared"):
        asyncio.run(resumable.run(changed, tmp_path / "runs", 1))
    with pytest.raises(SavedRunError, match="Declare"):
        asyncio.run(resumable.run(replace(SMALL, name="other"), tmp_path / "runs", 1))
    with pytest.raises(SystemExit, match="declared"):
        resumable.declare(SMALL)
    assert small == []


def test_a_failed_run_is_named_and_the_others_still_finish(
    small: list[Task], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    works, tries = resumable.run_task, []

    async def sometimes(experiment: Experiment, task: Task, folder: Path) -> str | None:
        if task.seed == "scratch-1" and task.candidate == "Do nothing":
            tries.append(task)
            return "process died"
        return await works(experiment, task, folder)

    monkeypatch.setattr(resumable, "run_task", sometimes)
    progress = _play(tmp_path / "runs")

    assert (progress.done, len(tries)) == (3, resumable.ATTEMPTS)
    assert progress.failed == ["scratch-1, Do nothing: process died"]
    saved = json.loads((tmp_path / "runs" / "progress.json").read_text())
    assert describe_progress(saved, saved["seen_at"]).startswith("finished with failures")


def test_a_silent_process_is_reported_as_stopped() -> None:
    saved = {
        "seen_at": 1000.0,
        "total": 80,
        "done": 12,
        "reused": 2,
        "running": {"set, policy": 940.0},
        "failed": [],
        "finished": False,
    }
    assert describe_progress(saved, 1010.0).startswith("running: 12 of 80")
    assert "for 1.2 min" in describe_progress(saved, 1010.0)
    assert describe_progress(saved, 1100.0).startswith("STOPPED")


def test_the_same_things_in_another_order_have_the_same_fingerprint() -> None:
    first, second = {"at": 1.0, "what": "a"}, {"at": 1.0, "what": "b"}
    assert digest([first, second]) != digest([second, first])
    assert resumable.order_free([first, second]) == resumable.order_free([second, first])
    assert resumable.order_free([first]) != resumable.order_free([second])


def test_a_hidden_candidate_name_cannot_be_used_twice() -> None:
    with pytest.raises(ValueError, match="own name"):
        Experiment("twice", "", {"scratch": 1}, (Candidate("a", "x"), Candidate("a", "y")), ())
