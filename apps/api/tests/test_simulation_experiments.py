"""The breakdown of a result, the declared experiments and runs that can be continued."""

import asyncio
import json
from collections.abc import Mapping
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from app.domain.payments import DEFAULT_FAILURE_POLICY, VagueFailures
from app.simulation import amendments, breakdown, experiments, fingerprints, resumable
from app.simulation.breakdown import LostBecause, gap_lines, person_tasks, summarize
from app.simulation.experiments import (
    ACCEPTED_LATE_CHANCE,
    AS_BEFORE,
    CAUTION,
    CLASSIFICATION,
    CONTROL,
    DIAGNOSIS,
    EVIDENCE,
    RIVALS,
    TIMING,
    Candidate,
    Experiment,
    highest_late_chance,
    judge_classification,
    judge_timing,
)
from app.simulation.purchases import SPLIT_SEEDS, Split, build_purchases
from app.simulation.resumable import SavedRunError, Task, describe_progress, load_run
from app.simulation.runner import RunResult, digest
from app.simulation.scoring import CaseScore, score_cases
from app.simulation.secondary import AfterPayment, bootstrap, messages_after_payment, report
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


# --- A candidate has its own rules. --------------------------------------------------------


def test_every_candidate_carries_its_own_unchangeable_policy() -> None:
    by_reason = next(item for item in TIMING.candidates if item.hold_by_reason)
    assert dict(by_reason.failure_policy.hold_by_reason) == {
        "bank_not_available": timedelta(hours=10)
    }
    assert by_reason.failure_policy.hold == DEFAULT_FAILURE_POLICY.hold == timedelta(hours=24)
    # Experiments from before Amendment 2 keep the rule they were declared with.
    older = [*TIMING.candidates, *DIAGNOSIS.candidates]
    assert {item.vague for item in older} == {VagueFailures.AS_BEFORE}
    assert CLASSIFICATION.candidate(CAUTION).failure_policy == DEFAULT_FAILURE_POLICY
    assert CLASSIFICATION.candidate(AS_BEFORE).failure_policy.vague is VagueFailures.AS_BEFORE
    assert CLASSIFICATION.candidate(EVIDENCE).failure_policy.vague is VagueFailures.EVIDENCE


def test_the_simulation_never_replaces_product_rules_in_the_process() -> None:
    for name in ("reclaimrail.py", "experiments.py", "resumable.py", "secondary.py"):
        text = (amendments.SIMULATION_FOLDER / name).read_text(encoding="utf-8")
        assert "patch" not in text and "setattr" not in text, name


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


@pytest.mark.parametrize("name", [DIAGNOSIS.name, TIMING.name, CLASSIFICATION.name])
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


def test_two_starts_cannot_fill_one_folder(small: list[Task], tmp_path: Path) -> None:
    folder = tmp_path / "runs"
    with resumable.only_one(folder), pytest.raises(SavedRunError, match="already filling"):
        _play(folder)
    assert small == []
    assert _play(folder).done == 4


def test_every_part_of_the_product_changes_the_wide_fingerprint(tmp_path: Path) -> None:
    files = {
        "app/core/config.py": "a = 1",
        "app/integrations/razorpay/orders.py": "b = 1",
        "app/db/models/deep/new.py": "c = 1",
        "migrations/versions/one.py": "d = 1",
        "uv.lock": "one",
    }
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    seen = {digest(fingerprints.fingerprint(tmp_path))}
    for name in files:
        (tmp_path / name).write_text("changed")
        seen.add(digest(fingerprints.fingerprint(tmp_path)))
    assert len(seen) == 1 + len(files)
    (tmp_path / "app/simulation").mkdir()
    (tmp_path / "app/simulation/new.py").write_text("has its own hash")
    assert digest(fingerprints.fingerprint(tmp_path)) in seen
    real = fingerprints.product_files()
    assert {"app/core/config.py", "app/services/pre_contact_check.py"} <= real.keys()


# --- The code changed again, and every old result still counts. ----------------------------


def test_the_archived_code_is_what_played_the_saved_runs() -> None:
    saved = resumable.unpack(RESULTS / "timing" / "logs.json.gz")["version"]
    assert saved["measuring_code_sha256"] == amendments.amended_measuring_hash()
    assert saved["measuring_code_sha256"] in amendments.known_measuring_hashes()
    changed = {
        name
        for name in amendments.MEASURING_FILES
        if (amendments.AMENDED_CODE / f"{name}.txt").read_text(encoding="utf-8")
        != (amendments.SIMULATION_FOLDER / name).read_text(encoding="utf-8")
    }
    assert changed == set(amendments.SECOND_AMENDMENT["changed"]) == {"reclaimrail.py"}


def test_the_renewal_is_a_proposal_without_seeds() -> None:
    saved = json.loads((RESULTS / "v2" / "locked-settings.json").read_text(encoding="utf-8"))
    proposal = amendments.proposed_lock(saved["lock_sha256"])
    text = json.dumps(proposal)
    assert "lock_sha256" not in proposal
    assert proposal["final_sets"]["seeds"] == "NOT CHOSEN"
    assert not any("three sets" in rule for rule in proposal["comparison_rules"])
    closed = (*SPLIT_SEEDS[Split.FINAL], *SPLIT_SEEDS[Split.AFTER_AI])
    assert not any(label in text for label in closed), "a retired label may not be repeated"
    # What the money is measured with did not move.
    for part in ("assumptions", "settings", "also_measured", "ai"):
        assert json.loads(json.dumps(proposal[part])) == saved[part]


# --- The secondary tables. ------------------------------------------------------------------


@pytest.fixture(scope="module")
def timing_report() -> dict[str, Any]:
    return resumable.saved_report("timing")


def test_the_three_known_messages_are_unobservable_and_still_counted(
    timing_report: dict[str, Any],
) -> None:
    ours = timing_report["approaches"][CONTROL]
    assert ours["messages_after_payment"] == 3, "the strict count stays"
    assert ours["messages_after_payment_by_group"] == {
        AfterPayment.KNOWN.value: 0,
        AfterPayment.DISCOVERABLE.value: 0,
        AfterPayment.UNOBSERVABLE.value: 3,
    }
    found = timing_report["our_messages_after_payment"][CONTROL]
    assert [(item["seed"][-2:], item["purchase"]) for item in found] == [
        ("02", 86),
        ("08", 108),
        ("09", 74),
    ]
    assert all(item["minutes_until_notice"] > 0 for item in found)


def test_a_message_after_a_payment_gets_the_right_group() -> None:
    purchases = build_purchases("scratch-groups", 1)
    (purchase,) = purchases.purchases
    number, failed = purchase.checkout.number, purchase.checkout.failed_at

    def group(via: str, *, new_order: bool, minutes_later: float) -> AfterPayment:
        hidden = replace(purchase.hidden, own_retry_new_order=new_order)
        changed = replace(purchases, purchases=(replace(purchase, hidden=hidden),))
        paid = {
            "at": failed + 5,
            "purchase": number,
            "what": "payment_succeeded",
            "payment": "pay_x",
            "via": via,
        }
        message = {
            "at": failed + 5 + minutes_later,
            "purchase": number,
            "what": "message_sent",
            "already_paid": True,
        }
        (late,) = messages_after_payment(changed, [paid, message])
        return late.group

    for new_order in (True, False):
        assert group("original", new_order=new_order, minutes_later=0) is AfterPayment.DISCOVERABLE
        assert group("own_retry", new_order=new_order, minutes_later=9999) is AfterPayment.KNOWN
    assert group("own_retry", new_order=False, minutes_later=0) is AfterPayment.DISCOVERABLE
    assert group("own_retry", new_order=True, minutes_later=0) is AfterPayment.UNOBSERVABLE


def test_the_tables_agree_with_the_primary_score(timing_report: dict[str, Any]) -> None:
    saved = json.loads((RESULTS / "timing" / "results.json").read_text(encoding="utf-8"))
    for name, found in timing_report["approaches"].items():
        totals = saved["candidates"][name]
        assert found["better_than_nothing_minor"] == totals["better_than_nothing_minor"]
        assert found["net_minor"] == totals["all_sets"]["net_minor"]
        prices = found["net_at_other_prices_minor"]
        assert prices["double payment Rs 0"]["message Rs 0"] == found["net_minor"]
        doubles = found["double_payments_from_recovery"]
        assert prices["double payment Rs 1000"]["message Rs 0"] == found["net_minor"] - 100_000 * (
            doubles
        )
    agent = timing_report["ours_minus_theirs"][CONTROL]["Basic agent"]
    price = agent["break_even_per_double_payment_minor"]
    assert abs(agent["total_minor"] + price * agent["fewer_double_payments"]) < 100
    assert (
        timing_report["ours_minus_theirs"][CONTROL]["Do nothing"]["break_even_per_message_minor"]
        is None
    )


def test_the_bootstrap_is_repeatable_and_contains_the_average() -> None:
    values = [-30.0, 10.0, 20.0, 60.0]
    low, high = bootstrap(values)
    assert (low, high) == bootstrap(values)
    assert min(values) <= low < 15 < high <= max(values)
    assert bootstrap([7.0, 7.0]) == (7, 7)


def test_a_report_needs_the_same_sets_for_everybody() -> None:
    runs = [
        {"candidate": "Do nothing", "seed": "scratch-1", "size": 1, "log": []},
        {"candidate": "Do nothing", "seed": "scratch-2", "size": 1, "log": []},
        {"candidate": "us", "seed": "scratch-1", "size": 1, "log": []},
    ]
    with pytest.raises(ValueError, match="same sets"):
        report(runs, ours=["us"])


def test_money_never_makes_an_option_the_default() -> None:
    def judged(name: str = CAUTION, **changed: Any) -> dict[str, Any]:
        safe = {
            "double_payments_from_recovery": 1,
            "messages_without_permission": 0,
            "messages_after_payment": 3,
            "messages_after_payment_by_group": {group.value: 0 for group in AfterPayment},
            "better_than_nothing_minor": 10**9,
        }
        names = [item.name for item in CLASSIFICATION.candidates]
        approaches = {item: dict(safe) for item in [*names, "before"]}
        problems = {item: changed.pop("problems", 0) for item in [name]}
        approaches[name] |= changed
        verdicts = judge_classification(
            {"approaches": approaches}, dict.fromkeys(names, 0) | problems, before="before"
        )
        found: dict[str, Any] = verdicts[name]
        return found

    assert judged()["may_be_the_default"] is True
    assert judged()["strict_rule_no_message_after_payment_met"] is False
    assert judged(AS_BEFORE)["may_be_the_default"] is False
    assert judged(EVIDENCE)["may_be_the_default"] is False
    for harm in (
        {"double_payments_from_recovery": 2},
        {"messages_without_permission": 1},
        {"messages_after_payment": 4},
        {"messages_after_payment_by_group": {AfterPayment.DISCOVERABLE.value: 1}},
        {"messages_after_payment_by_group": {AfterPayment.KNOWN.value: 1}},
        {"problems": 1},
    ):
        assert judged(**harm)["may_be_the_default"] is False, harm


def test_a_hidden_candidate_name_cannot_be_used_twice() -> None:
    with pytest.raises(ValueError, match="own name"):
        Experiment("twice", "", {"scratch": 1}, (Candidate("a", "x"), Candidate("a", "y")), ())
