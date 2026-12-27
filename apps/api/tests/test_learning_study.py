"""The study of the methods of M9 and M5: SIMULATION, declared before it ran."""

import ast
import asyncio
import json
from collections import Counter
from dataclasses import replace
from pathlib import Path

import pytest

from app.domain.experiments.draws import ONE
from app.domain.strategy.beliefs import Observation
from app.domain.strategy.options import NO_CONTACT
from app.domain.strategy.states import FLOOR_PPM
from app.simulation.commercial.assumptions import DEFAULTS
from app.simulation.commercial.guardrails import TODAY
from app.simulation.commercial.learning import saved, study
from app.simulation.commercial.learning.__main__ import DECLARED, SAVED, SUMMARY, raw, read
from app.simulation.commercial.learning.bridge import (
    ALLOWED,
    FIXED,
    ProductChoice,
    costs_of,
    simulated,
)
from app.simulation.commercial.learning.intervals import SCENARIOS, Period, purchases_of, truth
from app.simulation.commercial.learning.worlds import NO_EFFECT, WORLDS
from app.simulation.commercial.purchases import build_commercial
from app.simulation.commercial.scoring import score_cases
from app.simulation.commercial.strategies import OPTIONS
from app.simulation.commercial.world import CommercialWorld
from app.simulation.runner import no_network

APP = Path(study.__file__).parents[3]


# ---- the worlds ---------------------------------------------------------------------------------


def test_the_three_worlds_are_what_they_say() -> None:
    for world in WORLDS.values():
        assert sum(cause.share for cause in world.causes.values()) == pytest.approx(1)
        for cause in world.causes:
            chances = {option: world.chance(cause, option) for option in world.options(cause)}
            assert len(chances) == 4
            assert (len(set(chances.values())) == 1) == (world is NO_EFFECT)
    wrong = WORLDS["wrong_starting_belief"]
    for cause in wrong.causes:
        assert wrong.chance(cause, FIXED) < wrong.chance(cause, NO_CONTACT)


@pytest.mark.parametrize("name", ("small_rise", "harm"))
def test_the_written_truth_is_the_one_of_very_many_purchases(name: str) -> None:
    scenario = SCENARIOS[name]
    (period,) = scenario.periods
    many = replace(scenario, periods=(Period(120_000, 500_000, period.alone, period.contacted),))
    groups: dict[str, list[int]] = {"control": [], "contacted": []}
    for item in purchases_of(many, "truth"):
        groups[item.assignment.group].append(item.outcome.kept_minor)  # type: ignore[union-attr]
    share, money = (
        sum(map(value, groups["contacted"])) / len(groups["contacted"])
        - sum(map(value, groups["control"])) / len(groups["control"])
        for value in (bool, int)
    )
    true_share, true_money = truth(scenario)
    assert share == pytest.approx(true_share, abs=0.006)
    assert money == pytest.approx(true_money, abs=0.3 * abs(true_money))


# ---- the saved result ---------------------------------------------------------------------------


def test_the_summary_follows_from_the_raw_results_and_the_declared_plan() -> None:
    found, declared = raw(), read(DECLARED)
    assert json.loads(json.dumps(study.summary(found))) == read(SUMMARY)
    assert declared["must"] == study.MUST and declared["seed"] == study.SEED
    assert {name: len(items) for name, items in found["intervals"].items()} == dict.fromkeys(
        declared["scenarios"], declared["interval_repetitions"]
    )
    assert {name: len(items) for name, items in found["learner"].items()} == declared[
        "learner_repetitions"
    ]


@pytest.mark.parametrize(
    ("kind", "name"),
    (("intervals", "small_none"), ("intervals", "unknown"), ("looks", "ten")),
)
def test_a_repetition_gives_the_saved_result_again(kind: str, name: str) -> None:
    found = raw()[kind][name]
    for number in (0, len(found) - 1):
        assert study.again(kind, name, number) == found[number]


def test_one_shop_learns_the_same_again() -> None:
    name = "wrong_starting_belief"
    first, again = raw()["small_shop"][name][0], study.again("small_shop", name, 0)
    assert again["finding"] == first["finding"]
    assert again["per_purchase_minor"] == pytest.approx(first["per_purchase_minor"])


def test_chi_square_notices_wrong_shares() -> None:
    assert study.chi_square((500_000, 500_000), (500, 500)) == (0, 1)
    assert study.chi_square((850_000, 150_000), (8000, 2000))[0] > study.CHI_LIMITS[1]
    assert study.chi_square((ONE, 0), (999, 1))[0] == float("inf")


# ---- EFF-03 and EFF-04 --------------------------------------------------------------------------


def test_neither_gate_is_claimed() -> None:
    found = saved.answer()
    assert json.loads(json.dumps(found)) == read(SAVED)
    assert found["EFF-03"]["met"] is False and found["EFF-04"]["answer"] == "no"
    assert found["sets"] < saved.SETS_NEEDED


# ---- the joint with the commercial simulation ---------------------------------------------------


def play(count: int, seed: str, observations: tuple[Observation, ...] = ()):
    purchases = build_commercial(seed, count, DEFAULTS)
    strategy = ProductChoice(TODAY, observations=observations)
    with no_network():
        log = asyncio.run(CommercialWorld(purchases, DEFAULTS).run(strategy))
    assert not [entry for entry in log if entry["what"] == "approach_error"]
    cases = {case.purchase: case for case in score_cases(purchases, log, DEFAULTS)}
    sales = {item.visible.reference: cases[item.visible.number] for item in purchases.purchases}
    return strategy, log, strategy.observed(sales)


def test_the_product_choice_runs_behind_the_gate_of_the_simulation() -> None:
    explored, _, observations = play(400, "joint-explore")
    assert len(observations) == len(explored.choices) > 100
    learned, log, _ = play(40, "joint-learned", observations)
    assert learned.choices
    for choice, _, _ in learned.choices.values():
        assert min(choice.probabilities_ppm) >= FLOOR_PPM and set(choice.options) <= set(ALLOWED)
    decided = Counter(entry["option"] for entry in log if entry["what"] == "decided")
    drawn = Counter(
        option.key if (option := simulated(choice.drawn)) else "no_contact"
        for choice, _, _ in learned.choices.values()
    )
    assert decided == drawn


def test_the_options_and_costs_are_those_of_the_simulation() -> None:
    assert {simulated(option) for option in ALLOWED} <= {None, *OPTIONS}
    costs = costs_of(DEFAULTS, needs_person=True)
    assert costs.message_minor == 2 * DEFAULTS.message_cost_minor
    assert costs.fee_ppm == DEFAULTS.payment_fee * ONE and costs.person_minor > 0
    assert costs_of(DEFAULTS, needs_person=False).person_minor == 0


def test_the_product_never_uses_the_study() -> None:
    folders = [APP / "domain", APP / "services", APP / "api", APP / "workers"]
    for path in (file for folder in folders for file in folder.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom):
                assert not (node.module or "").startswith("app.simulation"), path
