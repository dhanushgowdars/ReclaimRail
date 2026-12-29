"""How much is left for an AI beside the rules? Read from saved results; nothing is played again.

    uv run python -m studies.ai_headroom.build            prints it
    uv run python -m studies.ai_headroom.build --save     writes results.json

No model is asked, no simulation runs and no evaluation case is opened: only the stored results of
earlier runs are read. A perfect chooser looks at what happened afterwards. Nobody can do that, so
its number is an upper limit and no forecast.
"""

import argparse
import json
from collections import defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from app.simulation.commercial.scoring import paired_range

API: Final = Path(__file__).resolve().parents[2]
COMMERCIAL: Final = API / "app/simulation/commercial/results/results.json"
LEARNING: Final = API / "app/simulation/commercial/learning/results/summary.json"
DIAGNOSIS: Final = API / "benchmarks/diagnosis/results/run-2.json"
RESULTS: Final = Path(__file__).with_name("results.json")

NOBODY: Final = "no_outreach"
PRODUCT: Final = "historical_reclaimrail"
RULES: Final = "rules_order_today"
# The saved arms that keep today's waiting, hours and approvals. Left out: the arms under "basic",
# which skip them, and those under "proposed", which nobody has approved.
ALLOWED: Final = (NOBODY, PRODUCT, RULES, "value_today")
# The list of the product today holds its own step and "nobody writes" (recovery_options.py).
ON_THE_LIST_TODAY: Final = (NOBODY, PRODUCT)
SETS_OF_EFF_03, BETTER_SETS_OF_EFF_03 = 10, 7

Case = Mapping[str, Any]
Sets = Sequence[Sequence[Case]]


def _net(case: Case) -> int:
    return int(case["net_minor"])


def best_afterwards(cases: Mapping[str, Sets], arms: Sequence[str]) -> list[list[Case]]:
    """For each purchase the arm that turned out best. The first one named wins a tie."""
    return [
        [max(same, key=_net) for same in zip(*(cases[arm][number] for arm in arms), strict=True)]
        for number in range(len(cases[arms[0]]))
    ]


def best_for_each_cause(cases: Mapping[str, Sets], arms: Sequence[str]) -> list[list[Case]]:
    """One arm for each hidden cause, chosen on the very purchases it is scored on. The cause is
    known here without a doubt, and the luck of the single customer is not."""
    sums: dict[str, dict[str, int]] = defaultdict(lambda: dict.fromkeys(arms, 0))
    for arm in arms:
        for case in (case for one_set in cases[arm] for case in one_set):
            sums[case["group"]][arm] += _net(case)
    chosen = {group: max(arms, key=lambda arm, of=of: of[arm]) for group, of in sums.items()}  # type: ignore[misc]
    return [
        [cases[chosen[case["group"]]][number][place] for place, case in enumerate(one_set)]
        for number, one_set in enumerate(cases[arms[0]])
    ]


def compared(ours: Sets, theirs: Sets) -> dict[str, Any]:
    """Money and sales on the same purchases, set by set, with the money rule of EFF-03."""
    gains = [
        [_net(a) - _net(b) for a, b in zip(ours_set, theirs_set, strict=True)]
        for ours_set, theirs_set in zip(ours, theirs, strict=True)
    ]
    per_set = [sum(one_set) for one_set in gains]
    every = sorted((gain for one_set in gains for gain in one_set), reverse=True)
    largest = every[:3]
    without = [list(one_set) for one_set in gains]
    for gain in largest:
        place = next(one_set for one_set in without if gain in one_set)
        place.remove(gain)
    found, rest = paired_range(per_set), paired_range([sum(one_set) for one_set in without])
    assert found is not None and rest is not None
    better = sum(gain > 0 for gain in per_set)
    return {
        "purchases": len(every),
        "purchases_with_a_better_arm": sum(gain > 0 for gain in every),
        "of_these_by_a_sale": sum(
            a["sales"] > b["sales"]
            for ours_set, theirs_set in zip(ours, theirs, strict=True)
            for a, b in zip(ours_set, theirs_set, strict=True)
        ),
        "gain_minor": sum(every),
        "gain_per_set_minor": per_set,
        "range_per_set_minor": found,
        "three_largest_gains_minor": largest,
        "without_the_three_largest": {
            "gain_minor": sum(every) - sum(largest),
            "range_per_set_minor": rest,
        },
        "sets": len(per_set),
        "sets_better": better,
        "rule_of_eff_03": {
            "whole_range_above_zero": found["low"] > 0,
            "whole_range_above_zero_without_the_three_largest": rest["low"] > 0,
            "enough_sets": len(per_set) >= SETS_OF_EFF_03,
            "better_in_enough_sets": better >= BETTER_SETS_OF_EFF_03,
        },
    }


def strategist() -> dict[str, Any]:
    cases = json.loads(COMMERCIAL.read_text(encoding="utf-8"))["cases"]
    perfect = best_afterwards(cases, ALLOWED)
    known_cause = best_for_each_cause(cases, ALLOWED)
    learned = json.loads(LEARNING.read_text(encoding="utf-8"))
    return {
        "source": "saved smoke run of M2, 3 sets of 40 invented purchases. SIMULATION",
        "allowed_arms": list(ALLOWED),
        "perfect_chooser_against_todays_product": compared(perfect, cases[PRODUCT]),
        "perfect_chooser_against_simple_rules": compared(perfect, cases[RULES]),
        "perfect_chooser_with_only_the_list_of_today_against_todays_product": compared(
            best_afterwards(cases, ON_THE_LIST_TODAY), cases[PRODUCT]
        ),
        "best_arm_for_each_hidden_cause_against_todays_product": compared(
            known_cause, cases[PRODUCT]
        ),
        "best_arm_for_each_hidden_cause_against_simple_rules": compared(known_cause, cases[RULES]),
        # Another saved study: more options than the product has, and chances that are invented.
        "learning_study_per_purchase_minor": {
            "source": "saved study C1. SIMULATION. 'best' knows the true chances",
            **{
                f"{size}/{world}": {
                    "runs": row["repetitions"],
                    **{
                        name: row["per_purchase_minor"][name]
                        for name in ("fixed", "fitting_hint", "learner", "best")
                    },
                    "best_over_fitting_hint": row["per_purchase_minor"]["best"]
                    - row["per_purchase_minor"]["fitting_hint"],
                    "best_over_learner": row["per_purchase_minor"]["best"]
                    - row["per_purchase_minor"]["learner"],
                }
                for size in ("learner", "small_shop")
                for world, row in learned[size].items()
            },
        },
    }


def diagnosis() -> dict[str, Any]:
    saved = json.loads(DIAGNOSIS.read_text(encoding="utf-8"))
    cases, reasons = saved["eff_01"]["rules"]["cases"], saved["documented_reasons"]
    several = [case for case in cases if len(case["causes"]) > 1]
    return {
        "source": "saved run 2 of the rules. TEST, invented cases and published texts",
        "eff_01": {
            "cases": len(cases),
            "wrong": [case["id"] for case in cases if not case["right"]],
            "cannot_be_known_and_rightly_so": [
                case["id"] for case in cases if case["given"] == "cannot_be_known" and case["right"]
            ],
            "evidence_missing": [
                case["id"] for case in cases if case["given"] == "evidence_missing"
            ],
            # Only here the product would ask a model.
            "more_than_one_cause": [case["id"] for case in several],
            "of_these_with_an_agreed_best_cause": {
                case["id"]: "rules_right" if case["best_single_cause"] else "rules_wrong"
                for case in several
                if case["best_single_cause"] is not None
            },
        },
        "documented_reasons": {
            "of": reasons["of"],
            "right": reasons["documented_right"],
            "wrong": [item["reason"] for item in reasons["different"] if item["label"]],
            "text_names_no_cause_and_the_table_does": [
                item["reason"] for item in reasons["different"] if not item["label"]
            ],
        },
    }


def build() -> dict[str, Any]:
    return {
        "what": "Upper limits from saved results. No forecast, no new run, no model",
        "strategist": strategist(),
        "diagnosis": diagnosis(),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--save", action="store_true")
    text = json.dumps(build(), indent=1) + "\n"
    if parser.parse_args().save:
        RESULTS.write_text(text, encoding="utf-8", newline="\n")
    else:
        print(text)


if __name__ == "__main__":
    main()
