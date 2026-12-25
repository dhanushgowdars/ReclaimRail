"""Which sales an option won or lost, and whether they came from a message at night.

Written AFTER the results were known. It explains them and changes no verdict.
"""

from collections.abc import Mapping
from typing import Any

from app.simulation.assumptions import DEFAULT_ASSUMPTIONS
from app.simulation.breakdown import by_purchase
from app.simulation.scoring import score_cases
from studies.approval_options.study import HERE, NOTHING, SEEDS, TODAY, purchases_of, unpack


def _message_that_sold(entries: list[dict[str, Any]]) -> float | None:
    paid = [e["at"] for e in entries if e["what"] == "payment_succeeded"]
    sent = [e["at"] for e in entries if e["what"] == "message_sent" and paid and e["at"] < paid[0]]
    return sent[-1] if sent else None


def different_sales() -> list[dict[str, Any]]:
    arms: dict[tuple[str, str], dict[str, Mapping[str, Any]]] = {}
    for run in unpack(HERE / "logs.json.gz")["runs"]:
        arms.setdefault((run["condition"], run["option"]), {})[run["seed"]] = run
    opens, closes = DEFAULT_ASSUMPTIONS.working_hours
    found = []
    for (condition, option), sets in arms.items():
        if option in {TODAY, NOTHING}:
            continue
        for seed in SEEDS:
            purchases = purchases_of(seed)
            mine, today = sets[seed]["log"], arms[condition, TODAY][seed]["log"]
            pairs = zip(score_cases(purchases, mine), score_cases(purchases, today), strict=True)
            for purchase, (a, b) in zip(purchases.purchases, pairs, strict=True):
                if a.paid == b.paid:
                    continue
                log = by_purchase(mine if a.paid else today)[purchase.checkout.number]
                at = _message_that_sold(log)
                found.append(
                    {
                        "condition": condition,
                        "option": option,
                        "set": seed,
                        "won": bool(a.paid),
                        "amount_minor": a.amount_minor,
                        "hour_of_the_message": None if at is None else round(at % 1440 / 60, 1),
                        "at_night": at is not None and not opens * 60 <= at % 1440 < closes * 60,
                    }
                )
    return found


if __name__ == "__main__":
    for sale in different_sales():
        print(*sale.values(), sep=" | ")
