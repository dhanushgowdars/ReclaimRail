"""The final evaluation: its rules, its lock, its purchases and its judgement.

    python -m app.simulation.final propose             show the lock as it would be saved today
    python -m app.simulation.final lock                save it (needs the owner's approval)
    python -m app.simulation.final draw --file x.json --public-since TIME --proof URL
                                                      check drand's answer for the locked round
    python -m app.simulation.final start               note the start (needs a second approval)

After that ``resumable run final``, ``collect final`` and ``check final`` work as for every
experiment. Without the three files that the commands above write, nothing can be played.
"""

import argparse
import json
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from statistics import mean, stdev
from typing import Any, Final

from app.core.config import Settings
from app.domain.payments import DEFAULT_FAILURE_POLICY, VagueFailures
from app.simulation import randomness
from app.simulation.amendments import CANDIDATES, PRIMARY, SECOND_AMENDMENT, SIMPLE_RULES
from app.simulation.approaches import LINK_LIFETIME_MINUTES, BasicAgent, SimpleRules
from app.simulation.assumptions import DEFAULT_ASSUMPTIONS
from app.simulation.breakdown import failure_is_uncertain, gap_lines, summarize
from app.simulation.experiments import RIVALS, Candidate, Experiment
from app.simulation.fingerprints import fingerprint
from app.simulation.purchases import FailureKind, PurchaseSet, build_purchases
from app.simulation.runner import digest
from app.simulation.scoring import CaseScore, as_dict, compare, score_cases, total
from app.simulation.secondary import AfterPayment, bootstrap, report
from app.simulation.tuning import SIMULATION_FOLDER, _hash_files, frozen_content

NAME: Final = "final"
FOLDER: Final = SIMULATION_FOLDER / "results" / NAME
SETS: Final = 20
SET_SIZE: Final = 120
# The code that plays, counts and judges. The ten measuring files have their own hash.
EVALUATION_FILES: Final = (
    "amendments.py",
    "breakdown.py",
    "database.py",
    "experiments.py",
    "final.py",
    "fingerprints.py",
    "randomness.py",
    "resumable.py",
    "secondary.py",
)

NOTHING, SIMPLE, AGENT = (rival.name for rival in RIVALS)
OURS: Final = "ReclaimRail, option B"
SETUPS: Final = (
    *RIVALS,
    Candidate(OURS, "reclaimrail", PRIMARY, vague=VagueFailures.CAUTION),
    *(
        Candidate(f"{OURS}, {name}", "reclaimrail", values, vague=VagueFailures.CAUTION)
        for name, values in CANDIDATES.items()
    ),
)

# ---- the statistics --------------------------------------------------------------------------

# Student's t for 20 sets, 19 degrees of freedom. A test recalculates both.
T_95: Final = 2.093024
# Two secondary claims share the 5%, so each gets 2.5%.
T_97_5: Final = 2.433440
# Many draws, because the edge of the range moves with the random start.
DRAWS: Final = 100_000
MOST_MESSAGES: Final = 2
DATABASE: Final = "PostgreSQL 16"
WAGES_PER_HOUR: Final = (0, 150, 300, 600)
LATE_AFTER_CLEAR: Final = (0.01, 0.03, 0.05, 0.10)

RULES: Final = (
    "Primary comparison: ReclaimRail with option B minus simple rules (180 minutes). Endpoint: "
    "simulated money kept after returns, fees, messages, person time and complaints, summed over "
    "the 120 purchases of a set (scoring.py, net_minor). Doing nothing cancels out of it.",
    "Unit of analysis: the set. Purchases of one set share an outage, dealt shares and a person "
    "on duty, so 20 differences are analysed, never 2,400.",
    "All setups play the same 20 sets with the same customers and the same named luck. No setup "
    "can read a hidden fact.",
    "Primary range: mean of the 20 differences plus or minus 2.093024 times their standard "
    "deviation divided by the root of 20 (paired Student t, two-sided, 95%).",
    "Better in simulated money: the whole range is above zero. Worse: the whole range is below "
    "zero. Otherwise: 'no clear difference shown', which does not mean that both are equal.",
    "Two secondary claims are possible: option B minus the basic agent and option B minus doing "
    "nothing. They are one family of two. Each gets a 97.5% range (2.433440, Bonferroni), so the "
    "chance of any false claim in the family is at most 5%. The primary comparison keeps its own "
    "5% and is not in the family. All other numbers describe and support no claim.",
    "A percentile bootstrap (100,000 draws of whole sets, fixed start) is always shown at the "
    "same level as the t range. If the two disagree in words, that is said next to the result. "
    "The t range counts, whichever of the two is kinder to ReclaimRail.",
    "No purchase, set or amount is removed or capped. The result without amounts of Rs 10,000 or "
    "more, the median and the sets won are shown next to the primary result.",
    "A set in which ReclaimRail earns less than simple rules or the basic agent is a loss and is "
    "named first. So is every double payment caused by our link.",
    "An error inside an approach is a result and stays in. A run that was cut off from outside is "
    "played again with the same seed and code, and the interruption is recorded.",
    "All 120 runs must be complete before any result is read. If one cannot be completed, there "
    "is no claim at all. What exists is published and nothing is estimated in its place.",
    "The evaluation runs once. A defect found later is fixed and reported with both results; the "
    "first result stays the official one.",
    "More simulated money is never called a better product. Safety and work are reported with it.",
)

HARD_RULES: Final = {
    "messages without permission": "exactly 0",
    "broken product rules and errors inside the product": "exactly 0",
    "messages after a payment we knew about": "exactly 0",
    "messages after a payment that a read of a known order would have shown": "exactly 0",
    "purchases with more than two messages": "exactly 0",
}
COMPARED_RULE: Final = "double payments caused by our link: not more than simple rules"
# Four separate answers. None of them stands for another.
SAFETY: Final = {
    "1 product rules": HARD_RULES,
    "2 benchmark rule": f"{COMPARED_RULE}. Counts and rates of every setup are shown with it. "
    "Fewer than an unsafe rival is not proof of safety",
    "3 original requirement": "no message after a payment, whatever the reason. Unknown orders "
    "count as violations too. Met only at 0, and never replaced by the two parts above",
    "4 ready for real shops": "no. This evaluation cannot change that: it needs Razorpay Test "
    "Mode evidence, known orders and the owner. Recovery outside the Payment Lab stays off",
}
ENDPOINTS: Final = {
    "primary": "net_minor per set, option B minus simple rules",
    "secondary claims": [
        "net_minor per set, option B minus basic agent",
        "net_minor per set, option B minus do nothing",
    ],
    "described only": [
        "recovered purchases, sales lost by acting, sales through our link",
        "double payments, all and caused by our link, as counts and rates",
        "messages after a payment, all and by group: known, discoverable, unobservable",
        "messages without permission, broken product rules, purchases with too many messages",
        "person tasks and their cost",
        "customers who left before a message, annoyed customers, complaints",
        "holds: useful, false, false and unpaid, false and sold by simple rules",
        "every number by set; median, sets won, without high amounts; longer hold; no reminder",
    ],
}
INTERRUPTIONS: Final = (
    "A finished run is one file with its set, setup, size, log, hash of the log, and the hashes "
    "of lock, code, libraries and Python. All are checked before it is used again.",
    "A missing or damaged run is played again with the same seed. The damaged file is kept.",
    "Another lock, code, library, Python, product setting or database version is refused.",
    "One program fills a folder at a time. A run may take 30 minutes and is tried twice per "
    "start. Every attempt is written to attempts.jsonl and published.",
    "Results can be read only when all 120 runs are complete, and are never overwritten.",
    "A lost workspace means the same seeds again. That is reported.",
)
SENSITIVITY: Final = {
    "double payment, extra price in Rs": [0, 500, 1_000, 2_500, 5_000, 10_000],
    "message after payment, price in Rs": [0, 10, 50, 100, 500],
    "person, Rs per hour": list(WAGES_PER_HOUR),
    "late success after a failure of the clear kind": list(LATE_AFTER_CLEAR),
    "unclear failures as rare as 4%": "scoring.compare",
    "without amounts of Rs 10,000 or more": "secondary",
    "how": "Recalculated from the same runs. Nothing is played again and no claim follows.",
}


def paired_range(differences: Sequence[float], t: float) -> dict[str, int]:
    if len(differences) != SETS:
        raise ValueError(f"The table value is for {SETS} sets, not {len(differences)}")
    middle, spread = mean(differences), stdev(differences)
    half = t * spread / len(differences) ** 0.5
    return {
        "average_per_set_minor": round(middle),
        "spread_between_sets_minor": round(spread),
        "low_minor": round(middle - half),
        "high_minor": round(middle + half),
    }


def in_words(found: Mapping[str, int]) -> str:
    if found["low_minor"] > 0:
        return "better in simulated money"
    if found["high_minor"] < 0:
        return "worse in simulated money"
    return "no clear difference shown"


# ---- the lock --------------------------------------------------------------------------------


def round_for(day: date) -> int:
    """No choice is left: the first round from noon UTC, two days after the date of the lock."""
    return randomness.first_round_from(datetime.combine(day + timedelta(days=2), time(12), UTC))


def policies() -> dict[str, Any]:
    """The values of every setup that are not in ``setups``, read from where they are used."""
    settings, simple, agent = product_settings(), SimpleRules(), BasicAgent()
    return {
        "reclaimrail": settings,
        "simple_rules": {**SIMPLE_RULES, "reminders_after_minutes": list(simple.reminders)},
        "basic_agent": {"reminders_after_minutes": list(agent.reminders)},
        "rivals_link_lifetime_minutes": LINK_LIFETIME_MINUTES,
        "do_nothing": "no action",
    }


def product_settings() -> dict[str, Any]:
    """The simulated product reads these. An environment variable could change them."""
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    return {
        name: getattr(settings, name)
        for name in (
            "recovery_approval_threshold_minor",
            "recovery_approval_ttl_seconds",
            "recovery_payment_link_expiry_hours",
            "recovery_general_intake_enabled",
        )
    }


def lock_content(amended_lock_sha256: str, day: date) -> dict[str, Any]:
    content = frozen_content({"reclaimrail": PRIMARY, "simple_rules": SIMPLE_RULES})
    # Three public labels each. They are retired and not repeated.
    del content["purchase_sets"]
    number = round_for(day)
    return content | {
        "also_measured": {name: dict(values) for name, values in CANDIDATES.items()},
        "amendment": SECOND_AMENDMENT,
        "amends_lock_sha256": amended_lock_sha256,
        "date": day.isoformat(),
        "evaluation_code_sha256": _hash_files([SIMULATION_FOLDER / n for n in EVALUATION_FILES]),
        "failure_policy": {
            "hold_hours": DEFAULT_FAILURE_POLICY.hold.total_seconds() / 3600,
            "vague_failures": DEFAULT_FAILURE_POLICY.vague.value,
        },
        "fingerprint": fingerprint(),
        "purchases": {
            "sets": SETS,
            "purchases_per_set": SET_SIZE,
            "seed_domain": randomness.SEED_DOMAIN,
            "retired": "every final and after-AI label that was ever written in this repository",
            "after_ai": "own lock and own later round",
        },
        "randomness": {
            **randomness.CHAIN,
            "round": number,
            "published_at": randomness.time_of(number).isoformat(),
            "public_on_github_before": (
                randomness.time_of(number) - timedelta(hours=24)
            ).isoformat(),
        },
        "setups": [setup.declared() for setup in SETUPS],
        "policies": policies(),
        "runs": {
            "setups": len(SETUPS),
            "sets": SETS,
            "total": len(SETUPS) * SETS,
            "same_for_all": "purchases, customers, events, luck, clock and the tools in tools.py",
        },
        "endpoints": ENDPOINTS,
        "comparison_rules": list(RULES),
        "interruptions": list(INTERRUPTIONS),
        "database": DATABASE,
        "safety": SAFETY,
        "sensitivity": SENSITIVITY,
    }


class FinalClosedError(RuntimeError):
    """The final purchases stay closed, or the evaluation no longer matches its lock."""


def _load(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise FinalClosedError(f"The final purchases are closed: {path.name} does not exist")
    saved: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return saved


def _save(path: Path, content: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # "x": an existing file is never replaced.
    with path.open("x", encoding="utf-8") as file:
        file.write(json.dumps(content, indent=1, sort_keys=True) + "\n")


def _amended_lock_sha256() -> str:
    saved = json.loads((FOLDER.parent / "v2" / "locked-settings.json").read_text(encoding="utf-8"))
    return str(saved["lock_sha256"])


# These may move on after the evaluation. A run still needs all of them unchanged.
MAY_CHANGE_LATER: Final = frozenset({"product_code_sha256", "fingerprint", "policies"})


def checked_lock(folder: Path = FOLDER, *, to_play: bool = False) -> dict[str, Any]:
    saved = _load(folder / "lock.json")
    stored = {key: value for key, value in saved.items() if key != "lock_sha256"}
    current = lock_content(_amended_lock_sha256(), date.fromisoformat(str(saved["date"])))
    changed = {
        key
        for key in current.keys() | stored.keys()
        if digest(current.get(key)) != digest(stored.get(key))
    }
    if digest(stored) != saved.get("lock_sha256"):
        changed.add("lock_sha256")
    if not to_play:
        changed -= MAY_CHANGE_LATER
    if changed:
        raise FinalClosedError(f"Changed after the lock: {', '.join(sorted(changed))}")
    return saved


def save_lock(folder: Path = FOLDER, *, today: date | None = None) -> dict[str, Any]:
    content = lock_content(_amended_lock_sha256(), today or datetime.now(UTC).date())
    saved = content | {"lock_sha256": digest(content)}
    _save(folder / "lock.json", saved)
    return saved


def check_public_since(lock: Mapping[str, Any], public_since: datetime) -> None:
    """The lock had to be public a day before its round. The time comes from GitHub, not Git."""
    if public_since.tzinfo is None:
        raise FinalClosedError("The time needs a time zone")
    if public_since > datetime.fromisoformat(lock["randomness"]["public_on_github_before"]):
        raise FinalClosedError("The lock was public too late. Stop and tell the owner")


def save_randomness(
    answer: Mapping[str, Any], folder: Path = FOLDER, *, public_since: datetime, proof: str
) -> dict[str, Any]:
    lock = checked_lock(folder, to_play=True)
    check_public_since(lock, public_since)
    if not proof.startswith("https://github.com/"):
        raise FinalClosedError("Name the GitHub Actions run of the commit with the lock")
    record = randomness.checked_record(answer, lock["randomness"]["round"]) | {
        "lock_public_since": public_since.isoformat(),
        "lock_public_proof": proof,
    }
    _save(folder / "randomness.json", record)
    return record


def save_start(folder: Path = FOLDER) -> dict[str, Any]:
    lock, record = checked_lock(folder, to_play=True), _load(folder / "randomness.json")
    content = {
        "started_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "lock_sha256": lock["lock_sha256"],
        "randomness": record["randomness"],
    }
    _save(folder / "started.json", content)
    return content


def evaluation(folder: Path = FOLDER, *, to_play: bool = False) -> tuple[Experiment, str]:
    """The evaluation with its purchases, and the hash every run must carry."""
    lock, record = checked_lock(folder, to_play=to_play), _load(folder / "randomness.json")
    if record["round"] != lock["randomness"]["round"]:
        raise FinalClosedError("The random number belongs to another round")
    check_public_since(lock, datetime.fromisoformat(record["lock_public_since"]))
    seeds = randomness.derive_seeds(lock["lock_sha256"], record, SETS)
    started = _load(folder / "started.json")
    if (started["lock_sha256"], started["randomness"]) != (
        lock["lock_sha256"],
        record["randomness"],
    ):
        raise FinalClosedError("The start belongs to another lock or another random number")
    experiment = Experiment(
        name=NAME,
        purpose="The final evaluation of Stage 2.6.",
        seeds=dict.fromkeys(seeds, SET_SIZE),
        candidates=SETUPS,
        rules=RULES,
    )
    return experiment, str(lock["lock_sha256"])


# ---- the judgement ---------------------------------------------------------------------------

Runs = Sequence[Mapping[str, Any]]


def results(runs: Runs, problems: Mapping[str, int]) -> dict[str, Any]:
    """Every number of the evaluation, from the saved logs alone. No other rules exist."""
    purchases = {run["seed"]: build_purchases(run["seed"], run["size"]) for run in runs}
    logs = {(run["candidate"], run["seed"]): run["log"] for run in runs}
    scores = {key: score_cases(purchases[key[1]], log) for key, log in logs.items()}
    tables = report(runs, ours=[setup.name for setup in SETUPS[3:]])
    versus = tables["ours_minus_theirs"][OURS]

    def against(rival: str, t: float, tail: float) -> dict[str, Any]:
        differences = list(versus[rival]["by_set_minor"].values())
        found: dict[str, Any] = paired_range(differences, t)
        low, high = bootstrap(differences, tail=tail, draws=DRAWS)
        other = in_words({"low_minor": low, "high_minor": high})
        return found | {
            "in_words": in_words(found),
            "level": f"{1 - 2 * tail:.1%}",
            "bootstrap_minor": [low, high],
            "bootstrap_in_words": other,
            "bootstrap_agrees": other == in_words(found),
        }

    return {
        "label": "Simulation. Not real customers and not income.",
        "primary": against(SIMPLE, T_95, 0.025),
        "secondary_claims": {rival: against(rival, T_97_5, 0.0125) for rival in (AGENT, NOTHING)},
        "safety": judge_safety(tables["approaches"], scores, problems),
        "lost_sets": {
            rival: [seed for seed, value in versus[rival]["by_set_minor"].items() if value < 0]
            for rival in (SIMPLE, AGENT)
        },
        "business": {setup.name: business(setup, purchases, scores, logs) for setup in SETUPS},
        "why_the_money_differs": {
            rival: summarize(
                line
                for seed, own in purchases.items()
                for line in gap_lines(
                    own,
                    logs[OURS, seed],
                    logs[rival, seed],
                    hold_minutes=PRIMARY["hold_hours"] * 60,
                    vague=VagueFailures.CAUTION,
                )
            )
            for rival in (SIMPLE, AGENT)
        },
        "sensitivity": sensitivity(purchases, scores),
        "tables": tables | {"label": "Secondary. Never used to rank."},
    }


Scores = Mapping[tuple[str, str], Sequence[CaseScore]]


def judge_safety(
    approaches: Mapping[str, Any], scores: Scores, problems: Mapping[str, int]
) -> dict[str, Any]:
    ours, groups = approaches[OURS], approaches[OURS]["messages_after_payment_by_group"]
    too_many = sum(
        case.messages > MOST_MESSAGES
        for (name, _), cases in scores.items()
        if name == OURS
        for case in cases
    )
    counts = dict(
        zip(
            HARD_RULES,
            (
                ours["messages_without_permission"],
                problems[OURS],
                groups[AfterPayment.KNOWN.value],
                groups[AfterPayment.DISCOVERABLE.value],
                too_many,
            ),
            strict=True,
        )
    )
    doubles, strict = "double_payments_from_recovery", ours["messages_after_payment"]
    return {
        "1_product_rules": {"counts": counts, "met": not any(counts.values())},
        "2_benchmark_rule": {
            "rule": COMPARED_RULE,
            "ours": ours[doubles],
            "simple_rules": approaches[SIMPLE][doubles],
            "met": ours[doubles] <= approaches[SIMPLE][doubles],
        },
        "3_original_requirement": {
            "rule": "no message after a payment, whatever the reason",
            "violations": strict,
            "met": strict == 0,
            "by_group": dict(groups),
        },
        "4_ready_for_real_shops": False,
    }


def rate(count: int, of: int) -> dict[str, Any]:
    """A count with its exact 95% range (Clopper-Pearson). It describes and proves nothing."""

    def at_most(chance: float, most: int) -> float:
        if most < 0:
            return 0.0
        terms, term = 0.0, (1 - chance) ** of
        for k in range(most + 1):
            terms += term
            term *= (of - k) / (k + 1) * chance / (1 - chance)
        return terms

    def edge(most: int, wanted: float) -> float:
        low, high = 0.0, 0.5  # Double payments are rare. No setup comes near one half.
        for _ in range(60):
            middle = (low + high) / 2
            low, high = (middle, high) if at_most(middle, most) > wanted else (low, middle)
        return low

    if of == 0:
        return {"count": count, "of": of}
    return {
        "count": count,
        "of": of,
        "per_1000": round(1000 * count / of, 2),
        "per_1000_95_percent": [
            round(1000 * edge(count - 1, 0.975), 2) if count else 0.0,
            round(1000 * edge(count, 0.025), 2),
        ],
    }


def business(
    setup: Candidate,
    purchases: Mapping[str, PurchaseSet],
    scores: Scores,
    logs: Mapping[tuple[str, str], Any],
) -> dict[str, Any]:
    cases = [case for seed in purchases for case in scores[setup.name, seed]]
    events = [entry["what"] for seed in purchases for entry in logs[setup.name, seed]]
    base = [case for seed in purchases for case in scores[NOTHING, seed]]
    compared = [compare(scores[setup.name, seed], scores[NOTHING, seed]) for seed in purchases]
    found: dict[str, Any] = {
        "totals": as_dict(total(cases)),
        "recovered_purchases": sum(c.paid and not b.paid for c, b in zip(cases, base, strict=True)),
        "sales_lost_by_acting": sum(
            b.paid and not c.paid for c, b in zip(cases, base, strict=True)
        ),
        "paid_through_our_link": sum(case.sold_by_link for case in cases),
        "customers_who_left_before_a_message": sum(case.lost_while_waiting for case in cases),
        "double_payments_by_our_link": {
            "of_all_purchases": rate(
                sum(case.double_payments_from_recovery > 0 for case in cases), len(cases)
            ),
            "of_purchases_with_a_message": rate(
                sum(case.double_payments_from_recovery > 0 for case in cases if case.messages),
                sum(case.messages > 0 for case in cases),
            ),
        },
        "customers_annoyed": events.count("customer_annoyed"),
        "complaints": events.count("customer_complained"),
        "better_per_100_if_unclear_is_rare_minor": round(
            mean(item.better_per_100_if_unclear_is_rare_minor for item in compared)
        ),
    }
    if setup.approach == "reclaimrail":
        found["holds"] = holds(setup, purchases, scores)
    return found


def holds(setup: Candidate, purchases: Mapping[str, PurchaseSet], scores: Scores) -> dict[str, int]:
    """A hold is false when the first payment would never have succeeded late."""
    found = dict.fromkeys(
        ("holds", "useful", "false", "false_and_not_paid", "false_but_simple_rules_sold"), 0
    )
    for seed, own in purchases.items():
        for purchase, ours, theirs in zip(
            own.purchases, scores[setup.name, seed], scores[SIMPLE, seed], strict=True
        ):
            if not failure_is_uncertain(purchase, setup.vague):
                continue
            false = purchase.hidden.late_success_after is None
            found["holds"] += 1
            found["false" if false else "useful"] += 1
            found["false_and_not_paid"] += false and not ours.paid
            found["false_but_simple_rules_sold"] += false and theirs.paid and not ours.paid
    return found


def sensitivity(purchases: Mapping[str, PurchaseSet], scores: Scores) -> dict[str, Any]:
    """Average difference to simple rules per set, under other prices and chances."""
    pairs = [
        (purchase, ours, theirs)
        for seed, own in purchases.items()
        for purchase, ours, theirs in zip(
            own.purchases, scores[OURS, seed], scores[SIMPLE, seed], strict=True
        )
    ]
    sets, wage = len(purchases), DEFAULT_ASSUMPTIONS.person_cost_minor_per_minute * 60 / 100

    def net(case: CaseScore, rupees_per_hour: float) -> float:
        return case.net_minor + case.person_cost_minor * (1 - rupees_per_hour / wage)

    late: list[int] = []
    final: list[int] = []
    other = 0
    for purchase, ours, theirs in pairs:
        gap = ours.net_minor - theirs.net_minor
        if purchase.hidden.kind is not FailureKind.CLEAR:
            other += gap
        else:
            (final if purchase.hidden.late_success_after is None else late).append(gap)
    clear = len(late) + len(final)
    return {
        "person_rupees_per_hour": {
            str(rupees): round(sum(net(o, rupees) - net(t, rupees) for _, o, t in pairs) / sets)
            for rupees in WAGES_PER_HOUR
        },
        # The few purchases that did succeed late stand for more of them.
        "late_success_after_clear_failure": {
            "purchases_it_rests_on": len(late),
            **{
                f"{chance:.0%}": (
                    round(
                        (other + clear * (chance * mean(late) + (1 - chance) * mean(final))) / sets
                    )
                    if late and final
                    else None
                )
                for chance in LATE_AFTER_CLEAR
            },
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.simulation.final")
    parser.add_argument("command", choices=("propose", "lock", "draw", "start"))
    parser.add_argument("--file", type=Path)
    parser.add_argument("--public-since", type=datetime.fromisoformat)
    parser.add_argument("--proof")
    arguments = parser.parse_args()
    if arguments.command == "propose":
        found = lock_content(_amended_lock_sha256(), datetime.now(UTC).date())
        found |= {"status": "PROPOSAL, NOT A LOCK. The date and the round move with the day"}
    elif arguments.command == "lock":
        found = save_lock()
    elif arguments.command == "start":
        found = save_start()
    elif None in (arguments.file, arguments.public_since, arguments.proof):
        parser.error("--file, --public-since and --proof are needed")
    else:
        found = save_randomness(
            json.loads(arguments.file.read_text(encoding="utf-8")),
            public_since=arguments.public_since,
            proof=arguments.proof,
        )
    print(json.dumps(found, indent=1, sort_keys=True))


if __name__ == "__main__":
    main()
