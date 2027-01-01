"""Why is ReclaimRail not ahead of simple reminders, and what can still show an effect?

    uv run python -m studies.effectiveness_readiness.build            checks the saved numbers
    uv run python -m studies.effectiveness_readiness.build --save     writes them again

SIMULATION, invented customers. Only logs of finished runs are read. Nothing is played, the final
evaluation is not opened and its random number is not fetched. The questions were asked after the
results were known, so every answer is a hint for a later declared run and no proof.
"""

import argparse
import gzip
import json
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from hashlib import sha256
from math import ceil, sqrt
from pathlib import Path
from random import Random
from statistics import mean, stdev
from typing import Any, Final

from app.domain.payments import VagueFailures
from app.simulation.breakdown import HIGH_AMOUNT_MINOR, failure_is_uncertain, person_tasks
from app.simulation.commercial.scoring import paired_range
from app.simulation.final import T_95, T_97_5
from app.simulation.purchases import SimulatedPurchase, build_purchases
from app.simulation.scoring import CaseScore, score_cases

API: Final = Path(__file__).resolve().parents[2]
SAVED: Final = Path(__file__).with_name("results.json")
LABEL: Final = "SIMULATION, saved logs read again after their results were known. Nothing was run"

RESULTS: Final = "app/simulation/results"
TIMING: Final = f"{RESULTS}/timing/logs.json.gz"
CAUTION_RUNS: Final = f"{RESULTS}/classification/logs.json.gz"
LATER: Final = "studies/approval_options/logs.json.gz"
OLDER: Final = f"{RESULTS}/v2/development-logs.json.gz"
DIAGNOSIS: Final = f"{RESULTS}/diagnosis/logs.json.gz"
SMALL: Final = "app/simulation/commercial/results/results.json"
SOURCES: Final = (TIMING, CAUTION_RUNS, LATER, OLDER, DIAGNOSIS, SMALL)

SIZE: Final = 120
NOTHING: Final = "Do nothing"
REMINDERS: Final = "Simple rules, 180 min"
AGENT: Final = "Basic agent"
PRODUCT: Final = "B. Caution: 24 h, then a person"
TODAY: Final = "today"  # The product of 25 December, in the study of the approvals.
WITH_TIME: Final = "a person with time"

# 2.6 as it is locked: 20 sets, and these table values for its three comparisons.
FINAL_SETS: Final = 20
FINAL_TABLE: Final = {REMINDERS: T_95, AGENT: T_97_5, NOTHING: T_97_5}
DRAWS: Final = 20_000
# 1.96 + 0.84: a two-sided 95% range that leaves out zero in 80% of the runs.
POWER_80: Final = 2.8

Found = dict[str, Any]


@dataclass(frozen=True, slots=True)
class Played:
    purchases: Sequence[SimulatedPurchase]
    scores: Sequence[CaseScore]
    log: list[dict[str, Any]]


Arms = dict[str, dict[str, Played]]  # Approach, then set.
Keep = Callable[[SimulatedPurchase], bool]
Value = Callable[[CaseScore], float]


def unclear(purchase: SimulatedPurchase) -> bool:
    """Today's rule: an unclear or unknown cause waits 24 hours, then a person decides."""
    return failure_is_uncertain(purchase, VagueFailures.CAUTION)


def clear(purchase: SimulatedPurchase) -> bool:
    return not unclear(purchase)


def _open(root: Path, path: str) -> Any:
    return json.loads(gzip.decompress((root / path).read_bytes()))


def _source(root: Path, path: str) -> dict[str, str]:
    content = (root / path).read_bytes()
    if not path.endswith(".gz"):
        content = content.replace(b"\r\n", b"\n")
    return {"file": f"apps/api/{path}", "sha256": sha256(content).hexdigest()}


def _arms(runs: Iterable[Mapping[str, Any]], name: Callable[[Mapping[str, Any]], str]) -> Arms:
    arms: Arms = {}
    for run in runs:
        built = build_purchases(run["seed"], SIZE)
        scores = score_cases(built, run["log"])
        arms.setdefault(name(run), {})[run["seed"]] = Played(built.purchases, scores, run["log"])
    return arms


def ten_sets(root: Path = API) -> Arms:
    """Every approach that was played on the ten known sets, with the same luck."""
    arms = _arms(_open(root, TIMING)["runs"], lambda run: str(run["candidate"]))
    arms |= _arms(_open(root, CAUTION_RUNS)["runs"], lambda run: str(run["candidate"]))
    later = [run for run in _open(root, LATER)["runs"] if run["condition"] == WITH_TIME]
    arms |= _arms(later, lambda run: str(run.get("arm") or run["option"]))
    return arms


def older_sets(root: Path = API) -> Arms:
    """Five sets with other purchases and an older product. Never added to the ten."""

    def name(run: Mapping[str, Any]) -> str:
        return REMINDERS if run.get("approach") == "simple_rules" else str(run["candidate"])

    runs = [
        run
        for run in _open(root, OLDER)["new"]["runs"]
        if run["size"] == SIZE and run["approach"] == "simple_rules"
    ]
    runs += [run for run in _open(root, DIAGNOSIS)["runs"] if run["size"] == SIZE]
    return _arms(runs, name)


def _rupees(score: CaseScore) -> float:
    return score.net_minor / 100


def _everything(_: SimulatedPurchase) -> bool:
    return True


def per_set(
    ours: Mapping[str, Played],
    theirs: Mapping[str, Played],
    keep: Keep = _everything,
    value: Value = _rupees,
) -> list[float]:
    """Ours minus theirs, for the same purchases."""
    if ours.keys() != theirs.keys():
        raise ValueError("Both approaches need the same sets")
    return [
        sum(
            value(mine) - value(other)
            for purchase, mine, other in zip(
                ours[name].purchases, ours[name].scores, theirs[name].scores, strict=True
            )
            if keep(purchase)
        )
        for name in sorted(ours)
    ]


def difference(values: Sequence[float]) -> Found:
    found = paired_range([value * 100 for value in values])
    if found is None:
        raise ValueError(f"There is no table value for {len(values)} sets")
    return {
        "average": round(mean(values)),
        "range_95_percent": [round(found["low"] / 100), round(found["high"] / 100)],
        "spread": round(stdev(values)),
        "sets": len(values),
        "sets_above_zero": sum(value > 0 for value in values),
    }


def by_cause(arms: Arms, ours: str, theirs: str) -> Found:
    def row(keep: Keep) -> Found:
        return difference(per_set(arms[ours], arms[theirs], keep))

    return {"all": row(_everything), "clear": row(clear), "unclear": row(unclear)}


def by_speed(arms: Arms) -> Found:
    """Is the lead after a clear failure more than speed? The basic agent writes at once."""
    return {
        "product_against_reminders": by_cause(arms, PRODUCT, REMINDERS)["clear"],
        "agent_against_reminders": by_cause(arms, AGENT, REMINDERS)["clear"],
        "product_against_agent": by_cause(arms, PRODUCT, AGENT)["clear"],
    }


def best_of_both(arms: Arms) -> Found:
    """The agent after an unclear failure, the product after a clear one. Put together from two
    runs, never played, and it breaks invariant 30. It says what the wait and the question cost."""
    product, agent, theirs = (
        per_set(arms[PRODUCT], arms[REMINDERS], clear),
        per_set(arms[AGENT], arms[REMINDERS], unclear),
        len(arms[PRODUCT]),
    )
    return difference([product[at] + agent[at] for at in range(theirs)])


def even_share(arms: Arms) -> Found:
    """How rare must unclear failures be for a draw with simple reminders?"""
    sums = []
    for name in sorted(arms[PRODUCT]):
        ours, theirs = arms[PRODUCT][name], arms[REMINDERS][name]
        one = [0.0, 0.0, 0.0, 0.0]
        for purchase, a, b in zip(ours.purchases, ours.scores, theirs.scores, strict=True):
            at = 2 if unclear(purchase) else 0
            one[at] += _rupees(a) - _rupees(b)
            one[at + 1] += 1
        sums.append(one)

    def share(chosen: Sequence[Sequence[float]]) -> float:
        total = [sum(one[at] for one in chosen) for at in range(4)]
        won, lost = total[0] / total[1], total[2] / total[3]
        if won <= 0:
            return 0.0
        return 1.0 if lost >= 0 else won / (won - lost)

    random = Random("even-share")
    drawn = sorted(share([random.choice(sums) for _ in sums]) for _ in range(DRAWS))
    total = [sum(one[at] for one in sums) for at in range(4)]
    return {
        "clear_failures": int(total[1]),
        "unclear_failures": int(total[3]),
        "share_of_unclear_in_these_sets_percent": round(100 * total[3] / (total[1] + total[3])),
        "rupees_for_each_clear_failure": round(total[0] / total[1]),
        "rupees_for_each_unclear_failure": round(total[2] / total[3]),
        "draw_at_this_share_of_unclear_percent": round(100 * share(sums)),
        "range_95_percent_sets_drawn_again": [
            round(100 * drawn[DRAWS // 40]),
            round(100 * drawn[DRAWS - DRAWS // 40 - 1]),
        ],
    }


def safety(arms: Arms) -> Found:
    """In this simulation a customer complains only about a double payment nobody gave back. So
    fewer complaints mean that we found those payments, not that we annoyed fewer people."""
    values: dict[str, Value] = {
        "messages_after_a_payment": lambda score: score.messages_after_payment,
        "complaints_about_a_double_payment": lambda score: score.complaint_cost_minor > 0,
        "double_payments_by_our_link": lambda score: score.double_payments_from_recovery,
        "tasks_for_a_person": lambda score: score.person_tasks,
        "purchases_paid": lambda score: score.paid,
    }

    def total(arm: str, value: Value) -> int:
        return int(sum(value(score) for one in arms[arm].values() for score in one.scores))

    return {
        name: {
            "product": total(PRODUCT, value),
            "reminders": total(REMINDERS, value),
            "nothing": total(NOTHING, value),
            "product_minus_reminders_a_set": difference(
                per_set(arms[PRODUCT], arms[REMINDERS], value=value)
            ),
        }
        for name, value in values.items()
    }


def _acted_on_a_link(log: Iterable[Mapping[str, Any]]) -> set[int]:
    return {
        event["purchase"]
        for event in log
        if event["what"] == "link_closed_when_opened"
        or (event["what"] in {"payment_succeeded", "payment_failed"} and event.get("via") == "link")
    }


def work(arms: Arms) -> Found:
    """Where the minutes of a person go, and what is left under each idea. Arithmetic, no run."""
    tasks: Counter[str] = Counter()
    minutes: Counter[str] = Counter()
    approvals: Counter[str] = Counter()
    for name, one in arms[PRODUCT].items():
        acted = set[int]().union(
            *(_acted_on_a_link(arms[arm][name].log) for arm in (PRODUCT, REMINDERS, AGENT))
        )
        built = build_purchases(name, SIZE)
        for task in person_tasks(built, one.log, VagueFailures.CAUTION):
            tasks[task["task"]] += 1
            if task["task"] == "approval":
                approvals["all"] += 1
                approvals["large amount"] += task["high_amount"]
                approvals["after an unclear failure"] += task["uncertain_failure"]
                approvals["the customer had left"] += task["result"] == "customer had left"
                approvals["the customer used a link in a saved run"] += task["purchase"] in acted
        for event in one.log:
            if event["what"] == "person_worked":
                minutes[event["task"]] += event["minutes"]
    all_minutes = sum(minutes.values())
    each = minutes["approval"] // tasks["approval"]
    other = all_minutes - minutes["approval"]
    room = all_minutes // 2 - other
    reached = approvals["the customer used a link in a saved run"]
    return {
        "purchases": sum(len(one.purchases) for one in arms[PRODUCT].values()),
        "tasks": dict(sorted(tasks.items())) | {"all": sum(tasks.values())},
        "minutes": dict(sorted(minutes.items())) | {"all": all_minutes},
        "approvals": dict(sorted(approvals.items())),
        "goal_of_EFF_05": {
            "minutes_at_most": all_minutes // 2,
            "minutes_without_any_approval": other,
            "approvals_that_still_fit": room // each,
        },
        "only_large_amounts": {
            "approvals": approvals["large amount"],
            "minutes_with_all_other_work": other + each * approvals["large amount"],
        },
        "ask_the_customer_first": {
            "approvals_if_all_who_ever_used_a_link_answer": reached,
            "minutes_with_all_other_work": other + each * reached,
        },
    }


def chances(average: float, spread: float, sets: int, table: float, *, known: bool) -> Found:
    """How often each wording of 2.6 would appear in 100 such evaluations.

    ``known``: the development sets gave the true values. Otherwise they are only an estimate from
    ``sets`` sets, and the true values are drawn around them.
    """
    random, seen = Random("chances of 2.6"), Counter[str]()
    for _ in range(DRAWS):
        middle, width = average, spread
        if not known:
            width = spread * sqrt((sets - 1) / random.gammavariate((sets - 1) / 2, 2))
            middle = random.gauss(average, width / sqrt(sets))
        found = random.gauss(middle, width / sqrt(FINAL_SETS))
        free = FINAL_SETS - 1
        half = table * width * sqrt(random.gammavariate(free / 2, 2) / free) / sqrt(FINAL_SETS)
        if found > half:
            seen["better"] += 1
        elif found < -half:
            seen["worse"] += 1
        else:
            seen["no clear difference"] += 1
    wordings = ("better", "no clear difference", "worse")
    return {wording: round(100 * seen[wording] / DRAWS) for wording in wordings}


def final_evaluation(arms: Arms) -> Found:
    found = {}
    for rival, table in FINAL_TABLE.items():
        values = per_set(arms[PRODUCT], arms[rival])
        average, spread = mean(values), stdev(values)
        found[rival] = {
            "expected_from_ten_sets": difference(values),
            "percent_if_these_are_the_true_values": chances(
                average, spread, len(values), table, known=True
            ),
            "percent_with_their_uncertainty": chances(
                average, spread, len(values), table, known=False
            ),
            "half_width_of_the_range": round(table * spread / sqrt(FINAL_SETS)),
        }
    return found


def sets_needed(effect: float, spread: float) -> int | None:
    """For a range above zero in 8 of 10 runs, if the effect is as large as it looked."""
    return ceil((POWER_80 * spread / effect) ** 2) if effect > 0 else None


def small_run(root: Path = API) -> Found:
    cases = json.loads((root / SMALL).read_text(encoding="utf-8"))["cases"]
    net = {
        arm: [sum(case["net_minor"] for case in one) / 100 for one in sets]
        for arm, sets in cases.items()
    }
    rival = net["rules_links_basic"]
    found = {}
    for arm in (
        "historical_reclaimrail",
        "rules_order_today",
        "rules_order_proposed",
        "rules_order_basic",
    ):
        values = [a - b for a, b in zip(net[arm], rival, strict=True)]
        found[arm] = {
            "against_reminders": difference(values),
            "tasks_for_a_person": sum(case["person_tasks"] for one in cases[arm] for case in one),
            "sets_of_40_needed": sets_needed(mean(values), stdev(values)),
        }
    return found


SHOWN: Final = {
    "the product of the lock (24 December)": PRODUCT,
    "the product of 25 December": TODAY,
    "no question for small amounts": "B. no question for small amounts",
    "vague card failures with a named bank": "C. Evidence, if every card failure named the bank",
    "before the caution of 2.5d": "A. As before: no wait",
    "6 hours for all (broke its risk limit)": "Shorter for all: 6 h",
    "basic agent, writes at once": AGENT,
    "do nothing": NOTHING,
}


def build(root: Path = API) -> Found:
    arms, older = ten_sets(root), older_sets(root)
    if {len(one) for one in arms.values()} != {10} or {len(one) for one in older.values()} != {5}:
        raise ValueError("Every approach needs all of its sets")
    against = {name: by_cause(arms, arm, REMINDERS) for name, arm in SHOWN.items()}
    return {
        "label": LABEL,
        "unit": "invented rupees for a set of 120 purchases, ours minus theirs; small run: 40",
        "sources": [_source(root, path) for path in SOURCES],
        "ten_sets_against_reminders": against,
        "five_older_sets_against_reminders": {
            arm: by_cause(older, arm, REMINDERS) for arm in sorted(older) if arm != REMINDERS
        },
        "against_doing_nothing": by_cause(arms, PRODUCT, NOTHING),
        "after_a_clear_failure": by_speed(arms),
        "large_amounts_left_out": difference(
            per_set(
                arms[PRODUCT],
                arms[REMINDERS],
                lambda purchase: purchase.checkout.amount_minor < HIGH_AMOUNT_MINOR,
            )
        ),
        "put_together_never_played": best_of_both(arms),
        "share_of_unclear_failures": even_share(arms),
        "safety_and_work": safety(arms),
        "work": work(arms),
        "final_evaluation_2_6": final_evaluation(arms),
        "sets_of_120_needed": {
            name: sets_needed(row["all"]["average"], row["all"]["spread"])
            for name, row in against.items()
        },
        "small_run_of_the_newer_simulation": small_run(root),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--save", action="store_true")
    found = build()
    if parser.parse_args().save:
        SAVED.write_text(json.dumps(found, indent=1) + "\n", encoding="utf-8", newline="\n")
        print(f"Saved: {SAVED.name}")
    elif found != json.loads(SAVED.read_text(encoding="utf-8")):
        raise SystemExit("DIFFERENT: the saved numbers do not follow from the saved logs")
    else:
        print(f"OK: every number follows from {len(SOURCES)} saved files. {LABEL}")


if __name__ == "__main__":
    main()
