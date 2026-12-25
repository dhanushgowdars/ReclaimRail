"""Why most simulated approvals come after the customer has left.

    python -m studies.approval_timing.study write | check

Reads the saved logs of the experiment "classification" (known development purchases) and plays
nothing again: no new run, no database, no provider, no AI, no protected purchases. It can say
where time went. It cannot say what another rule would earn, because no other rule was played.
"""

import gzip
import json
import sys
from collections import Counter
from hashlib import sha256
from pathlib import Path
from statistics import median
from typing import Any, Final

from app.domain.payments import VagueFailures
from app.simulation.assumptions import DEFAULT_ASSUMPTIONS
from app.simulation.breakdown import by_purchase, failure_is_uncertain, person_tasks
from app.simulation.purchases import build_purchases

LOGS: Final = Path(__file__).parents[2] / "app/simulation/results/classification/logs.json.gz"
RESULTS: Final = Path(__file__).parent / "results.json"
SETUP: Final = "B. Caution: 24 h, then a person"
HOLD: Final = 24 * 60
LEFT: Final = "customer had left"


def study() -> dict[str, Any]:
    raw = LOGS.read_bytes()
    runs = [run for run in json.loads(gzip.decompress(raw))["runs"] if run["candidate"] == SETUP]
    results: Counter[str] = Counter()
    late: Counter[str] = Counter()
    per_purchase: Counter[int] = Counter()
    by_reason: dict[str, Counter[str]] = {}
    delays: list[float] = []
    patience: list[float] = []
    contactable_waiting = gone_in_hold = gone_without_permission = 0
    for run in runs:
        purchases = build_purchases(run["seed"], run["size"])
        entries = by_purchase(run["log"])
        tasks = [
            task
            for task in person_tasks(purchases, run["log"], VagueFailures.CAUTION)
            if task["task"] == "approval"
        ]
        per_purchase.update(Counter(Counter(task["purchase"] for task in tasks).values()))
        first: set[int] = set()
        for task in tasks:
            purchase = purchases.purchases[task["purchase"]]
            reason = (
                "both"
                if task["high_amount"] and task["uncertain_failure"]
                else "unclear failure only"
                if task["uncertain_failure"]
                else "amount only"
                if task["high_amount"]
                else "later unclear failure of the same purchase"
            )
            results[task["result"]] += 1
            by_reason.setdefault(reason, Counter())[task["result"]] += 1
            if task["purchase"] not in first and task["uncertain_failure"]:
                delays.append(task["minutes_after_failure"] - HOLD)
            if task["result"] == LEFT:
                stays = purchase.hidden.gives_up_after
                if task["purchase"] in first:
                    late["asked again for a purchase that was already approved once"] += 1
                elif not task["uncertain_failure"]:
                    late["no wait for a clear first failure, but the person came too late"] += 1
                elif stays < HOLD:
                    late["had left before the 24 hours were over"] += 1
                else:
                    late["left between the end of the 24 hours and the answer"] += 1
            first.add(task["purchase"])
        for purchase in purchases.purchases:
            if not failure_is_uncertain(purchase, VagueFailures.CAUTION):
                continue
            paid = any(
                entry["what"] == "payment_succeeded"
                and entry["at"] < purchase.checkout.failed_at + HOLD
                for entry in entries[purchase.checkout.number]
            )
            if paid:
                continue
            stays = purchase.hidden.gives_up_after
            if not purchase.checkout.contact_allowed:
                gone_without_permission += 1
                continue
            patience.append(stays)
            contactable_waiting += 1
            gone_in_hold += stays < HOLD
    minutes = DEFAULT_ASSUMPTIONS.approval_minutes
    opens, closes = DEFAULT_ASSUMPTIONS.working_hours
    return {
        "label": "Simulation. Known development purchases. No new run.",
        "logs_sha256": sha256(raw).hexdigest(),
        "purchases": sum(run["size"] for run in runs),
        "approvals": sum(results.values()),
        "result": dict(sorted(results.items())),
        "result_by_reason": {
            name: dict(sorted(found.items())) for name, found in sorted(by_reason.items())
        },
        "why_the_customer_had_left": dict(sorted(late.items())),
        "approvals_per_purchase": {str(key): per_purchase[key] for key in sorted(per_purchase)},
        "first_approval_after_the_hold_minutes": {
            "median": round(median(delays)),
            "longest": round(max(delays)),
            "more_than_60": sum(delay > 60 for delay in delays),
            "all": len(delays),
        },
        "unclear_first_failure_unpaid_after_24_hours": {
            "may_be_contacted": contactable_waiting,
            "of_these_already_gone": gone_in_hold,
            "may_not_be_contacted": gone_without_permission,
            "median_minutes_until_the_customer_leaves": round(median(patience)),
        },
        "person_minutes": sum(results.values()) * minutes,
        "person_minutes_after_the_customer_left": results[LEFT] * minutes,
        "person_works_from_to": [opens, closes],
    }


def main(command: str) -> int:
    found = study()
    if command == "write":
        RESULTS.write_text(json.dumps(found, indent=1) + "\n", encoding="utf-8")
    elif json.loads(RESULTS.read_text(encoding="utf-8")) != found:
        print("The saved result differs from the saved logs")
        return 1
    print(json.dumps(found, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "check"))
