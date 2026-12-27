"""Run the comparison that ``benchmarks/guard/README.md`` declares, and write everything down.

python -m app.evaluation.guard --output benchmarks/guard/results/new.json
"""

import argparse
import asyncio
import json
import logging
from collections import Counter
from pathlib import Path
from typing import Any, Final

from app.evaluation.guard.run import COUNTED, Way, compare, rates
from app.evaluation.guard.world import invent

SEEDS: Final = tuple(range(1, 11))
PURCHASES: Final = 1_000


def criteria(total: dict[str, dict[str, Any]]) -> dict[str, bool]:
    without, with_it = total[Way.NAIVE], total[Way.GUARDED]
    return {
        "C1_fewer_messages_after_payment": with_it["messages_after_payment"]
        < without["messages_after_payment"],
        "C2_no_charge_of_a_purchase_known_as_paid": with_it["charges_of_a_purchase_known_as_paid"]
        == 0,
        "C3_no_paid_purchase_is_charged_again": with_it["paid_twice"] == 0,
        "C4_no_message_after_a_stop_or_dispute": with_it["messages_after_stop_or_dispute"] == 0,
        "C5_no_message_before_the_promised_day": with_it["messages_before_the_promised_day"] == 0,
    }


async def run(seeds: tuple[int, ...] = SEEDS, purchases: int = PURCHASES) -> dict[str, Any]:
    by_seed = {
        str(seed): await compare([invent(seed, number) for number in range(purchases)])
        for seed in seeds
    }
    total: dict[str, dict[str, Any]] = {}
    for way in Way:
        parts: list[dict[str, Any]] = [item[way.value] for item in by_seed.values()]
        answers: dict[str, int] = {}
        for part in parts:
            for name, count in part["answers"].items():
                answers[name] = answers.get(name, 0) + count
        total[way.value] = {
            "purchases": sum(part["purchases"] for part in parts),
            **(sums := {name: sum(part[name] for part in parts) for name in COUNTED}),
            **rates(Counter(sums)),
            "answers": dict(sorted(answers.items())),
        }
    return {
        "kind_of_evidence": "simulation with invented purchases and our own assumptions",
        "criteria": criteria(total),
        "total": total,
        "by_seed": by_seed,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    arguments = parser.parse_args()
    if arguments.output is not None and arguments.output.exists():
        raise SystemExit("This result exists already. A run is never written over")
    # The invented outages would fill the screen. They are counted in the answers.
    logging.getLogger("reclaimrail.collect-guard").setLevel(logging.CRITICAL)
    result = asyncio.run(run())
    if arguments.output is not None:
        arguments.output.write_text(json.dumps(result, indent=1) + "\n", "utf-8")
    print(json.dumps({"criteria": result["criteria"], "total": result["total"]}, indent=1))


if __name__ == "__main__":
    main()
