"""The final evaluation is fixed before its purchases exist, and nothing can open it early.

No test builds a final purchase. The lock is saved only in a temporary folder, and the random
number is round 1000 of drand, published on 23 August 2023.
"""

import json
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from math import gamma, pi, sqrt
from pathlib import Path
from typing import Any

import pytest

from app.simulation import experiments, final, randomness, resumable
from app.simulation.experiments import CAUTION
from app.simulation.final import AGENT, NOTHING, OURS, SETS, SIMPLE, FinalClosedError
from app.simulation.purchases import SPLIT_SEEDS, Split
from app.simulation.randomness import RandomnessError
from app.simulation.runner import digest

DAY = date(2026, 12, 23)
ANSWER = {
    "round": 1000,
    "signature": (
        "b44679b9a59af2ec876b1a6b1ad52ea9b1615fc3982b19576350f93447cb1125"
        "e342b73a8dd2bacbe47e4b6b63ed5e39"
    ),
    "randomness": "fe290beca10872ef2fb164d2aa4442de4566183ec51c56ff3cd603d930e54fdd",
}
PUBLIC: dict[str, Any] = {
    "public_since": datetime(2023, 8, 22, tzinfo=UTC),
    "proof": "https://github.com/a/b/actions/runs/1",
}


# --- The random number. -----------------------------------------------------------------------


def test_a_real_old_round_is_accepted_and_the_network_facts_prove_each_other() -> None:
    assert randomness.chain_hash() == randomness.CHAIN["chain_hash"]
    assert (
        randomness.chain_hash({**randomness.CHAIN, "period_seconds": 30})
        != (randomness.CHAIN["chain_hash"])
    )
    record = randomness.checked_record(ANSWER, 1000)
    assert record["randomness"] == ANSWER["randomness"]
    # A saved record can be checked again by anybody.
    assert randomness.checked_record(record, 1000) == record


@pytest.mark.parametrize(
    "wrong",
    [
        {"round": 1001},
        {"signature": ANSWER["signature"][:-1] + "8"},  # type: ignore[index]
        {"signature": "c0" + "00" * 47},
        {"signature": "zz"},
        {"signature": ""},
        {"randomness": "00" * 32},
    ],
)
def test_anything_else_is_refused(wrong: dict[str, Any]) -> None:
    with pytest.raises(RandomnessError):
        randomness.checked_record(ANSWER | wrong, 1000)


def test_a_true_signature_does_not_fit_another_round() -> None:
    with pytest.raises(RandomnessError, match="did not sign"):
        randomness.checked_record(ANSWER | {"round": 1001}, 1001)


def test_a_true_answer_of_another_network_is_refused() -> None:
    """Round 38 of a drand test network with the same scheme, from drand's own client tests."""
    foreign = {
        "round": 38,
        "signature": (
            "95c93585c513ebbcb4777ff15599b3140e5ec0295faa0e483f3deadd88fa6d43"
            "f0d3703e3a4ce106e8fd6c6987f32126"
        ),
        "randomness": "b2fc21325a24904a6a9e81a6c63f65f6cec3f0b2400df3f4a56b214770e9ccca",
    }
    with pytest.raises(RandomnessError, match="did not sign"):
        randomness.checked_record(foreign, 38)


def test_the_round_follows_from_the_date_alone() -> None:
    number = final.round_for(DAY)
    assert randomness.time_of(number) == datetime(2026, 12, 25, 12, tzinfo=UTC)
    assert randomness.time_of(number - 1) < datetime(2026, 12, 25, 12, tzinfo=UTC)
    assert randomness.first_round_from(randomness.time_of(7)) == 7
    assert randomness.first_round_from(randomness.time_of(7) + timedelta(seconds=1)) == 8


def test_twenty_different_seeds_depend_on_the_lock_and_on_the_number() -> None:
    record = randomness.checked_record(ANSWER, 1000)
    seeds = randomness.derive_seeds("a" * 64, record, SETS)
    assert len(set(seeds)) == SETS == 20
    assert seeds == randomness.derive_seeds("a" * 64, record, SETS)
    assert not set(seeds) & set(randomness.derive_seeds("b" * 64, record, SETS))
    # Written out, so that a change of the formula is noticed.
    assert seeds[0] == "final-01-118eb993d7416c7a8b64c02d1663c7d0"
    with pytest.raises(RandomnessError):
        randomness.derive_seeds("a" * 64, record | {"randomness": "00" * 32}, SETS)


# --- The lock. --------------------------------------------------------------------------------


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A rehearsal: another round, so another lock and other purchases than the real ones."""
    monkeypatch.setattr(final, "round_for", lambda _: 1000)
    return tmp_path / final.NAME


def test_the_approved_lock_is_unchanged_and_the_purchases_are_still_closed() -> None:
    lock = final.checked_lock()
    assert lock["lock_sha256"] == (
        "388d31049982996f4d1c01666223f4c1e1ea5e628bebfb1fdaf430505a309f02"
    )
    assert (lock["date"], lock["randomness"]["round"]) == ("2026-12-24", 35_161_012)
    # The owner has approved the lock only: no random number, no start, no result.
    assert [path.name for path in final.FOLDER.iterdir()] == ["lock.json"]
    with pytest.raises(FinalClosedError, match="randomness.json"):
        resumable.experiment_named(final.NAME)


def test_without_a_lock_nothing_can_be_played(tmp_path: Path) -> None:
    with pytest.raises(FinalClosedError, match="lock.json"):
        final.evaluation(tmp_path)


def test_each_of_the_three_steps_is_needed_and_none_can_be_repeated(folder: Path) -> None:
    def closed(step: Callable[[], object], missing: str) -> None:
        with pytest.raises(FinalClosedError, match=missing):
            step()

    closed(lambda: final.save_randomness(ANSWER, folder, **PUBLIC), "lock.json")
    saved = final.save_lock(folder, today=DAY)
    closed(lambda: final.save_start(folder), "randomness.json")
    final.save_randomness(ANSWER, folder, **PUBLIC)
    closed(lambda: final.evaluation(folder), "started.json")
    final.save_start(folder)

    experiment, lock_sha256 = final.evaluation(folder, to_play=True)
    assert lock_sha256 == saved["lock_sha256"]
    assert list(experiment.seeds.values()) == [120] * 20
    assert [item.name for item in experiment.candidates][:4] == [NOTHING, SIMPLE, AGENT, OURS]
    for step in (
        lambda: final.save_lock(folder, today=DAY),
        lambda: final.save_randomness(ANSWER, folder, **PUBLIC),
        lambda: final.save_start(folder),
    ):
        with pytest.raises(FileExistsError):
            step()


def test_a_lock_that_was_public_too_late_or_without_proof_is_not_used(folder: Path) -> None:
    lock = final.save_lock(folder, today=DAY)
    last = datetime.fromisoformat(lock["randomness"]["public_on_github_before"])
    assert randomness.time_of(1000) - last == timedelta(hours=24)
    late = PUBLIC | {"public_since": last + timedelta(seconds=1)}
    with pytest.raises(FinalClosedError, match="too late"):
        final.save_randomness(ANSWER, folder, **late)
    with pytest.raises(FinalClosedError, match="time zone"):
        final.save_randomness(ANSWER, folder, **PUBLIC | {"public_since": datetime(2023, 8, 1)})
    with pytest.raises(FinalClosedError, match="GitHub"):
        final.save_randomness(ANSWER, folder, **PUBLIC | {"proof": "I am sure"})
    assert not (folder / "randomness.json").exists()
    final.save_randomness(ANSWER, folder, **PUBLIC | {"public_since": last})


def test_an_edited_record_does_not_get_past_the_checks(folder: Path) -> None:
    final.save_lock(folder, today=DAY)
    record = final.save_randomness(ANSWER, folder, **PUBLIC)
    final.save_start(folder)
    for edit in (
        {"signature": "00" * 48},
        {"round": 1001},
        {"lock_public_since": "2030-01-01T00:00Z"},
    ):
        (folder / "randomness.json").write_text(json.dumps(record | edit))
        with pytest.raises((FinalClosedError, RandomnessError)):
            final.evaluation(folder)


def test_an_environment_variable_cannot_change_the_measured_product(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    final.save_lock(folder, today=DAY)
    monkeypatch.setenv("RECLAIMRAIL_RECOVERY_APPROVAL_THRESHOLD_MINOR", "999999")
    with pytest.raises(FinalClosedError, match="policies"):
        final.checked_lock(folder, to_play=True)


def test_a_change_after_the_lock_stops_the_evaluation(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    final.save_lock(folder, today=DAY)
    final.checked_lock(folder, to_play=True)
    with monkeypatch.context() as change:
        change.setattr(final, "RULES", (*final.RULES, "One more"))
        with pytest.raises(FinalClosedError, match="comparison_rules"):
            final.checked_lock(folder)
    with monkeypatch.context() as change:
        change.setattr(final, "fingerprint", lambda: {"python": "3.12"})
        final.checked_lock(folder)  # The product may move on after the evaluation.
        with pytest.raises(FinalClosedError, match="fingerprint"):
            final.checked_lock(folder, to_play=True)
    edited = json.loads((folder / "lock.json").read_text()) | {"date": "2026-12-24"}
    (folder / "lock.json").write_text(json.dumps(edited))
    with pytest.raises(FinalClosedError, match="lock_sha256"):
        final.checked_lock(folder)


def test_the_lock_keeps_the_old_measure_and_names_no_seed() -> None:
    old = json.loads((resumable.RESULTS / "v2" / "locked-settings.json").read_text())
    new = json.loads(json.dumps(final.lock_content(old["lock_sha256"], DAY)))
    for part in ("assumptions", "settings", "also_measured", "ai"):
        assert new[part] == old[part], part
    assert new["amends_lock_sha256"] == old["lock_sha256"]
    assert new["failure_policy"] == {"hold_hours": 24, "vague_failures": "caution"}
    closed = (*SPLIT_SEEDS[Split.FINAL], *SPLIT_SEEDS[Split.AFTER_AI])
    assert not any(label in json.dumps(new) for label in closed)
    ours = next(item for item in final.SETUPS if item.name == OURS)
    known = experiments.CLASSIFICATION.candidate(CAUTION)
    assert (ours.settings, ours.failure_policy) == (known.settings, known.failure_policy)


# --- The statistics. ----------------------------------------------------------------------------


@pytest.mark.parametrize(("t", "outside"), [(final.T_95, 0.05), (final.T_97_5, 0.025)])
def test_the_table_values_are_right(t: float, outside: float) -> None:
    free = SETS - 1
    top = gamma((free + 1) / 2) / (sqrt(free * pi) * gamma(free / 2))
    steps = 20_000
    width = 2 * t / steps
    inside = sum(
        top * (1 + (-t + (step + 0.5) * width) ** 2 / free) ** (-(free + 1) / 2) * width
        for step in range(steps)
    )
    assert 1 - inside == pytest.approx(outside, abs=1e-6)


def test_the_range_and_its_words() -> None:
    values = [float(value) for value in range(20)]
    found = final.paired_range([value * 1000 for value in values], final.T_95)
    assert (found["average_per_set_minor"], found["spread_between_sets_minor"]) == (9500, 5916)
    assert (found["low_minor"], found["high_minor"]) == (6731, 12269)
    assert final.in_words(found) == "better in simulated money"
    assert final.in_words({"low_minor": -5, "high_minor": -1}) == "worse in simulated money"
    assert final.in_words({"low_minor": 0, "high_minor": 9}) == "no clear difference shown"
    with pytest.raises(ValueError, match="20 sets"):
        final.paired_range(values[:19], final.T_95)


# --- The judgement, rehearsed on the ten known development sets. ------------------------------


@pytest.fixture(scope="module")
def rehearsal() -> dict[str, Any]:
    folder = resumable.RESULTS / "classification" / "logs.json.gz"
    names = {CAUTION: OURS} | {name: name for name in (NOTHING, SIMPLE, AGENT)}
    runs = [
        item | {"candidate": names[item["candidate"]]}
        for item in resumable.with_timing_runs(resumable.unpack(folder)["runs"])
        if item["candidate"] in names
    ]
    with pytest.MonkeyPatch.context() as change:
        change.setattr(final, "SETS", 10)
        change.setattr(final, "SETUPS", final.SETUPS[:4])
        return final.results(runs, dict.fromkeys(names.values(), 0))


def test_the_judgement_repeats_the_known_development_numbers(rehearsal: dict[str, Any]) -> None:
    ours, simple = rehearsal["business"][OURS], rehearsal["business"][SIMPLE]
    assert (ours["totals"]["paid"], simple["totals"]["paid"]) == (477, 517)
    assert rehearsal["primary"]["average_per_set_minor"] == -1_243_601
    safety = rehearsal["safety"]
    assert safety["1_product_rules"]["met"] and safety["2_benchmark_rule"]["met"]
    # The original requirement is broken by unknown orders too, and nothing hides it.
    assert (
        safety["3_original_requirement"]["violations"],
        ours["totals"]["messages_after_payment"],
    ) == (2, 2)
    assert safety["3_original_requirement"]["met"] is False
    assert safety["4_ready_for_real_shops"] is False
    twice = ours["double_payments_by_our_link"]["of_all_purchases"]
    assert twice == {"count": 1, "of": 1200, "per_1000": 0.83, "per_1000_95_percent": [0.02, 4.63]}
    assert len(rehearsal["lost_sets"][SIMPLE]) == 8
    held = ours["holds"]
    assert held["holds"] == held["useful"] + held["false"]
    assert held["false_but_simple_rules_sold"] <= held["false_and_not_paid"] <= held["false"]
    # The gap is explained completely, with the failure rule that was really played.
    gap = rehearsal["why_the_money_differs"][SIMPLE]
    assert gap["net_minor"] == -12_436_006
    # Today's wage and today's chance give today's result, apart from the luck of the draw.
    prices = rehearsal["sensitivity"]["person_rupees_per_hour"]
    assert prices["300"] == rehearsal["primary"]["average_per_set_minor"]
    assert prices["0"] > prices["600"]


def test_each_safety_answer_stands_alone() -> None:
    groups = {group.value: 0 for group in final.AfterPayment}

    def judged(problems: int = 0, **changed: Any) -> tuple[bool, bool, bool]:
        safe = {
            "messages_without_permission": 0,
            "messages_after_payment": 0,
            "messages_after_payment_by_group": groups,
            "double_payments_from_recovery": 1,
        }
        found = final.judge_safety({OURS: safe | changed, SIMPLE: safe}, {}, {OURS: problems})
        assert found["4_ready_for_real_shops"] is False
        return (
            found["1_product_rules"]["met"],
            found["2_benchmark_rule"]["met"],
            found["3_original_requirement"]["met"],
        )

    assert judged() == (True, True, True)
    assert judged(problems=1) == (False, True, True)
    assert judged(messages_without_permission=1) == (False, True, True)
    assert judged(double_payments_from_recovery=2) == (True, False, True)
    for group in final.AfterPayment:
        unknown = group is final.AfterPayment.UNOBSERVABLE
        after = {"messages_after_payment_by_group": groups | {group.value: 1}}
        assert judged(messages_after_payment=1, **after) == (unknown, True, False)


def test_both_ranges_use_the_same_level() -> None:
    values = [float(value * value) for value in range(20)]
    wide = final.bootstrap(values, tail=0.0125)
    normal = final.bootstrap(values)
    assert wide[0] < normal[0] < normal[1] < wide[1]


def test_the_lock_names_everything_the_owner_asked_for() -> None:
    lock = final.lock_content("0" * 64, DAY)
    assert lock["runs"] == lock["runs"] | {"setups": 6, "sets": 20, "total": 120}
    assert lock["policies"]["simple_rules"] == {
        "wait_minutes": 180,
        "reminders_after_minutes": [1200],
    }
    assert lock["policies"]["basic_agent"] == {"reminders_after_minutes": [240, 960]}
    assert lock["policies"]["reclaimrail"]["recovery_general_intake_enabled"] is False


def test_the_lock_covers_the_code_that_judges() -> None:
    files = {path.name for path in final.SIMULATION_FOLDER.glob("*.py")}
    covered = {*final.EVALUATION_FILES, *resumable.MEASURING_FILES}
    # The old command line and the comparison of two product versions play no part.
    assert files - covered == {"__init__.py", "__main__.py", "versions.py"}
    assert len(digest(final.lock_content("0" * 64, DAY))) == 64


def test_checking_the_signature_keeps_deeply_nested_json_harmless() -> None:
    """The library for the signature raised the limit of the whole process. Nested JSON from a
    shop then ended the process instead of giving an error. In a process of its own, because the
    old mistake would take this one along."""
    program = (
        "import json, sys\n"
        "before = sys.getrecursionlimit()\n"
        "from app.simulation import randomness\n"
        "from tests.test_final_evaluation import ANSWER\n"
        "assert randomness.signature_is_valid(1000, ANSWER['signature'])\n"
        "assert not randomness.signature_is_valid(1001, ANSWER['signature'])\n"
        "assert sys.getrecursionlimit() == before\n"
        "try:\n"
        "    json.loads('[' * 200_000)\n"
        "except RecursionError:\n"
        "    print('refused')\n"
    )
    done = subprocess.run(  # noqa: S603 - our own interpreter and our own text
        [sys.executable, "-c", program],
        cwd=Path(__file__).parents[1],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert (done.returncode, done.stdout.strip()) == (0, "refused"), done.stderr[-500:]
