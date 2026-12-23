"""Replay one simulated purchase and print everything that happened to it, in order.

Four sources in one timeline: the simulated world, every webhook, every request to the
simulated Razorpay with its answer, and the product's own audit trail.

    PYTHONPATH=. python scripts/explain_simulated_purchase.py development-2026-12-1 55 \
        --size 120 --settings '{"hold_hours": 24, "settle_minutes": 1, "reminder": 1}'

Chance is named by seed and purchase, so a purchase meets the same luck alone as among the
others. The script compares the result with the saved run when one is given. Final and
after-AI purchases are refused. It needs RECLAIMRAIL_DATABASE_URL.
"""

import argparse
import asyncio
import gzip
import json
from collections.abc import Mapping
from dataclasses import asdict, is_dataclass, replace
from pathlib import Path
from typing import Any

from sqlalchemy import text

from app.core.config import get_settings
from app.simulation.database import SimulationDatabases
from app.simulation.purchases import SPLIT_SEEDS, Split, build_purchases
from app.simulation.reclaimrail import ReclaimRail
from app.simulation.runner import no_network
from app.simulation.tools import Webhook
from app.simulation.world import SIMULATION_START, World

LOCKED = {seed for split, seeds in SPLIT_SEEDS.items() if split != Split.BUILD for seed in seeds}
REQUESTS = ("create_link", "find_link", "cancel_link", "send_message", "order_payments")
Event = tuple[float, str, str, dict[str, Any]]


class TracedWorld(World):
    """Notes webhooks and requests. It changes nothing."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.trace: list[Event] = []
        self._last_read: Any = None

    def _deliver(self, webhook: Webhook) -> None:
        payment = webhook.payment
        self.trace.append(
            (
                self.now,
                "webhook",
                str(webhook.payload["event"]),
                {
                    "event_id": webhook.event_id,
                    "payment": payment["id"],
                    "order": payment["order_id"],
                    "error": [payment["error_code"], payment["error_reason"]],
                },
            )
        )
        super()._deliver(webhook)

    def note(self, name: str, answer: Any, details: dict[str, Any]) -> None:
        shown = asdict(answer) if is_dataclass(answer) and not isinstance(answer, type) else answer
        if name == "order_payments":
            shown = [f"{payment.payment_id}: {payment.status}" for payment in answer]
            if shown == self._last_read:
                return  # The same answer as last time adds nothing.
            self._last_read = shown
        self.trace.append((self.now, "razorpay", name, details | {"answer": shown}))


def _traced(name: str) -> Any:
    original = getattr(World, name)

    def call(self: TracedWorld, *args: Any, **kwargs: Any) -> Any:
        details = {
            key: value for key, value in kwargs.items() if key in {"reference", "payment_id"}
        }
        details |= {"of": args[0]} if args else {}
        try:
            answer = original(self, *args, **kwargs)
        except BaseException as error:
            self.note(name, f"{type(error).__name__}: {error}", details)
            raise
        self.note(name, answer, details)
        return answer

    return call


for request in REQUESTS:
    setattr(TracedWorld, request, _traced(request))


async def explain(
    seed: str, number: int, size: int, settings: Mapping[str, float], database_url: str
) -> tuple[list[Event], list[dict[str, Any]], dict[str, Any]]:
    everyone = build_purchases(seed, size)
    (purchase,) = [item for item in everyone.purchases if item.checkout.number == number]
    alone = replace(everyone, purchases=(purchase,))
    world = TracedWorld(alone)
    async with SimulationDatabases(database_url).ready() as databases, databases.engine() as engine:
        with no_network():
            product = ReclaimRail(
                engine,
                seed,
                hold_hours=settings["hold_hours"],
                settle_minutes=settings["settle_minutes"],
                reminder=bool(settings.get("reminder", 0)),
            )
            await world.run(product)
        async with engine.connect() as connection:
            audit = (
                await connection.execute(
                    text(
                        "SELECT occurred_at, event_type, actor_type, event_data "
                        "FROM recovery_audit_events ORDER BY occurred_at, sequence_number"
                    )
                )
            ).all()
            state = {
                name: [dict(row) for row in (await connection.execute(text(query))).mappings()]
                for name, query in {
                    "case": "SELECT status, close_reason, link_withdrawal_reason, "
                    "recovered_at FROM recovery_cases",
                    "purchase": "SELECT status, paid_source, possible_double_payment_at "
                    "FROM purchases",
                    "ledger": "SELECT * FROM recovery_outcomes",
                }.items()
            }
    timeline: list[Event] = [
        *(
            (entry["at"], "world", entry["what"], {k: v for k, v in entry.items() if k != "at"})
            for entry in world.log
        ),
        *world.trace,
        *(
            ((at - SIMULATION_START).total_seconds() / 60, f"product/{actor}", kind, data)
            for at, kind, actor, data in audit
        ),
    ]
    timeline.sort(key=lambda item: round(item[0], 2))
    facts = {"checkout": asdict(purchase.checkout), "hidden": asdict(purchase.hidden)} | state
    return timeline, world.log, facts


def same_story(log: list[dict[str, Any]], saved: list[dict[str, Any]], number: int) -> bool:
    """Whether the purchase did the same alone as in the saved run. Times may differ by a tick."""

    def story(entries: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
        return [
            (entry["what"], entry.get("payment"), entry.get("link"))
            for entry in entries
            if entry["purchase"] == number
        ]

    return story(log) == story(saved)


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("seed")
    parser.add_argument("number", type=int)
    parser.add_argument("--size", type=int, default=120)
    parser.add_argument("--settings", type=json.loads, required=True)
    parser.add_argument("--saved", type=Path, help="log file with a saved run to compare with")
    arguments = parser.parse_args()
    if arguments.seed in LOCKED:
        raise SystemExit(f"These purchases stay closed: {arguments.seed}")
    database_url = get_settings().database_url
    if database_url is None:
        raise SystemExit("Set RECLAIMRAIL_DATABASE_URL")
    timeline, log, facts = await explain(
        arguments.seed,
        arguments.number,
        arguments.size,
        arguments.settings,
        database_url.get_secret_value(),
    )
    for name, value in facts.items():
        print(f"{name}: {json.dumps(value, default=str)}")
    for at, source, what, details in timeline:
        print(f"{at:9.2f}  {source:<18} {what:<34} {json.dumps(details, default=str)[:420]}")
    if arguments.saved is not None:
        saved = json.loads(gzip.decompress(arguments.saved.read_bytes()))
        runs = [
            run
            for run in saved["new"]["runs"]
            if run["seed"] == arguments.seed and run["settings"] == arguments.settings
        ]
        print(f"same as the saved run: {same_story(log, runs[0]['log'], arguments.number)}")


if __name__ == "__main__":
    asyncio.run(main())
