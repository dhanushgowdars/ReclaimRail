"""Questions that came up only after the result was known. Hints, no claims.

python -m studies.commercial_effect.afterwards           is afterwards.json still right?
python -m studies.commercial_effect.afterwards --save    writes it
"""

import argparse
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from app.simulation.commercial.purchases import build_commercial
from app.simulation.commercial.runner import HISTORICAL
from app.simulation.commercial.scoring import as_dicts, score_cases
from app.simulation.resumable import unpack
from studies.commercial_effect import design
from studies.commercial_effect.design import (
    CHECKOUTS,
    EVERY_ARM,
    FAST_LINKS,
    FAST_ORDER,
    MONEY,
    NEW_RULES,
    SETS,
    SLOW_LINKS,
    TODAYS_RULES,
)
from studies.commercial_effect.study import LOGS

AFTERWARDS: Final = Path(__file__).with_name("afterwards.json")
LARGE: Final = 1_000_000
PAIRS: Final = (
    ("rule_1_only", TODAYS_RULES),
    ("rule_2_only", TODAYS_RULES),
    (FAST_LINKS, SLOW_LINKS),
    (FAST_ORDER, SLOW_LINKS),
    (HISTORICAL, SLOW_LINKS),
    (HISTORICAL, TODAYS_RULES),
)


def afterwards(logs: Mapping[str, Sequence[Any]]) -> dict[str, Any]:
    cases = {
        arm: [
            as_dicts(score_cases(build_commercial(seed, CHECKOUTS), log))
            for seed, log in zip(SETS, logs[arm], strict=True)
        ]
        for arm in EVERY_ARM
    }
    small = {
        arm: [[case for case in one if case["amount_minor"] < LARGE] for one in found]
        for arm, found in cases.items()
    }

    def first_sets(rival: str) -> int:
        pairs = zip(
            design.per_set(cases, NEW_RULES, MONEY),
            design.per_set(cases, rival, MONEY),
            strict=True,
        )
        gaps = [a - b for a, b in pairs][: len(design.WORLD_SETS)]
        return round(sum(gaps) / len(gaps))

    def lost_sales(rival: str) -> list[dict[str, Any]]:
        return [
            {
                "set": seed,
                "checkout": a["purchase"],
                "cause": a["group"],
                "amount_minor": a["amount_minor"],
                "a_person_refused": bool(a["approvals_refused"]),
                "messages_of_ours_and_theirs": [a["messages"], b["messages"]],
            }
            for seed, ours, theirs in zip(SETS, cases[NEW_RULES], cases[rival], strict=True)
            for a, b in zip(ours, theirs, strict=True)
            if a["sales"] < b["sales"]
        ]

    rivals = (SLOW_LINKS, FAST_LINKS, FAST_ORDER)
    return {
        "label": "SIMULATION. Asked after the result was known. No claim.",
        "new_rules_minus_below_10000_rupees": {
            rival: design.against(small, NEW_RULES, rival).as_dict() for rival in rivals
        },
        "new_rules_minus_in_the_ten_sets_of_the_other_worlds_minor": {
            rival: first_sets(rival) for rival in rivals
        },
        "sales_that_the_rival_made_and_we_did_not": {rival: lost_sales(rival) for rival in rivals},
        "between_other_approaches": {
            f"{one} minus {other}": design.against(cases, one, other).as_dict()
            for one, other in PAIRS
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--save", action="store_true")
    found = json.loads(json.dumps(afterwards(unpack(LOGS)["logs"])))
    if parser.parse_args().save:
        AFTERWARDS.write_text(json.dumps(found, indent=1) + "\n", "utf-8")
    elif found != json.loads(AFTERWARDS.read_text("utf-8")):
        raise SystemExit("afterwards.json does not follow from the saved logs")
    print("OK: afterwards.json follows from the saved logs")


if __name__ == "__main__":
    main()
