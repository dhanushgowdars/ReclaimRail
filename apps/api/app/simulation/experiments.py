"""Experiments on fresh development purchases. Nothing here changes the product.

An experiment is declared, with its candidates, rules and safety limits, before its
purchases are played for the first time. The declaration is locked with a hash, and every
saved run names that hash. The locked measuring code is used as it is: a candidate only
sets values from outside, for the length of one run.
"""

from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, replace
from datetime import timedelta
from math import log
from statistics import mean, stdev
from typing import Any, Final
from unittest.mock import patch

from app.domain.payments import failures as failure_rules
from app.simulation.assumptions import DEFAULT_ASSUMPTIONS, Assumptions, Band
from app.simulation.breakdown import HIGH_AMOUNT_MINOR
from app.simulation.database import SimulationDatabases
from app.simulation.purchases import SPLIT_SEEDS, SPLIT_SIZES, Split, build_purchases
from app.simulation.reclaimrail import ReclaimRail
from app.simulation.runner import RunResult, Setup, digest, no_network, run_setup
from app.simulation.scoring import CaseScore, as_dict, compare, score_cases, total
from app.simulation.world import World

LOCKED_SEEDS: Final = frozenset(
    seed for split, seeds in SPLIT_SEEDS.items() if split is not Split.BUILD for seed in seeds
)


@dataclass(frozen=True, slots=True)
class Candidate:
    """One approach with its values. Rivals use only ``settings``."""

    name: str
    approach: str
    settings: Mapping[str, float] = field(default_factory=dict)
    # Hours for one exact failure reason, instead of ``hold_hours``.
    hold_by_reason: Mapping[str, float] = field(default_factory=dict)
    # Diagnosis only: the person answers at once, day and night.
    person_at_once: bool = False


@dataclass(frozen=True, slots=True)
class Experiment:
    name: str
    purpose: str
    seeds: Mapping[str, int]
    candidates: tuple[Candidate, ...]
    rules: tuple[str, ...]

    def __post_init__(self) -> None:
        if closed := LOCKED_SEEDS & set(self.seeds):
            raise ValueError(f"These purchases stay closed: {sorted(closed)}")
        names = [candidate.name for candidate in self.candidates]
        if len(set(names)) != len(names):
            raise ValueError("Every candidate needs its own name")

    def declaration(self) -> dict[str, Any]:
        content: dict[str, Any] = asdict(self)
        content["candidates"] = list(content["candidates"])
        content["rules"] = list(content["rules"])
        return content | {"declaration_sha256": digest(content)}

    def candidate(self, name: str) -> Candidate:
        return next(item for item in self.candidates if item.name == name)


def _reclaimrail(hold: float, *, reminder: bool = True) -> dict[str, float]:
    return {"hold_hours": hold, "settle_minutes": 1.0, "reminder": float(reminder)}


RIVALS: Final = (
    Candidate("Do nothing", "do_nothing"),
    Candidate("Simple rules, 180 min", "simple_rules", {"wait_minutes": 180.0}),
    Candidate("Basic agent", "basic_agent"),
)

# ---- 1. Why the old development result was what it was ---------------------------------

DIAGNOSIS: Final = Experiment(
    name="diagnosis",
    purpose=(
        "Explain the known result on the old development purchases by taking one delay away "
        "at a time. These are not policies: nobody proposes to run without the hold."
    ),
    seeds={SPLIT_SEEDS[Split.BUILD][0]: SPLIT_SIZES[Split.BUILD]}
    | {f"development-2026-12-{number}": 120 for number in range(1, 6)},
    candidates=(
        Candidate("No hold", "reclaimrail", _reclaimrail(0.001)),
        Candidate("Person answers at once", "reclaimrail", _reclaimrail(24), {}, True),
        Candidate("No hold, person at once", "reclaimrail", _reclaimrail(0.001), {}, True),
    ),
    rules=("Used to explain, never to choose. No setting is taken from these runs.",),
)

# ---- 2. How long to wait after an uncertain failure --------------------------------------

CONTROL: Final = "Current: 24 h"
TIMING_SIZE: Final = 120
# The chance of a late success that the product accepts today when a hold ends.
ACCEPTED_LATE_CHANCE: Final = 0.027
TIMING: Final = Experiment(
    name="timing",
    purpose=(
        "Compare waiting times after an uncertain failure on purchases nobody has seen, "
        "without changing the product's 24 hours."
    ),
    seeds={f"timing-2026-12-{number:02d}": TIMING_SIZE for number in range(1, 11)},
    candidates=(
        *RIVALS,
        Candidate(CONTROL, "reclaimrail", _reclaimrail(24)),
        Candidate("Longer: 48 h", "reclaimrail", _reclaimrail(48)),
        Candidate("Shorter for all: 6 h", "reclaimrail", _reclaimrail(6)),
        Candidate(
            "By reason: bank not available 10 h, others 24 h",
            "reclaimrail",
            _reclaimrail(24),
            {"bank_not_available": 10.0},
        ),
        Candidate("Current without reminder", "reclaimrail", _reclaimrail(24, reminder=False)),
    ),
    rules=(
        "Every candidate plays the same ten new sets with the same customers and luck, once. "
        "No candidate, value or set is added after the first run.",
        "Safety comes first. A candidate is out when, over all sets, it causes more double "
        "payments than the current policy, sends one message without permission or one after a "
        "payment, or breaks one product rule.",
        "A candidate is out when the chance that a payment still succeeds after its hold is "
        "higher, for any failure reason, than the highest chance accepted today: 2.7%. This is "
        "calculated from the written assumptions, because double payments are too rare to count.",
        "A candidate that is safe is better only when its result is above the current policy in "
        "total, in at least 7 of 10 sets with no more than 2 below, and still in total after "
        "its three largest purchases are left out of both sides.",
        "Otherwise the answer is 'no proven gain' and the current policy stays.",
        "Even a winner is only a proposal. The late-success chances are assumptions, so the "
        "product keeps 24 hours until real Razorpay evidence and the owner say otherwise.",
        "Rivals are shown for comparison. Losing to them does not change the choice.",
    ),
)
EXPERIMENTS: Final = {item.name: item for item in (DIAGNOSIS, TIMING)}


# ---- playing one run -----------------------------------------------------------------------


@contextmanager
def hold_by_reason(hours: Mapping[str, float]) -> Iterator[None]:
    holds = {reason: timedelta(hours=value) for reason, value in hours.items()}
    if unknown := set(holds) - failure_rules.UNCERTAIN_ERROR_REASONS:
        raise ValueError(f"Not uncertain failure reasons: {sorted(unknown)}")
    with patch.object(failure_rules, "UNCERTAIN_FAILURE_HOLD_BY_REASON", holds):
        yield


async def play(
    candidate: Candidate, seed: str, size: int, databases: SimulationDatabases | None
) -> RunResult:
    if seed in LOCKED_SEEDS:
        raise ValueError(f"These purchases stay closed: {seed}")
    purchases = build_purchases(seed, size)
    setup = Setup(candidate.approach, candidate.settings)
    with hold_by_reason(candidate.hold_by_reason):
        if not candidate.person_at_once:
            return await run_setup(setup, purchases, databases)
        if databases is None or candidate.approach != "reclaimrail":
            raise ValueError("Only ReclaimRail has a person on duty")
        with no_network():
            async with databases.engine() as engine:
                product = ReclaimRail(
                    engine,
                    seed,
                    hold_hours=candidate.settings["hold_hours"],
                    settle_minutes=candidate.settings["settle_minutes"],
                    reminder=bool(candidate.settings["reminder"]),
                    assumptions=replace(
                        DEFAULT_ASSUMPTIONS, person_answers=(0.0, 0.0), working_hours=(0, 24)
                    ),
                )
                log = tuple(await World(purchases).run(product))
    errors = [entry["error"] for entry in log if entry["what"] == "approach_error"]
    return RunResult(setup, seed, log, score_cases(purchases, log), (*product.problems, *errors))


# ---- judging -------------------------------------------------------------------------------


def _share_after(minutes: float, bands: Sequence[Band]) -> float:
    """The share of late successes that arrive after this many minutes."""
    later = 0.0
    for share, low, high in bands:
        if minutes <= low:
            later += share
        elif minutes < high:
            later += share * (log(high) - log(minutes)) / (log(high) - log(low))
    return later


def late_success_chance(hold_hours: float, chance: float, a: Assumptions) -> float:
    """The chance that a payment still unpaid when the hold ends succeeds after all."""
    later = chance * _share_after(hold_hours * 60, a.late_success_delay)
    return later / (1 - chance + later)


def highest_late_chance(candidate: Candidate, a: Assumptions = DEFAULT_ASSUMPTIONS) -> float:
    general = candidate.settings["hold_hours"]
    outage = candidate.hold_by_reason.get("bank_not_available", general)
    return max(
        late_success_chance(general, a.uncertain_late_success, a),
        late_success_chance(outage, a.outage_late_success, a),
    )


Scores = Mapping[tuple[str, str], Sequence[CaseScore]]


def summarize(experiment: Experiment, scores: Scores) -> dict[str, Any]:
    """Every candidate on every set, and all sets together."""
    result: dict[str, Any] = {}
    for candidate in experiment.candidates:
        sets = {
            seed: as_dict(compare(scores[candidate.name, seed], scores[RIVALS[0].name, seed]))
            for seed in experiment.seeds
        }
        gains = [item["better_than_nothing_minor"] for item in sets.values()]
        cases = [case for seed in experiment.seeds for case in scores[candidate.name, seed]]
        result[candidate.name] = {
            "all_sets": as_dict(total(cases)),
            "better_than_nothing_minor": sum(gains),
            "average_per_set_minor": round(mean(gains)),
            "spread_between_sets_minor": round(stdev(gains)),
            "better_per_100_if_unclear_is_rare_minor": round(
                mean(item["better_per_100_if_unclear_is_rare_minor"] for item in sets.values())
            ),
            "sets": sets,
        }
    return result


def paired(scores: Scores, name: str, other: str, seeds: Sequence[str]) -> dict[str, Any]:
    """``name`` minus ``other`` on the same purchases with the same luck."""
    differences = [
        (mine.net_minor - theirs.net_minor, seed, mine)
        for seed in seeds
        for mine, theirs in zip(scores[name, seed], scores[other, seed], strict=True)
    ]
    by_set = {
        seed: sum(value for value, own_seed, _ in differences if own_seed == seed) for seed in seeds
    }
    largest = sorted(differences, key=lambda item: -abs(item[0]))
    helping = sorted(differences, key=lambda item: -item[0])
    return {
        "total_minor": sum(by_set.values()),
        "by_set_minor": by_set,
        "sets_better": sum(value > 0 for value in by_set.values()),
        "sets_worse": sum(value < 0 for value in by_set.values()),
        "average_per_set_minor": round(mean(by_set.values())),
        "spread_between_sets_minor": round(stdev(by_set.values())),
        "purchases_that_differ": sum(value != 0 for value, *_ in differences),
        "without_three_largest_gains_minor": sum(value for value, *_ in helping[3:]),
        "without_high_amounts_minor": sum(
            value for value, _, case in differences if case.amount_minor < HIGH_AMOUNT_MINOR
        ),
        "largest": [
            {
                "seed": seed,
                "purchase": case.purchase,
                "kind": case.kind,
                "amount_minor": case.amount_minor,
                "difference_minor": value,
            }
            for value, seed, case in largest[:6]
            if value
        ],
    }


def judge_timing(scores: Scores, problems: Mapping[str, int]) -> dict[str, Any]:
    """Apply the declared rules. Written before the first run."""
    seeds = list(TIMING.seeds)

    def everything(name: str) -> Any:
        return total(case for seed in seeds for case in scores[name, seed])

    accepted = everything(CONTROL).double_payments_from_recovery
    verdicts = {}
    for candidate in TIMING.candidates:
        if candidate.approach != "reclaimrail" or candidate.name == CONTROL:
            continue
        totals = everything(candidate.name)
        chance = highest_late_chance(candidate)
        against = paired(scores, candidate.name, CONTROL, seeds)
        reasons = []
        if totals.double_payments_from_recovery > accepted:
            reasons.append("more double payments than today")
        if totals.messages_without_permission or totals.messages_after_payment:
            reasons.append("a message without permission or after a payment")
        if problems[candidate.name]:
            reasons.append("a product rule was broken")
        if chance > ACCEPTED_LATE_CHANCE:
            reasons.append("the bank may still answer more often than accepted today")
        proven = (
            against["total_minor"] > 0
            and against["sets_better"] >= 7
            and against["sets_worse"] <= 2
            and against["without_three_largest_gains_minor"] > 0
        )
        verdicts[candidate.name] = {
            "safe": not reasons,
            "not_safe_because": reasons,
            "highest_late_success_chance": round(chance, 4),
            "proven_gain": proven,
            "verdict": "not safe" if reasons else "better" if proven else "no proven gain",
            "against_current": against,
        }
    return verdicts
