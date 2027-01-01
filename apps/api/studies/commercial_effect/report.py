"""Money, customers and work of the new rules, beside each other approach. Reads the saved logs.

    python -m studies.commercial_effect.report           is details.json still right?
    python -m studies.commercial_effect.report --save    writes it

Written while the run was going on, before any result was seen. The three answers of the plan are
in `results.json` and only they are claims. Everything here is description: many numbers, no range
is corrected for that.
"""

import argparse
import json
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from app.simulation.commercial.purchases import build_commercial
from app.simulation.commercial.runner import NOTHING
from app.simulation.commercial.scoring import as_dicts, compare, score_cases
from app.simulation.resumable import unpack
from studies.commercial_effect import design
from studies.commercial_effect.design import CHECKOUTS, EVERY_ARM, NEW_RULES, SETS
from studies.commercial_effect.study import LOGS

DETAILS: Final = Path(__file__).with_name("details.json")
MONEY: Final = ("net_minor", "kept_minor", "sales", "paid_after_end")
CUSTOMERS: Final = (
    "messages",
    "messages_after_payment_known",
    "messages_after_payment_readable",
    "messages_after_payment_unknown",
    "messages_after_end",
    "customers_annoyed",
    "duplicate_captures",
    "duplicate_captures_by_recovery",
    "temporary_double_debits_by_recovery",
    "complaints",
)
WORK: Final = ("person_tasks", "person_minutes", "approvals_asked", "approvals_too_late")
LARGEST: Final = 3

Found = dict[str, Any]
Sets = Sequence[Sequence[Mapping[str, Any]]]


def lost_and_won(ours: Sets, theirs: Sets) -> Found:
    """Single sales that went one way or the other, and who these customers were."""
    won, lost = Counter[str](), Counter[str]()
    gaps = []
    for seed, mine, other in zip(SETS, ours, theirs, strict=True):
        for a, b in zip(mine, other, strict=True):
            if a["sales"] > b["sales"]:
                won[a["group"]] += 1
            elif a["sales"] < b["sales"]:
                lost[a["group"]] += 1
            gaps.append((a["net_minor"] - b["net_minor"], seed, a["purchase"], a["group"]))
    gaps.sort(key=lambda gap: gap[0])
    without = sum(gap[0] for gap in gaps[:-LARGEST]) / len(SETS)
    return {
        "sales_won": sum(won.values()),
        "sales_lost": sum(lost.values()),
        "won_by_cause": dict(sorted(won.items())),
        "lost_by_cause": dict(sorted(lost.items())),
        "money_a_set_without_our_three_largest_gains": round(without),
        "our_largest_losses": [
            {"set": seed, "checkout": number, "cause": cause, "net_minor": gap}
            for gap, seed, number, cause in gaps[:LARGEST]
        ],
    }


def money_by_cause(ours: Sets, theirs: Sets) -> dict[str, int]:
    sums = Counter[str]()
    for mine, other in zip(ours, theirs, strict=True):
        for a, b in zip(mine, other, strict=True):
            sums[a["group"]] += a["net_minor"] - b["net_minor"]
    return {cause: round(value / len(SETS)) for cause, value in sorted(sums.items())}


def signs(worlds: Mapping[str, Mapping[str, Sequence[Mapping[str, Any]]]], rival: str) -> Found:
    """In how many worlds are the new rules behind on average? Ten sets each, no claim."""
    behind = {
        world: round(gap)
        for world, found in worlds.items()
        for gap in (
            sum(
                a["net_minor"] - b["net_minor"]
                for a, b in zip(found[NEW_RULES], found[rival], strict=True)
            )
            / len(design.WORLD_SETS),
        )
        if gap <= 0
    }
    return {"worlds": len(worlds), "not_ahead": len(behind), "where": behind}


def details(saved: Mapping[str, Any]) -> Found:
    scores = {
        arm: [
            score_cases(build_commercial(seed, CHECKOUTS), log)
            for seed, log in zip(SETS, saved["logs"][arm], strict=True)
        ]
        for arm in EVERY_ARM
    }
    cases = {arm: [as_dicts(one) for one in found] for arm, found in scores.items()}
    rivals = [arm for arm in EVERY_ARM if arm != NEW_RULES]
    return {
        "label": "SIMULATION. Description beside the three answers. No claim rests on it.",
        "new_rules_minus": {
            rival: {
                "differences_a_set": {
                    name: design.against(cases, NEW_RULES, rival, name).as_dict()
                    for name in (*MONEY, *CUSTOMERS, *WORK)
                },
                "single_sales": lost_and_won(cases[NEW_RULES], cases[rival]),
                "money_a_set_by_cause_minor": money_by_cause(cases[NEW_RULES], cases[rival]),
                **({"other_worlds": signs(saved["worlds"], rival)} if rival in design.ARMS else {}),
            }
            for rival in rivals
        },
        "every_approach_minus_nobody_writes_minor": {
            arm: design.against(cases, arm, NOTHING).as_dict()
            for arm in EVERY_ARM
            if arm != NOTHING
        },
        "in_a_shop_with_the_natural_mix_for_100_checkouts_minor": {
            arm: compare(scores[arm], scores[NOTHING])["extra_net_natural_mix_per_100_minor"]
            for arm in EVERY_ARM
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--save", action="store_true")
    found = json.loads(json.dumps(details(unpack(LOGS))))
    if parser.parse_args().save:
        DETAILS.write_text(json.dumps(found, indent=1) + "\n", "utf-8")
    elif found != json.loads(DETAILS.read_text("utf-8")):
        raise SystemExit("details.json does not follow from the saved logs")
    print("OK: details.json follows from the saved logs")


if __name__ == "__main__":
    main()
