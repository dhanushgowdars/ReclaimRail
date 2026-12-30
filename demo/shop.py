"""Starts the sample shop with the simulated Razorpay. The shop itself has no setting for that.

One address more than the real shop: `/demo/orders/<key of the page>` shows what the shop keeps
about this order, each message of ReclaimRail exactly as it came, with its signature, and every
letter about it in the test inbox. So whoever prints the demo can check the signature again, and
counts letters where they lie.

Usage: python -m demo.shop
"""

import email
import json
import os
import re
import sqlite3
import sys
from collections.abc import Mapping
from contextlib import closing
from email import policy
from pathlib import Path
from typing import Any

SHOP_FOLDER = os.environ.get("DEMO_SHOP_FOLDER") or str(
    Path(__file__).resolve().parents[1] / "apps/sample-shop"
)
sys.path.insert(0, SHOP_FOLDER)

import shop  # noqa: E402

SIGNED = ("Account", "Event", "Timestamp", "Signature")


def text_of(letter: Path) -> str:
    """What the customer would read, taken out of the file itself."""
    read = email.message_from_bytes(letter.read_bytes(), policy=policy.default)
    body = read.get_body(("plain",))
    return "" if body is None else str(body.get_content())


class DemoShop(shop.Shop):
    """Keeps the headers of each message that the shop itself found genuine."""

    def __init__(self, config: Any) -> None:
        super().__init__(config)
        with closing(self._connect()) as db:
            db.execute("CREATE TABLE IF NOT EXISTS demo_messages (event_id, headers, body)")

    def receive(self, headers: Mapping[str, str], body: bytes, now: float) -> dict[str, str]:
        answer: dict[str, str] = super().receive(headers, body, now)
        names = [f"X-ReclaimRail-{name}" for name in SIGNED]
        with self._write() as db:
            db.execute(
                "INSERT INTO demo_messages VALUES (?, ?, ?)",
                (
                    answer["event_id"],
                    json.dumps({name: headers.get(name) for name in names}),
                    body.decode(),
                ),
            )
        return answer

    def shown(self, page_key: str) -> dict[str, Any] | None:
        order = self.order(page_key)
        if order is None:
            return None

        def rows(table: str, where: str) -> list[sqlite3.Row]:
            with closing(self._connect()) as db:
                found: list[sqlite3.Row] = db.execute(
                    f"SELECT * FROM {table} WHERE {where} ORDER BY rowid",  # noqa: S608
                    (order["id"],),
                ).fetchall()
            return found

        inbox = self.config.test_inbox
        letters = sorted(inbox.glob(f"{shop.number_of(order)}-*")) if inbox is not None else []
        told = "event_id IN (SELECT event_id FROM messages WHERE order_id = ?)"
        return {
            "number": shop.number_of(order),
            "order": dict(order),
            "deliveries": [dict(row) for row in rows("fulfilments", "order_id = ?")],
            "messages": [
                {"headers": json.loads(row["headers"]), "body": row["body"]}
                for row in rows("demo_messages", told)
            ],
            "letters": [dict(row) for row in rows("letters", "order_id = ?")],
            "inbox": [text_of(letter) for letter in letters],
            "reports": [dict(row) for row in rows("reports", "order_id = ?")],
        }


class DemoHandler(shop.Handler):
    def do_GET(self) -> None:
        match = re.fullmatch(r"/demo/orders/([A-Za-z0-9_-]{32})", self.path)
        if match is None:
            return super().do_GET()
        found = self.shop.shown(match[1])
        self._answer(404 if found is None else 200, json.dumps(found).encode(), "application/json")


if __name__ == "__main__":
    shop.RAZORPAY = os.environ["DEMO_RAZORPAY_URL"]
    shop.SHOP_NAME = "Sample Shop (SIMULATED)"
    # Only faster looks, as in api.env. No limit and no lifetime is changed.
    shop.REPORT_PAUSE_SECONDS = 3
    shop.Shop, shop.Handler = DemoShop, DemoHandler
    shop.serve(shop.Config.from_environment(os.environ))
