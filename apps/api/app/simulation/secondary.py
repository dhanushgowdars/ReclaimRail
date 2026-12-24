"""Extra tables next to the main score. They explain a result and never rank anything.

    python -m app.simulation.secondary timing
    python -m app.simulation.secondary classification

Everything is rebuilt from saved logs, so the tables can be checked like every other number.
"""

import argparse
import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from random import Random
from statistics import mean, median, stdev
from typing import Any, Final

from app.simulation.assumptions import DEFAULT_ASSUMPTIONS
from app.simulation.breakdown import HIGH_AMOUNT_MINOR, by_purchase
from app.simulation.luck import Luck
from app.simulation.purchases import PurchaseSet, SimulatedPurchase, build_purchases
from app.simulation.scoring import CaseScore, score_cases

NOTHING: Final = "Do nothing"
# Rupees for one double payment caused by recovery, and for one message after a payment.
DOUBLE_PRICES: Final = (0, 500, 1_000, 2_500, 5_000, 10_000)
MESSAGE_PRICES: Final = (0, 10, 50, 100, 500)
RESAMPLES: Final = 10_000


class AfterPayment(StrEnum):
    KNOWN = "known paid before communication"
    DISCOVERABLE = "discoverable before communication"
    UNOBSERVABLE = "unobservable at communication time"


@dataclass(frozen=True, slots=True)
class LateMessage:
    seed: str
    purchase: int
    group: AfterPayment
    amount_minor: int
    reason: str
    minutes_after_payment: float
    minutes_until_notice: float


def messages_after_payment(purchases: PurchaseSet, log: Any) -> list[LateMessage]:
    """Every message to somebody who had paid, and what could have been known then."""
    entries = by_purchase(log)
    return [
        late
        for purchase in purchases.purchases
        for late in _late_messages(purchases.seed, purchase, entries[purchase.checkout.number])
    ]


def _late_messages(
    seed: str, purchase: SimulatedPurchase, entries: Sequence[Mapping[str, Any]]
) -> Iterable[LateMessage]:
    checkout, luck = purchase.checkout, Luck(f"{seed}/world")
    paid: list[tuple[float, float, str]] = []
    for entry in entries:
        if entry["what"] == "payment_succeeded":
            # The world decides with exactly this call when the notice arrives.
            delay = luck.minutes(
                DEFAULT_ASSUMPTIONS.webhook_delay,
                checkout.number,
                "webhook",
                entry["payment"],
                "captured",
            )
            paid.append((entry["at"], entry["at"] + delay, entry["via"]))
        if entry["what"] != "message_sent" or not entry["already_paid"]:
            continue
        now = entry["at"]
        first_paid_at, _, _ = paid[0]
        # Only a customer's own second try can use an order we have never heard of.
        unheard = purchase.hidden.own_retry_new_order
        if any(notice <= now for _, notice, _ in paid):
            group = AfterPayment.KNOWN
        elif any(via != "own_retry" or not unheard for _, _, via in paid):
            group = AfterPayment.DISCOVERABLE
        else:
            group = AfterPayment.UNOBSERVABLE
        yield LateMessage(
            seed=seed,
            purchase=checkout.number,
            group=group,
            amount_minor=checkout.amount_minor,
            reason=checkout.error_reason,
            minutes_after_payment=round(now - first_paid_at, 2),
            minutes_until_notice=round(min(notice for _, notice, _ in paid) - now, 2),
        )


def bootstrap(
    values: Sequence[float], *, tail: float = 0.025, draws: int = RESAMPLES
) -> tuple[int, int]:
    """Where the averages lie when whole sets are drawn again and again, without both tails."""
    luck = Random("secondary-report")  # noqa: S311 - a report, not a secret
    averages = sorted(mean(luck.choices(values, k=len(values))) for _ in range(draws))
    cut = int(draws * tail)
    return round(averages[cut]), round(averages[draws - cut - 1])


def _versus(
    mine: Mapping[str, Sequence[CaseScore]], theirs: Mapping[str, Sequence[CaseScore]]
) -> dict[str, Any]:
    """Our result minus theirs, on the same customers with the same luck."""

    def gap(keep: Any = lambda case: True) -> dict[str, int]:
        return {
            seed: sum(case.net_minor for case in mine[seed] if keep(case))
            - sum(case.net_minor for case in theirs[seed] if keep(case))
            for seed in mine
        }

    def count(name: str) -> int:
        return sum(
            getattr(their, name) - getattr(our, name)
            for seed in mine
            for our, their in zip(mine[seed], theirs[seed], strict=True)
        )

    by_set = gap()
    total, values = sum(by_set.values()), list(by_set.values())
    fewer_doubles, fewer_messages = (
        count("double_payments_from_recovery"),
        count("messages_after_payment"),
    )
    differences = sorted(
        our.net_minor - their.net_minor
        for seed in mine
        for our, their in zip(mine[seed], theirs[seed], strict=True)
    )
    return {
        "total_minor": total,
        "by_set_minor": by_set,
        "sets_better": sum(value > 0 for value in values),
        "sets_worse": sum(value < 0 for value in values),
        "average_per_set_minor": round(mean(values)),
        "median_per_set_minor": round(median(values)),
        "spread_between_sets_minor": round(stdev(values)) if len(values) > 1 else None,
        "average_95_percent_minor": list(bootstrap(values)),
        "without_high_amounts_minor": sum(
            gap(lambda case: case.amount_minor < HIGH_AMOUNT_MINOR).values()
        ),
        "without_three_largest_each_way_minor": sum(differences[3:-3]),
        "fewer_double_payments": fewer_doubles,
        "fewer_messages_after_payment": fewer_messages,
        # Two ways to describe one gap. They must not be added. None: no such price exists.
        "break_even_per_double_payment_minor": _break_even(total, fewer_doubles),
        "break_even_per_message_minor": _break_even(total, fewer_messages),
    }


def _break_even(total: int, fewer: int) -> int | None:
    """The price of one harm at which both results are equal, when we earn less but harm less."""
    return round(-total / fewer) if total < 0 and fewer > 0 else None


def report(runs: Iterable[Mapping[str, Any]], *, ours: Sequence[str]) -> dict[str, Any]:
    """``runs`` holds the saved log of every approach on every set, "Do nothing" included."""
    scores: dict[str, dict[str, tuple[CaseScore, ...]]] = {}
    late: dict[str, list[LateMessage]] = {}
    work: dict[str, dict[str, dict[str, float]]] = {}
    for run in runs:
        name, purchases = run["candidate"], build_purchases(run["seed"], run["size"])
        scores.setdefault(name, {})[run["seed"]] = score_cases(purchases, run["log"])
        late.setdefault(name, []).extend(messages_after_payment(purchases, run["log"]))
        tasks = work.setdefault(name, {})
        for entry in run["log"]:
            if entry["what"] == "person_worked":
                task = tasks.setdefault(entry["task"], {"tasks": 0, "minutes": 0.0})
                task["tasks"] += 1
                task["minutes"] += entry["minutes"]
    seeds = scores[NOTHING].keys()
    if any(sets.keys() != seeds for sets in scores.values()):
        raise ValueError("Every approach must have played the same sets")

    approaches: dict[str, Any] = {}
    for name, sets in scores.items():
        cases = [case for own in sets.values() for case in own]
        net = sum(case.net_minor for case in cases)
        doubles = sum(case.double_payments_from_recovery for case in cases)
        strict = sum(case.messages_after_payment for case in cases)
        if len(late[name]) != strict:
            raise AssertionError(f"{name}: every message after a payment needs one group")
        nothing = sum(case.net_minor for own in scores[NOTHING].values() for case in own)
        approaches[name] = {
            "purchases": len(cases),
            "paid": sum(case.paid for case in cases),
            "net_minor": net,
            "better_than_nothing_minor": net - nothing,
            "double_payments_from_recovery": doubles,
            "messages": sum(case.messages for case in cases),
            "messages_without_permission": sum(case.messages_without_permission for case in cases),
            "messages_after_payment": strict,
            "messages_after_payment_by_group": {
                group.value: sum(item.group is group for item in late[name])
                for group in AfterPayment
            },
            "harm_per_1000_purchases": {
                "double_payments_from_recovery": round(1000 * doubles / len(cases), 2),
                "messages_after_payment": round(1000 * strict / len(cases), 2),
            },
            "net_at_other_prices_minor": {
                f"double payment Rs {double}": {
                    f"message Rs {message}": net - 100 * (double * doubles + message * strict)
                    for message in MESSAGE_PRICES
                }
                for double in DOUBLE_PRICES
            },
            "person": {
                "tasks": sum(case.person_tasks for case in cases),
                "cost_minor": sum(case.person_cost_minor for case in cases),
                "tasks_per_100_purchases": round(
                    100 * sum(case.person_tasks for case in cases) / len(cases), 1
                ),
                "by_task": dict(sorted(work[name].items())),
            },
        }
    return {
        "label": "Secondary. Simulation on development purchases. Never used to rank.",
        "approaches": approaches,
        "ours_minus_theirs": {
            name: {other: _versus(scores[name], scores[other]) for other in scores if other != name}
            for name in ours
        },
        "our_messages_after_payment": {
            name: [
                {
                    "seed": item.seed,
                    "purchase": item.purchase,
                    "group": item.group.value,
                    "amount_minor": item.amount_minor,
                    "failure_reason": item.reason,
                    "minutes_after_payment": item.minutes_after_payment,
                    "minutes_until_notice": item.minutes_until_notice,
                }
                for item in late[name]
            ]
            for name in ours
        },
    }


def main() -> None:
    # Imported here: ``resumable`` uses the report above for its own results.
    from app.simulation.resumable import saved_report

    parser = argparse.ArgumentParser(prog="python -m app.simulation.secondary")
    parser.add_argument("experiment", choices=("timing", "classification"))
    print(json.dumps(saved_report(parser.parse_args().experiment), indent=1, sort_keys=True))


if __name__ == "__main__":
    main()
