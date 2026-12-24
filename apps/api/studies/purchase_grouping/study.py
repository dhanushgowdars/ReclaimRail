"""Stress test "without purchase grouping" (roadmap 2.6, DEC-091). Development purchases only.

    python -m studies.purchase_grouping.study declare
    python -m studies.purchase_grouping.study run --folder FOLDER
    python -m studies.purchase_grouping.study collect --folder FOLDER
    python -m studies.purchase_grouping.study check

It lives outside ``app``, so the locked product, simulator and final evaluation stay as they are.
Two runs differ in one thing: whether ReclaimRail can read the shop's purchase number.
"""

import argparse
import asyncio
import inspect
import json
import os
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import replace
from pathlib import Path
from statistics import mean, stdev
from typing import Any, Final

from sqlalchemy import select

from app.core.config import get_settings
from app.db.models.payment import PaymentAttempt
from app.db.models.recovery import RecoveryCase
from app.simulation.approaches import DoNothing
from app.simulation.breakdown import by_purchase
from app.simulation.database import SimulationDatabases
from app.simulation.experiments import CAUTION, CLASSIFICATION, LOCKED_SEEDS
from app.simulation.final import checked_lock
from app.simulation.purchases import PurchaseSet, build_purchases
from app.simulation.reclaimrail import ReclaimRail
from app.simulation.resumable import (
    RESULTS,
    code_version,
    only_one,
    order_free,
    pack,
    unpack,
    write_whole,
)
from app.simulation.runner import digest, no_network
from app.simulation.scoring import CaseScore, score_cases
from app.simulation.secondary import AfterPayment, bootstrap, messages_after_payment
from app.simulation.tools import PaymentView, ShopTools, Webhook
from app.simulation.world import World

HERE: Final = Path(__file__).parent
WITH, WITHOUT, NOTHING = "with grouping", "without grouping", "do nothing"
ASSUMED: Final = "as assumed"
STRESS: Final = "every own retry opens a new order"
SEEDS: Final = dict(CLASSIFICATION.seeds)
# Student's t for ten sets, two-sided 95%.
T_10_SETS: Final = 2.262157

DECLARATION: Final[Mapping[str, Any]] = {
    "name": "purchase-grouping",
    "label": "Development only. Simulation. Not part of the final evaluation.",
    "requirement": "roadmap 2.6; F-31, F-37, P23-05; DEC-091",
    "hypotheses": [
        "H1, safety: without grouping there are more messages after a payment and more double "
        "payments caused by our link, because a payment on a second order does not stop the "
        "recovery of the first one.",
        "H2, contact and work: without grouping some customers get two recovery cases, two links "
        "and more than two messages.",
        "H3, money: open. More contact can sell more. A gain would not make it safer.",
    ],
    "with": "Option B as locked. Orders with the same shop purchase number (order or payment note "
    "purchase_id) are one purchase: one case, one hold, one message limit, one 'paid' state.",
    "without": "The same product code and settings. The shop's purchase number is removed from the "
    "webhooks and from the order answers that ReclaimRail reads, as if the shop never sent it. "
    "Every order is then its own purchase.",
    "still_on": [
        "several payments on one order are still one purchase",
        "a payment on our own link still belongs to the case that made the link",
        "holds, approvals, limits per purchase, permission, the check before each message, link "
        "withdrawal, reminder, crash safety, rule monitor",
    ],
    "worlds": {
        ASSUMED: "the purchases exactly as they are: 30% of own retries open a new order",
        STRESS: "the same purchases, but every own retry opens a new order. A stress test, not a "
        "forecast. Everything else about the customers is the same",
    },
    "sets": SEEDS,
    "matched": "Same purchases, customers, outage, named luck, clock and person in both arms.",
    "metrics": [
        "net gain",
        "purchases paid",
        "purchases recovered and lost against doing nothing",
        "double payments, all and caused by our link",
        "messages after a payment, all and by group",
        "messages",
        "customers with more than two messages",
        "customers with two recovery cases",
        "links",
        "person tasks and minutes",
        "complaints",
        "broken product rules",
    ],
    "rules": [
        "Counts for safety and contact decide H1 and H2. For money the paired 95% t range over "
        "ten sets and the bootstrap are shown. Both describe, neither proves.",
        "Only purchases whose customer opens a second order can differ. Their number is shown.",
        "Every run is kept. Results that speak against grouping are reported first.",
        "Nothing is tuned from this. Option B, the lock and the final evaluation do not change.",
    ],
    "limits": [
        "The share of second orders (30% of own retries) is an assumption, not Razorpay data.",
        "A purchase has at most two shop orders here. The shop always sends a correct number.",
        "Without a number the product cannot see a double payment over two orders, so the customer "
        "complains instead of a person noticing it. That is an effect of grouping, not an error.",
        "The rule monitor cannot see a rule that is broken across two orders it cannot connect. "
        "So the counts come from the simulated customers, not from the monitor.",
        "The purchases are known. This explains; it is no fresh test.",
    ],
}


class HiddenNumber:
    """The shop's tools for an approach that is never told the purchase number."""

    def __init__(self, tools: ShopTools) -> None:
        self._tools = tools

    def __getattr__(self, name: str) -> Any:
        return getattr(self._tools, name)

    def order_payments(self, order_id: str) -> tuple[PaymentView, ...]:
        return tuple(
            replace(payment, shop_number=None) for payment in self._tools.order_payments(order_id)
        )


def without_number(webhook: Webhook) -> Webhook:
    notes = {key: value for key, value in webhook.payment["notes"].items() if key != "purchase_id"}
    entity = {**webhook.payment, "notes": notes}
    return Webhook(
        webhook.event_id, {**webhook.payload, "payload": {"payment": {"entity": entity}}}
    )


class Studied:
    """ReclaimRail, unchanged, with or without the number. Also counts its recovery cases."""

    name = "reclaimrail"

    def __init__(self, product: ReclaimRail, *, grouped: bool) -> None:
        self.product, self.grouped = product, grouped
        self.cases: list[str] = []

    async def start(self, tools: ShopTools) -> None:
        await self.product.start(tools if self.grouped else HiddenNumber(tools))

    async def webhook(self, webhook: Webhook, now: float) -> None:
        await self.product.webhook(webhook if self.grouped else without_number(webhook), now)

    async def tick(self, now: float) -> None:
        await self.product.tick(now)

    async def finish(self) -> None:
        async with self.product.engine.connect() as connection:
            rows = await connection.scalars(
                select(PaymentAttempt.provider_payment_id).join(
                    RecoveryCase, RecoveryCase.payment_attempt_id == PaymentAttempt.id
                )
            )
            self.cases = sorted(rows)


def purchases_of(world: str, seed: str) -> PurchaseSet:
    if seed in LOCKED_SEEDS or seed not in SEEDS:
        raise ValueError(f"Not one of the ten known development sets: {seed}")
    purchases = build_purchases(seed, SEEDS[seed])
    if world == ASSUMED:
        return purchases
    return replace(
        purchases,
        purchases=tuple(
            replace(item, hidden=replace(item.hidden, own_retry_new_order=True))
            for item in purchases.purchases
        ),
    )


async def play(world: str, arm: str, seed: str, server: str) -> dict[str, Any]:
    purchases = purchases_of(world, seed)
    content: dict[str, Any] = {"world": world, "arm": arm, "seed": seed}
    with no_network():
        if arm == NOTHING:
            log, problems, cases = await World(purchases).run(DoNothing()), [], []
        else:
            option = CLASSIFICATION.candidate(CAUTION)
            async with SimulationDatabases(server).ready() as databases, databases.engine() as db:
                product = ReclaimRail(
                    db,
                    seed,
                    hold_hours=option.settings["hold_hours"],
                    settle_minutes=option.settings["settle_minutes"],
                    reminder=bool(option.settings["reminder"]),
                    failure_policy=option.failure_policy,
                )
                studied = Studied(product, grouped=arm == WITH)
                log = await World(purchases).run(studied)
                problems, cases = product.problems, studied.cases
    errors = [entry["error"] for entry in log if entry["what"] == "approach_error"]
    return content | {
        "version": version(),
        "log": log,
        "log_sha256": digest(log),
        "outcome_sha256": order_free(log),
        "problems": [*problems, *errors],
        "cases": cases,
    }


# ---- saved runs --------------------------------------------------------------------------------


def declaration() -> dict[str, Any]:
    content: dict[str, Any] = json.loads(json.dumps(DECLARATION))
    return content | {"declaration_sha256": digest(content)}


def version() -> dict[str, str]:
    saved = json.loads((HERE / "declared.json").read_text())
    if saved != declaration():
        raise SystemExit("This is not what was declared")
    parts = (HiddenNumber, without_number, Studied, purchases_of, play)
    code: dict[str, str] = code_version()
    return code | {
        "declaration_sha256": str(saved["declaration_sha256"]),
        # The code that makes a run. The tables below may improve, the runs may not change.
        "study_sha256": digest([inspect.getsource(part) for part in parts]),
    }


def tasks() -> list[tuple[str, str, str]]:
    return [
        (world, arm, seed)
        for seed in SEEDS
        for world in (ASSUMED, STRESS)
        for arm in (NOTHING, WITH, WITHOUT)
    ]


def file_of(task: tuple[str, str, str]) -> str:
    return f"{task[2]}--{digest(task[:2])[:10]}.json.gz"


def load(folder: Path, task: tuple[str, str, str]) -> dict[str, Any] | None:
    path = folder / file_of(task)
    if not path.exists():
        return None
    saved: dict[str, Any] = unpack(path)
    if (saved["world"], saved["arm"], saved["seed"]) != task or digest(saved["log"]) != saved[
        "log_sha256"
    ]:
        raise SystemExit(f"{path.name} is damaged")
    if saved["version"] != version():
        raise SystemExit(f"{path.name} was made with other code")
    return saved


def play_and_save(task: tuple[str, str, str], folder: Path, server: str) -> None:
    write_whole(folder / file_of(task), pack(asyncio.run(play(*task, server))))


def run(folder: Path, processes: int) -> None:
    server = get_settings().database_url
    if server is None:
        raise SystemExit("Set RECLAIMRAIL_DATABASE_URL")
    checked_lock(to_play=True)  # The studied product is exactly the locked one.
    folder.mkdir(parents=True, exist_ok=True)
    with only_one(folder), ProcessPoolExecutor(processes, max_tasks_per_child=1) as pool:
        todo = [task for task in tasks() if load(folder, task) is None]
        waiting = {
            pool.submit(play_and_save, task, folder, server.get_secret_value()): task
            for task in todo
        }
        for number, done in enumerate(as_completed(waiting), 1):
            error = done.exception()
            print(number, "of", len(todo), *waiting[done], error or "ok", flush=True)


# ---- results -----------------------------------------------------------------------------------


def same_as_saved_option_b(runs: Sequence[Mapping[str, Any]]) -> int:
    """The arm with grouping must repeat option B of the older experiment, run by run."""
    older = unpack(RESULTS / "classification" / "logs.json.gz")["runs"]
    known = {item["seed"]: item["outcome_sha256"] for item in older if item["candidate"] == CAUTION}
    own = {
        r["seed"]: r["outcome_sha256"] for r in runs if (r["world"], r["arm"]) == (ASSUMED, WITH)
    }
    return sum(own[seed] == known[seed] for seed in SEEDS)


def owner(payment_id: str, purchases: PurchaseSet) -> int:
    return next(
        item.checkout.number
        for item in purchases.purchases
        if payment_id.startswith(item.checkout.payment_id)
    )


def second_orders(purchases: PurchaseSet, log: Any) -> set[int]:
    """Customers whose own retry really happened, on a new order."""
    new = {item.checkout.number for item in purchases.purchases if item.hidden.own_retry_new_order}
    return {entry["purchase"] for entry in log if entry.get("via") == "own_retry"} & new


def numbers(run_: Mapping[str, Any]) -> dict[str, Any]:
    purchases = purchases_of(run_["world"], run_["seed"])
    cases, log = score_cases(purchases, run_["log"]), run_["log"]
    late = messages_after_payment(purchases, log)
    opened = Counter(owner(payment, purchases) for payment in run_["cases"])

    def add(name: str) -> int:
        return sum(getattr(case, name) for case in cases)

    return {
        "net_minor": add("net_minor"),
        "paid": add("paid"),
        "double_payments": add("double_payments"),
        "double_payments_from_recovery": add("double_payments_from_recovery"),
        "messages": add("messages"),
        "messages_after_payment": add("messages_after_payment"),
        **{
            f"after payment, {group.value}": sum(i.group is group for i in late)
            for group in AfterPayment
        },
        "messages_without_permission": add("messages_without_permission"),
        "customers_with_more_than_two_messages": sum(case.messages > 2 for case in cases),
        "customers_with_two_links": sum(case.links > 1 for case in cases),
        "recovery_cases": len(run_["cases"]),
        "customers_with_two_cases": sum(count > 1 for count in opened.values()),
        "links": add("links"),
        "person_tasks": add("person_tasks"),
        "person_minutes": round(add("person_cost_minor") / 500),
        "complaints": sum(entry["what"] == "customer_complained" for entry in log),
        "problems": len(run_["problems"]),
        "second_orders": len(second_orders(purchases, log)),
    }


def paired(values: Sequence[float]) -> dict[str, Any]:
    middle, half = mean(values), T_10_SETS * stdev(values) / len(values) ** 0.5
    return {
        "by_set": list(values),
        "average": round(middle, 2),
        "t_95": [round(middle - half, 2), round(middle + half, 2)],
        # The shared function rounds to whole numbers, too coarse for small counts.
        "bootstrap_95": [
            edge / 100 for edge in bootstrap([value * 100 for value in values], draws=100_000)
        ],
        "sets_higher_without": sum(value > 0 for value in values),
        "sets_lower_without": sum(value < 0 for value in values),
    }


def differences(world: str, runs: Mapping[tuple[str, str, str], Any]) -> list[dict[str, Any]]:
    """Every purchase that ended differently, so that a person can follow each one."""
    found = []
    for seed in SEEDS:
        purchases, logs = purchases_of(world, seed), {}
        scores: dict[str, tuple[CaseScore, ...]] = {}
        for arm in (WITH, WITHOUT):
            log = runs[world, arm, seed]["log"]
            scores[arm], logs[arm] = score_cases(purchases, log), by_purchase(log)
        moved = second_orders(purchases, runs[world, WITHOUT, seed]["log"]) | second_orders(
            purchases, runs[world, WITH, seed]["log"]
        )
        for a, b in zip(scores[WITH], scores[WITHOUT], strict=True):
            if a != b:
                found.append(
                    {
                        "seed": seed,
                        "purchase": a.purchase,
                        "second_order": a.purchase in moved,
                        "net_minor": b.net_minor - a.net_minor,
                        "paid": [a.paid, b.paid],
                        "messages": [a.messages, b.messages],
                        "after_payment": [a.messages_after_payment, b.messages_after_payment],
                        "doubles_by_link": [
                            a.double_payments_from_recovery,
                            b.double_payments_from_recovery,
                        ],
                        "person_tasks": [a.person_tasks, b.person_tasks],
                    }
                )
    return found


def results(saved: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    runs = {(item["world"], item["arm"], item["seed"]): item for item in saved}
    table = {key: numbers(item) for key, item in runs.items()}
    result: dict[str, Any] = {
        "label": DECLARATION["label"],
        "declaration_sha256": declaration()["declaration_sha256"],
        "same_as_saved_option_b": f"{same_as_saved_option_b(saved)} of {len(SEEDS)}",
        "worlds": {},
    }
    for world in (ASSUMED, STRESS):
        per_arm = {
            arm: {
                name: sum(table[world, arm, s][name] for s in SEEDS)
                for name in numbers_names(table)
            }
            for arm in (NOTHING, WITH, WITHOUT)
        }
        for arm in (WITH, WITHOUT):
            gained = lost = 0
            for seed in SEEDS:
                sets = purchases_of(world, seed)
                mine = score_cases(sets, runs[world, arm, seed]["log"])
                base = score_cases(sets, runs[world, NOTHING, seed]["log"])
                gained += sum(m.paid and not b.paid for m, b in zip(mine, base, strict=True))
                lost += sum(b.paid and not m.paid for m, b in zip(mine, base, strict=True))
            per_arm[arm] |= {"recovered": gained, "sales_lost_by_acting": lost}
        result["worlds"][world] = {
            "totals": per_arm,
            "without_minus_with": {
                name: paired(
                    [table[world, WITHOUT, s][name] - table[world, WITH, s][name] for s in SEEDS]
                )
                for name in (
                    "net_minor",
                    "paid",
                    "messages",
                    "messages_after_payment",
                    "double_payments_from_recovery",
                    "double_payments",
                    "person_tasks",
                )
            },
            "purchases_that_differ": differences(world, runs),
            "problems": {
                arm: Counter(
                    p.split(": ", 1)[-1] for s in SEEDS for p in runs[world, arm, s]["problems"]
                )
                for arm in (WITH, WITHOUT)
            },
        }
    return result


def numbers_names(table: Mapping[Any, Mapping[str, Any]]) -> list[str]:
    return list(next(iter(table.values())))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("declare", "run", "collect", "check"))
    parser.add_argument("--folder", type=Path)
    parser.add_argument("--processes", type=int, default=4)
    arguments = parser.parse_args()
    if arguments.command == "declare":
        with (HERE / "declared.json").open("x") as file:
            file.write(json.dumps(declaration(), indent=1) + "\n")
        print(declaration()["declaration_sha256"])
    elif arguments.command == "check":
        saved = json.loads((HERE / "results.json").read_text())
        again = json.loads(json.dumps(results(unpack(HERE / "logs.json.gz")["runs"])))
        if saved != again:
            sys.exit("The saved results do not follow from the logs")
        print(f"OK: {len(tasks())} runs rebuilt, declaration {saved['declaration_sha256'][:12]}")
    elif arguments.command == "run":
        run(arguments.folder, arguments.processes)
    else:
        runs = [load(arguments.folder, task) for task in tasks()]
        if None in runs:
            sys.exit("Runs are missing")
        if (HERE / "results.json").exists():
            sys.exit("Results exist. They are never overwritten.")
        write_whole(HERE / "logs.json.gz", pack({"version": version(), "runs": runs}))
        text = json.dumps(results([r for r in runs if r]), indent=1, sort_keys=True)
        (HERE / "results.json").write_text(text + os.linesep)
        print("saved")


if __name__ == "__main__":
    main()
