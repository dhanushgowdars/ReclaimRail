"""Experiments on fresh development purchases. Nothing here changes the product.

An experiment is declared, with its candidates, rules and safety limits, before its
purchases are played for the first time. The declaration is locked with a hash, and every
saved run names that hash. A candidate gives its rules to its own run and to nothing else,
so runs next to each other cannot change one another.
"""

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import timedelta
from math import log
from statistics import mean, stdev
from typing import Any, Final

from app.domain.payments import FailurePolicy, VagueFailures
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
    # The two fields below came with Amendment 2. Older experiments keep the old rule.
    vague: VagueFailures = VagueFailures.AS_BEFORE
    who_refused: str | None = None

    @property
    def failure_policy(self) -> FailurePolicy:
        return FailurePolicy(
            hold=timedelta(hours=self.settings["hold_hours"]),
            vague=self.vague,
            hold_by_reason={
                reason: timedelta(hours=hours) for reason, hours in self.hold_by_reason.items()
            },
        )

    def declared(self) -> dict[str, Any]:
        """Without unused new fields, so that older declarations keep their hash."""
        content = asdict(self)
        if self.vague is VagueFailures.AS_BEFORE and self.who_refused is None:
            del content["vague"], content["who_refused"]
        return content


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
        content["candidates"] = [candidate.declared() for candidate in self.candidates]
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

# ---- 3. What to do when Razorpay says only "declined" or "failed" (Amendment 2) ------------

AS_BEFORE: Final = "A. As before: no wait"
CAUTION: Final = "B. Caution: 24 h, then a person"
EVIDENCE: Final = "C. Evidence, if every card failure named the bank"
CLASSIFICATION: Final = Experiment(
    name="classification",
    purpose=(
        "Compare three treatments of payment_declined and payment_failed on the ten known "
        "timing sets, together with the fresh check before the first message."
    ),
    seeds=dict(TIMING.seeds),
    candidates=(
        Candidate(AS_BEFORE, "reclaimrail", _reclaimrail(24)),
        Candidate(CAUTION, "reclaimrail", _reclaimrail(24), vague=VagueFailures.CAUTION),
        Candidate(
            EVIDENCE,
            "reclaimrail",
            _reclaimrail(24),
            vague=VagueFailures.EVIDENCE,
            who_refused="issuer_bank",
        ),
    ),
    rules=(
        "The rivals and the product before Amendment 2 are read from the saved timing runs.",
        "A generic reason or code alone never allows an immediate link. Option A is played to "
        "show the price of the choice and cannot become the default.",
        "An option that relies on a Razorpay field can become the default only after real Test "
        "Mode payloads have shown how the field is filled. The run of C is its best case; "
        "without the field C is exactly B.",
        "An option is out when it causes more double payments than the product before, sends a "
        "message without permission, breaks a product rule, or sends a message after a payment "
        "that was known or that a fresh read of a known order would have shown.",
        "The strict count of messages after a payment is reported unchanged and may not rise "
        "above 3. It is not satisfied while it is above 0.",
        "Among the options that pass, the more careful one is the default. Money is reported and "
        "decides nothing.",
        "Known purchases explain a change. They do not prove that it is better.",
    ),
)
EXPERIMENTS: Final = {item.name: item for item in (DIAGNOSIS, TIMING, CLASSIFICATION)}


# ---- playing one run -----------------------------------------------------------------------


async def play(
    candidate: Candidate, seed: str, size: int, databases: SimulationDatabases | None
) -> RunResult:
    if seed in LOCKED_SEEDS:
        raise ValueError(f"These purchases stay closed: {seed}")
    purchases = build_purchases(seed, size)
    setup = Setup(candidate.approach, candidate.settings)
    if candidate.approach != "reclaimrail":
        if candidate.person_at_once:
            raise ValueError("Only ReclaimRail has a person on duty")
        return await run_setup(setup, purchases, databases)
    if databases is None:
        raise ValueError("ReclaimRail needs a simulation database")
    with no_network():
        async with databases.engine() as engine:
            product = ReclaimRail(
                engine,
                seed,
                hold_hours=candidate.settings["hold_hours"],
                settle_minutes=candidate.settings["settle_minutes"],
                reminder=bool(candidate.settings["reminder"]),
                failure_policy=candidate.failure_policy,
                who_refused=candidate.who_refused,
                assumptions=(
                    replace(DEFAULT_ASSUMPTIONS, person_answers=(0.0, 0.0), working_hours=(0, 24))
                    if candidate.person_at_once
                    else DEFAULT_ASSUMPTIONS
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


def judge_classification(
    report: Mapping[str, Any], problems: Mapping[str, int], *, before: str
) -> dict[str, Any]:
    """Apply the declared rules. Written before the first run."""
    approaches, verdicts = report["approaches"], {}
    for candidate in CLASSIFICATION.candidates:
        found = approaches[candidate.name]
        groups = found["messages_after_payment_by_group"]
        avoidable = sum(count for name, count in groups.items() if "unobservable" not in name)
        reasons = []
        if candidate.vague is VagueFailures.AS_BEFORE:
            reasons.append("a generic reason alone allows an immediate link")
        if candidate.vague is VagueFailures.EVIDENCE:
            reasons.append("relies on a field that no real payload has confirmed yet")
        if (
            found["double_payments_from_recovery"]
            > approaches[before]["double_payments_from_recovery"]
        ):
            reasons.append("more double payments than before")
        if found["messages_without_permission"]:
            reasons.append("a message without permission")
        if problems[candidate.name]:
            reasons.append("a product rule was broken")
        if avoidable:
            reasons.append("a message after a payment that could have been known")
        if found["messages_after_payment"] > 3:
            reasons.append("more messages after a payment than before")
        verdicts[candidate.name] = {
            "may_be_the_default": not reasons,
            "not_the_default_because": reasons,
            "strict_rule_no_message_after_payment_met": not found["messages_after_payment"],
        }
    return verdicts
