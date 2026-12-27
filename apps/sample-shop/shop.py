"""A small shop that uses ReclaimRail as any other shop would. An example, not a product.

It knows only what `docs/contracts.md` tells every shop (sections 26, 27 and 36). It shares no code,
no database and no table with ReclaimRail, and needs nothing beside Python itself.

It works only with Razorpay Test Mode keys. No real money moves and nothing is really delivered.
"""

import base64
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
from collections.abc import Iterator, Mapping
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import uuid4

RAZORPAY = "https://api.razorpay.com"
CHECKOUT_SCRIPT = "https://checkout.razorpay.com/v1/checkout.js"
SHOP_NAME = "Sample Shop"
CURRENCY = "INR"
# The second one is dear enough that ReclaimRail asks a person before it asks for the money.
PRODUCTS = {"shirt": ("Cotton shirt", 49_900), "saree": ("Silk saree", 1_250_000)}
GIFT_WRAP_MINOR = 5_000
MAXIMUM_BODY = 64 * 1024
NO_ANSWER = "The payment provider cannot be reached. Please try again."
SIGNATURE_LIFETIME_SECONDS = 300
REPORT_PAUSE_SECONDS = 15
# A report that nobody confirmed is repeated later and later, but never given up.
LONGEST_REPORT_PAUSE_SECONDS = 3_600
MAXIMUM_MESSAGE = 1_000
NO_CONNECTION = (OSError, HTTPException)
# ReclaimRail saw a payment that did not come through its own address.
PAID_ELSEWHERE = "paid_without_us"
CANCELLED, EXPIRED = "cancelled", "expired"
# What this shop found out itself at Razorpay.
OWN_FINDINGS = {
    "paid_and_cancelled",
    "paid_and_expired",
    "paid_another_amount",
    "paid_twice",
    "payment_returned",
}

# What Razorpay knows about the payments of one purchase.
PAID, UNCLEAR, ON_ITS_WAY, NOTHING_PAID = "paid", "unclear", "on_its_way", "nothing_paid"

# Columns that a shop from before 28 December 2026 does not have yet.
NEW_COLUMNS = {
    "must_ask": "INTEGER NOT NULL DEFAULT 0",
    # 0: from before, so nobody knows. Such an order never expires.
    "created_at": "INTEGER NOT NULL DEFAULT 0",
    "product": "TEXT NOT NULL DEFAULT 'shirt'",
    # "cancelled" or "expired". Over for good.
    "ended": "TEXT",
    # Counts what we told ReclaimRail about the purchase itself.
    "status_reports": "INTEGER NOT NULL DEFAULT 0",
}
TABLES = """
CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    page_key TEXT NOT NULL UNIQUE,
    amount_minor INTEGER NOT NULL CHECK (amount_minor > 0),
    currency TEXT NOT NULL,
    may_be_contacted INTEGER NOT NULL,
    razorpay_order_id TEXT UNIQUE,
    reported INTEGER NOT NULL DEFAULT 0,
    report_tries INTEGER NOT NULL DEFAULT 0,
    last_sequence INTEGER NOT NULL DEFAULT 0,
    pay_url TEXT,
    pay_until TEXT,
    needs_person TEXT,
    -- A payment the browser reported with a true signature. Razorpay has not confirmed it yet.
    confirming TEXT
);
-- Orders at Razorpay that a newer one replaced. A customer can still pay them in an old window.
CREATE TABLE IF NOT EXISTS replaced_orders (
    razorpay_order_id TEXT PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES orders (id),
    amount_minor INTEGER NOT NULL,
    reported INTEGER NOT NULL
);
-- What ReclaimRail must hear. The same bytes are sent until it confirms them.
CREATE TABLE IF NOT EXISTS reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL REFERENCES orders (id),
    path TEXT NOT NULL,
    body TEXT NOT NULL,
    tries INTEGER NOT NULL DEFAULT 0,
    next_try_at INTEGER NOT NULL DEFAULT 0,
    confirmed_with INTEGER
);
CREATE TABLE IF NOT EXISTS messages (
    event_id TEXT PRIMARY KEY,
    order_id INTEGER REFERENCES orders (id),
    body TEXT NOT NULL,
    body_sha256 TEXT NOT NULL,
    times_received INTEGER NOT NULL DEFAULT 1,
    used INTEGER NOT NULL,
    receipt_sha256 TEXT,
    received_at INTEGER NOT NULL
);
-- One row for each order at most: this is what makes "fulfil once" true, also after a crash.
CREATE TABLE IF NOT EXISTS fulfilments (
    order_id INTEGER PRIMARY KEY REFERENCES orders (id),
    because TEXT NOT NULL,
    payment_id TEXT NOT NULL,
    fulfilled_at INTEGER NOT NULL
);
"""


class NotGenuine(Exception):
    """The message is not signed as agreed, or it is old. Nothing is done with it."""


class NotPossible(Exception):
    """Another system could not be asked or said no. The text is for the customer."""


class NoRedirect(HTTPRedirectHandler):
    """A redirect could carry our key to somebody else."""

    def redirect_request(self, *_: Any, **__: Any) -> None:
        return None


_opener = build_opener(NoRedirect())


@dataclass(frozen=True)
class Config:
    database: Path
    account_id: str
    shared_secret: str = field(repr=False)
    key_id: str
    key_secret: str = field(repr=False)
    reclaimrail_url: str
    # The secret of this shop's own webhook at Razorpay. Empty: its events are not taken.
    webhook_secret: str = field(default="", repr=False)
    host: str = "127.0.0.1"
    port: int = 8100
    # An order that nobody paid ends after this time. 0: never.
    order_lifetime_minutes: int = 0

    def __post_init__(self) -> None:
        if not self.key_id.startswith("rzp_test_"):
            raise ValueError("The sample shop starts only with a Razorpay Test Mode key")
        if len(self.shared_secret) < 32:
            raise ValueError("The secret shared with ReclaimRail needs at least 32 characters")
        if not self.account_id.startswith("acc_") or not self.key_secret:
            raise ValueError("The Razorpay account or its key secret is missing")
        if self.webhook_secret and len(self.webhook_secret) < 16:
            raise ValueError("The secret of the Razorpay webhook needs at least 16 characters")
        if self.order_lifetime_minutes < 0:
            raise ValueError("The lifetime of an order cannot be negative")

    @classmethod
    def from_environment(cls, names: Mapping[str, str]) -> "Config":
        def need(name: str) -> str:
            value = names.get(f"SAMPLE_SHOP_{name}", "").strip()
            if not value:
                raise ValueError(f"SAMPLE_SHOP_{name} is missing")
            return value

        return cls(
            database=Path(names.get("SAMPLE_SHOP_DATABASE") or "sample-shop.sqlite3"),
            account_id=need("RAZORPAY_ACCOUNT_ID"),
            shared_secret=need("SHARED_SECRET"),
            key_id=need("RAZORPAY_KEY_ID"),
            key_secret=need("RAZORPAY_KEY_SECRET"),
            reclaimrail_url=(
                names.get("SAMPLE_SHOP_RECLAIMRAIL_URL") or "http://127.0.0.1:8001"
            ).rstrip("/"),
            webhook_secret=names.get("SAMPLE_SHOP_RAZORPAY_WEBHOOK_SECRET", "").strip(),
            host=names.get("SAMPLE_SHOP_HOST") or "127.0.0.1",
            port=int(names.get("SAMPLE_SHOP_PORT") or 8100),
            order_lifetime_minutes=int(names.get("SAMPLE_SHOP_ORDER_LIFETIME_MINUTES") or 0),
        )


def number_of(order: sqlite3.Row | int) -> str:
    """The shop's own number of a purchase, as its customer knows it."""
    return f"A-{1000 + (order if isinstance(order, int) else order['id'])}"


class Shop:
    def __init__(self, config: Config) -> None:
        self.config = config
        with closing(self._connect()) as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.executescript(TABLES)
            known = {column["name"] for column in db.execute("PRAGMA table_info(orders)")}
            for name, kind in NEW_COLUMNS.items():
                if name not in known:
                    db.execute(f"ALTER TABLE orders ADD COLUMN {name} {kind}")

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.config.database, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        return db

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        """One writer at a time, and everything or nothing."""
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
            except BaseException:
                db.execute("ROLLBACK")
                raise
            db.execute("COMMIT")

    # --- Asking others. ---

    def _razorpay(self, method: str, path: str, body: object = None) -> dict[str, Any]:
        login = base64.b64encode(f"{self.config.key_id}:{self.config.key_secret}".encode())
        request = Request(
            RAZORPAY + path,
            method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={
                "Authorization": f"Basic {login.decode()}",
                "Content-Type": "application/json",
            },
        )
        try:
            with _opener.open(request, timeout=10) as response:
                found = json.loads(response.read(MAXIMUM_BODY * 4))
        except (*NO_CONNECTION, ValueError) as error:
            raise NotPossible(
                "The payment provider cannot be reached. Please try again."
            ) from error
        if not isinstance(found, dict):
            raise NotPossible(NO_ANSWER)
        return found

    def signed(self, body: bytes, now: float) -> dict[str, str]:
        """Contracts, section 28: how a shop signs."""
        stamp = str(int(now))
        text = f"{self.config.account_id}.{stamp}.".encode() + body
        return {
            "Content-Type": "application/json",
            "X-ReclaimRail-Account": self.config.account_id,
            "X-ReclaimRail-Timestamp": stamp,
            "X-ReclaimRail-Signature": hmac.new(
                self.config.shared_secret.encode(), text, hashlib.sha256
            ).hexdigest(),
        }

    def report_order(self, order: sqlite3.Row) -> bool:
        """Tell ReclaimRail about the order (section 27). The same report twice is harmless."""
        body = json.dumps(
            {
                "order_id": order["razorpay_order_id"],
                "purchase_number": number_of(order),
                "amount_minor": order["amount_minor"],
                "currency": order["currency"],
            }
        ).encode()
        # 409: it was reported with other content. A person looks at it there.
        done = self._tell("/merchant/orders", body) in (200, 202, 409)
        with self._write() as db:
            # The order may have been replaced while we were waiting for the answer.
            db.execute(
                "UPDATE orders SET reported = ?, report_tries = report_tries + 1"
                " WHERE id = ? AND razorpay_order_id = ?",
                (done, order["id"], order["razorpay_order_id"]),
            )
            db.execute(
                "UPDATE replaced_orders SET reported = MAX(reported, ?)"
                " WHERE razorpay_order_id = ?",
                (done, order["razorpay_order_id"]),
            )
        return done

    def _tell(self, path: str, body: bytes) -> int | None:
        """One signed request. The status of the answer, or None without one."""
        request = Request(
            self.config.reclaimrail_url + path, data=body, headers=self.signed(body, time.time())
        )
        try:
            with _opener.open(request, timeout=5) as response:
                return int(response.status)
        except HTTPError as error:
            return error.code
        except NO_CONNECTION:
            return None

    def report_waiting_orders(self) -> None:
        with closing(self._connect()) as db:
            waiting = db.execute(
                "SELECT * FROM orders WHERE reported = 0 AND razorpay_order_id IS NOT NULL"
                # An order that is refused each time goes to the end and holds back no other.
                " ORDER BY report_tries, id LIMIT 20"
            ).fetchall()
            replaced = db.execute(
                "SELECT orders.id, orders.currency, replaced_orders.razorpay_order_id,"
                " replaced_orders.amount_minor FROM replaced_orders"
                " JOIN orders ON orders.id = replaced_orders.order_id"
                " WHERE replaced_orders.reported = 0 LIMIT 20"
            ).fetchall()
        for order in [*waiting, *replaced]:
            if not self.report_order(order):
                return

    def _write_status(self, db: sqlite3.Connection, order_id: int, status: str) -> None:
        """Keep "this purchase is over" or "it costs something else" together with the change."""
        order = db.execute(
            "UPDATE orders SET status_reports = status_reports + 1 WHERE id = ? RETURNING *",
            (order_id,),
        ).fetchone()
        report = {
            "version": 1,
            "event_id": str(uuid4()),
            "purchase_number": number_of(order),
            "sequence": order["status_reports"],
            "status": status,
            "occurred_at": datetime.now(UTC).isoformat(),
        }
        if status == "amount_changed":
            report |= {"amount_minor": order["amount_minor"], "currency": order["currency"]}
        db.execute(
            "INSERT INTO reports (order_id, path, body) VALUES (?, '/merchant/purchase-status', ?)",
            (order_id, json.dumps(report)),
        )

    def send_reports(self, now: float | None = None) -> None:
        """Send what waits, oldest first. Each one waits longer after each try without success."""
        moment = int(time.time() if now is None else now)
        with closing(self._connect()) as db:
            waiting = db.execute(
                "SELECT * FROM reports WHERE confirmed_with IS NULL AND next_try_at <= ?"
                " ORDER BY tries, id LIMIT 20",
                (moment,),
            ).fetchall()
        for report in waiting:
            answer = self._tell(report["path"], report["body"].encode())
            confirmed = answer if answer in (200, 202, 409) else None
            pause = min(
                REPORT_PAUSE_SECONDS << min(report["tries"], 10), LONGEST_REPORT_PAUSE_SECONDS
            )
            with self._write() as db:
                db.execute(
                    "UPDATE reports SET tries = tries + 1, next_try_at = ?,"
                    " confirmed_with = COALESCE(confirmed_with, ?) WHERE id = ?",
                    (moment + pause, confirmed, report["id"]),
                )
            if answer is None:
                return  # Nobody answers. The others wait for the next round.

    # --- Selling. ---

    def order(self, page_key: str) -> sqlite3.Row | None:
        with closing(self._connect()) as db:
            found: sqlite3.Row | None = db.execute(
                "SELECT orders.*, fulfilments.because, fulfilments.payment_id AS paid_with"
                " FROM orders LEFT JOIN fulfilments ON fulfilments.order_id = orders.id"
                " WHERE page_key = ?",
                (page_key,),
            ).fetchone()
        return found

    def buy(self, *, may_be_contacted: bool, product: str = "shirt") -> sqlite3.Row:
        page_key = secrets.token_urlsafe(24)
        price = PRODUCTS[product][1]
        with self._write() as db:
            number = number_of(
                db.execute(
                    "INSERT INTO orders"
                    " (page_key, amount_minor, currency, may_be_contacted, created_at, product)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (page_key, price, CURRENCY, may_be_contacted, int(time.time()), product),
                ).lastrowid
                or 0
            )
        created = self._create_order(number, number, price, may_be_contacted)
        with self._write() as db:
            db.execute(
                "UPDATE orders SET razorpay_order_id = ? WHERE page_key = ?", (created, page_key)
            )
        order = self.order(page_key)
        assert order is not None
        # Selling never waits for ReclaimRail. A report that failed is repeated in the background.
        self.report_order(order)
        return order

    def _create_order(self, number: str, receipt: str, amount: int, may_be_contacted: bool) -> str:
        notes = {"purchase_id": number}
        if may_be_contacted:
            # Section 26: this customer agreed to be contacted about this purchase.
            notes["recovery_contact"] = "sms"
        created = self._razorpay(
            "POST",
            "/v1/orders",
            {"amount": amount, "currency": CURRENCY, "receipt": receipt, "notes": notes},
        )
        if created.get("amount") != amount or not isinstance(created.get("id"), str):
            raise NotPossible("The payment provider gave an unusable answer. Please try again.")
        return str(created["id"])

    @staticmethod
    def _can_change(order: sqlite3.Row | None) -> bool:
        """Nobody paid as far as we know, no payment is on its way, and it is not over."""
        return (
            order is not None
            and order["razorpay_order_id"] is not None
            and order["because"] is None
            and order["ended"] is None
            and order["needs_person"] is None
            and order["confirming"] is None
        )

    def order_again(self, page_key: str, *, gift_wrap: bool = False) -> sqlite3.Row | None:
        """A new order at Razorpay for the same purchase, with a gift wrap also for a new amount.

        The old order cannot be closed at Razorpay. So it is kept, and a payment on it is noticed.
        """
        order = self.order(page_key)
        if order is None or not self._can_change(order):
            return order
        # A second order takes away Razorpay's own protection against paying twice. So it is asked
        # whether the first one is paid. Without an answer there is no new order.
        if self._ask_razorpay(order) != NOTHING_PAID:
            return self.order(page_key)
        amount = order["amount_minor"] + (GIFT_WRAP_MINOR if gift_wrap else 0)
        receipt = f"{number_of(order)}-{secrets.token_hex(4)}"
        created = self._create_order(
            number_of(order), receipt, amount, bool(order["may_be_contacted"])
        )
        with self._write() as db:
            old = order["razorpay_order_id"]
            changed = db.execute(
                "UPDATE orders SET razorpay_order_id = ?, amount_minor = ?, reported = 0,"
                " report_tries = 0, pay_url = NULL, pay_until = NULL, created_at = ?"
                " WHERE id = ? AND razorpay_order_id = ? AND ended IS NULL"
                " AND needs_person IS NULL AND confirming IS NULL"
                " AND NOT EXISTS (SELECT 1 FROM fulfilments WHERE order_id = orders.id)",
                (created, amount, int(time.time()), order["id"], old),
            ).rowcount
            # Not changed: something happened meanwhile. Nobody ever sees the new order then.
            if changed:
                db.execute(
                    "INSERT INTO replaced_orders VALUES (?, ?, ?, ?)",
                    (old, order["id"], order["amount_minor"], order["reported"]),
                )
                if amount != order["amount_minor"]:
                    self._write_status(db, order["id"], "amount_changed")
        # The new amount is told before the new order, so nobody asks for the old one meanwhile.
        self.send_reports()
        current = self.order(page_key)
        if changed and current is not None:
            self.report_order(current)
        return current

    def end(self, page_key: str, because: str = CANCELLED) -> bool:
        """Cancel an order, or let it expire. False: it is paid, unclear or over already.

        Razorpay is asked first. If it cannot be asked, the customer can still cancel, and it is
        asked afterwards until it answers. An order never expires without an answer.
        """
        order = self.order(page_key)
        if order is None or not self._can_change(order):
            return False
        try:
            if self._ask_razorpay(order) != NOTHING_PAID:
                return False
            must_ask = 0
        except NotPossible:
            if because == EXPIRED:
                return False
            must_ask = 1
        with self._write() as db:
            ended = db.execute(
                "UPDATE orders SET ended = ?, must_ask = ?, pay_url = NULL, pay_until = NULL"
                " WHERE id = ? AND ended IS NULL AND confirming IS NULL AND needs_person IS NULL"
                " AND NOT EXISTS (SELECT 1 FROM fulfilments WHERE order_id = orders.id)",
                (because, must_ask, order["id"]),
            ).rowcount
            if ended:
                self._write_status(db, order["id"], because)
        self.send_reports()
        return bool(ended)

    def expire_old_orders(self, now: float | None = None) -> int:
        lifetime = self.config.order_lifetime_minutes * 60
        if not lifetime:
            return 0
        with closing(self._connect()) as db:
            old = db.execute(
                "SELECT page_key FROM orders WHERE created_at > 0 AND created_at <= ?"
                " AND ended IS NULL AND needs_person IS NULL AND confirming IS NULL"
                " AND razorpay_order_id IS NOT NULL"
                " AND NOT EXISTS (SELECT 1 FROM fulfilments WHERE order_id = orders.id)"
                " ORDER BY id LIMIT 20",
                (int(time.time() if now is None else now) - lifetime,),
            ).fetchall()
        return sum(self.end(order["page_key"], EXPIRED) for order in old)

    def ask_about_ended_orders(self) -> None:
        """These were cancelled while Razorpay was silent. Were they paid before?"""
        with closing(self._connect()) as db:
            open_questions = db.execute(
                "SELECT page_key FROM orders WHERE must_ask = 1 ORDER BY id LIMIT 20"
            ).fetchall()
        for each in open_questions:
            order = self.order(each["page_key"])
            if order is not None and self._ask_razorpay(order) != ON_ITS_WAY:
                with self._write() as db:
                    db.execute("UPDATE orders SET must_ask = 0 WHERE id = ?", (order["id"],))

    def customer_writes(self, page_key: str, text: str) -> bool:
        """Hand over what the customer wrote about this order (section 28). We answer nobody."""
        order, words = self.order(page_key), " ".join(text.split())
        if order is None or order["razorpay_order_id"] is None or not words:
            return False
        message = {
            "message_id": f"shop-{uuid4()}",
            "purchase_number": number_of(order),
            "channel": "chat",
            "text": words[:MAXIMUM_MESSAGE],
            "sent_at": datetime.now(UTC).isoformat(),
        }
        with self._write() as db:
            db.execute(
                "INSERT INTO reports (order_id, path, body)"
                " VALUES (?, '/merchant/customer-messages', ?)",
                (order["id"], json.dumps(message)),
            )
        self.send_reports()
        return True

    def paid_in_checkout(self, page_key: str, payment_id: str, signature: str) -> bool:
        """The browser says "paid". It counts only when signed, and when Razorpay says it too."""
        order = self.order(page_key)
        if order is None or order["razorpay_order_id"] is None:
            return False
        # Also an order that was replaced: its payment window can still be open somewhere.
        genuine = False
        for each in self._orders_of(order):
            expected = hmac.new(
                self.config.key_secret.encode(),
                f"{each['razorpay_order_id']}|{payment_id}".encode(),
                hashlib.sha256,
            ).hexdigest()
            genuine |= hmac.compare_digest(expected.encode(), signature.encode())
        if not genuine:
            raise NotGenuine
        # Kept before Razorpay is asked: from now on nobody is offered to pay again.
        with self._write() as db:
            db.execute("UPDATE orders SET confirming = ? WHERE id = ?", (payment_id, order["id"]))
        return self.look_again(page_key)

    def razorpay_event(self, headers: Mapping[str, str], body: bytes) -> None:
        """Razorpay says that an order was paid. It also comes when the customer closed the page.

        The event only names the payment. What it is worth now, Razorpay is asked: an old event may
        speak of a payment that was given back since. Without an answer Razorpay sends it again.
        """
        expected = hmac.new(self.config.webhook_secret.encode(), body, hashlib.sha256).hexdigest()
        signature = headers.get("X-Razorpay-Signature") or ""
        if not self.config.webhook_secret or not hmac.compare_digest(
            expected.encode(), signature.encode()
        ):
            raise NotGenuine
        event = json.loads(body)
        if (
            event["event"] not in ("payment.captured", "order.paid")
            or event["account_id"] != self.config.account_id
        ):
            return
        payment = event["payload"]["payment"]["entity"]
        with self._write() as db:
            order = db.execute(
                "UPDATE orders SET confirming = ? WHERE razorpay_order_id = ? OR id ="
                " (SELECT order_id FROM replaced_orders WHERE razorpay_order_id = ?)"
                " RETURNING page_key",
                (str(payment["id"]), str(payment["order_id"]), str(payment["order_id"])),
            ).fetchone()
        if order is None or self.look_again(order["page_key"]):
            return
        current = self.order(order["page_key"])
        if current is not None and current["needs_person"] is None:
            # Razorpay's own list does not show the payment yet. It shall send the event again.
            raise NotPossible("Razorpay does not show this payment as paid yet")

    def look_again(self, page_key: str) -> bool:
        """Ask Razorpay about a payment that is said to exist. True: the order is paid."""
        order = self.order(page_key)
        if order is None:
            return False
        if order["because"] is not None:
            self._look_at_a_second_payment(order)
            return True
        if order["needs_person"] != PAID_ELSEWHERE and (
            order["needs_person"] is not None or order["confirming"] is None
        ):
            return False
        return self._ask_razorpay(order) == PAID

    def _look_at_a_second_payment(self, order: sqlite3.Row) -> None:
        """The order is delivered, and another payment for it is said to exist."""
        other = order["confirming"]
        if other in (None, order["paid_with"]) or order["needs_person"] is not None:
            return
        payment = self._razorpay("GET", f"/v1/payments/{other}")
        kept = payment.get("status") == "captured" and not payment.get("amount_refunded")
        with self._write() as db:
            db.execute(
                "UPDATE orders SET needs_person = ?, confirming = NULL WHERE id = ?",
                ("paid_twice" if kept else None, order["id"]),
            )

    def _orders_of(self, order: sqlite3.Row) -> list[sqlite3.Row]:
        """Every order at Razorpay for this purchase, the newest first."""
        with closing(self._connect()) as db:
            older = db.execute(
                "SELECT razorpay_order_id, amount_minor FROM replaced_orders WHERE order_id = ?",
                (order["id"],),
            ).fetchall()
        return [order, *older]

    def _ask_razorpay(self, order: sqlite3.Row) -> str:
        """Read the payments of every order of this purchase. PAID: it is delivered as well."""
        seen = []
        for each in self._orders_of(order):
            found = self._razorpay("GET", f"/v1/orders/{each['razorpay_order_id']}/payments")
            fits = each["amount_minor"] == order["amount_minor"]
            seen += [(item, fits) for item in found.get("items") or []]
        kept = [
            (item, fits)
            for item, fits in seen
            if item.get("status") == "captured" and not item.get("amount_refunded")
        ]
        if len(kept) == 1 and kept[0][1]:
            with self._write() as db:
                now = db.execute(
                    "SELECT amount_minor, needs_person FROM orders WHERE id = ?", (order["id"],)
                ).fetchone()
                if now["needs_person"] in OWN_FINDINGS:
                    return UNCLEAR
                # The amount can have changed while Razorpay was asked.
                if now["amount_minor"] == order["amount_minor"]:
                    done = self._fulfil(
                        db, order["id"], because="paid_in_the_shop", payment_id=kept[0][0]["id"]
                    )
                    return PAID if done else UNCLEAR
            kept = [(kept[0][0], False)]
        problem = None
        if len(kept) > 1:
            problem = "paid_twice"
        elif kept:
            problem = "paid_another_amount"
        elif any(item.get("status") in ("captured", "refunded") for item, _ in seen):
            # Paid, and at least a part was given back. A person looks before anybody pays again.
            problem = "payment_returned"
        if problem is not None:
            with self._write() as db:
                db.execute(
                    "UPDATE orders SET needs_person = ? WHERE id = ? AND needs_person IS NULL",
                    (problem, order["id"]),
                )
            return UNCLEAR
        states = {str(item.get("id")): item.get("status") for item, _ in seen}
        waiting = next((name for name, state in states.items() if state == "authorized"), None)
        if waiting is not None or states.get(order["confirming"]) == "failed":
            # Nobody is offered to pay while a payment waits, and a failed one keeps nobody waiting.
            with self._write() as db:
                db.execute(
                    "UPDATE orders SET confirming = ? WHERE id = ? AND confirming IS ?",
                    (waiting, order["id"], order["confirming"]),
                )
        return ON_ITS_WAY if waiting is not None else NOTHING_PAID

    @staticmethod
    def _fulfil(db: sqlite3.Connection, order_id: int, *, because: str, payment_id: str) -> bool:
        """Deliver once. A purchase that is over is never delivered: a person gives money back."""
        db.execute("UPDATE orders SET pay_url = NULL, pay_until = NULL WHERE id = ?", (order_id,))
        ended = db.execute("SELECT ended FROM orders WHERE id = ?", (order_id,)).fetchone()["ended"]
        if ended is not None:
            db.execute(
                "UPDATE orders SET needs_person = ? WHERE id = ?", (f"paid_and_{ended}", order_id)
            )
            return False
        db.execute(
            "INSERT INTO fulfilments VALUES (?, ?, ?, ?) ON CONFLICT (order_id) DO NOTHING",
            (order_id, because, payment_id, int(time.time())),
        )
        paid_with = db.execute(
            "SELECT payment_id FROM fulfilments WHERE order_id = ?", (order_id,)
        ).fetchone()["payment_id"]
        if paid_with != payment_id:
            # Delivered before for another payment. One of the two has to go back.
            db.execute("UPDATE orders SET needs_person = 'paid_twice' WHERE id = ?", (order_id,))
            return False
        return True

    # --- Messages of ReclaimRail (section 36, "What the shop does"). ---

    def receive(self, headers: Mapping[str, str], body: bytes, now: float) -> dict[str, str]:
        """Do what one message says, once. The answer confirms it."""
        account, event, stamp, signature = (
            headers.get(f"X-ReclaimRail-{name}") or ""
            for name in ("Account", "Event", "Timestamp", "Signature")
        )
        expected = hmac.new(
            self.config.shared_secret.encode(),
            f"reclaimrail-to-shop.v1.{account}.{event}.{stamp}.".encode() + body,
            hashlib.sha256,
        ).hexdigest()
        if (
            not hmac.compare_digest(expected.encode(), signature.encode())
            or account != self.config.account_id
            or not re.fullmatch(r"[0-9]{1,12}", stamp)
            or abs(now - int(stamp)) > SIGNATURE_LIFETIME_SECONDS
        ):
            raise NotGenuine
        message = json.loads(body)
        if message["event_id"] != event or message["version"] != 1 or not message["test_mode"]:
            raise NotGenuine

        body_sha256 = hashlib.sha256(body).hexdigest()
        with self._write() as db:
            before = db.execute(
                "SELECT body_sha256 FROM messages WHERE event_id = ?", (event,)
            ).fetchone()
            if before is not None:
                if before["body_sha256"] != body_sha256:
                    raise NotGenuine
                db.execute(
                    "UPDATE messages SET times_received = times_received + 1 WHERE event_id = ?",
                    (event,),
                )
                return {"event_id": event}
            order = db.execute(
                "SELECT orders.*, COALESCE(old.amount_minor, orders.amount_minor) AS told_amount,"
                " old.order_id IS NOT NULL AS replaced FROM orders"
                " LEFT JOIN replaced_orders AS old"
                " ON old.order_id = orders.id AND old.razorpay_order_id = ?"
                " WHERE orders.razorpay_order_id = ? OR old.order_id IS NOT NULL",
                (message["order_id"], message["order_id"]),
            ).fetchone()
            ours = order is not None and (
                message["purchase_number"],
                message["amount_minor"],
                message["currency"],
            ) == (number_of(order), order["told_amount"], order["currency"])
            newer = ours and message["sequence"] > order["last_sequence"]
            # The hash of the receipt stays here, outside ReclaimRail's own database.
            db.execute(
                "INSERT INTO messages VALUES (?, ?, ?, ?, 1, ?, ?, ?)",
                (
                    event,
                    order["id"] if ours else None,
                    body.decode(),
                    body_sha256,
                    newer,
                    message.get("receipt_sha256"),
                    int(now),
                ),
            )
            if newer:
                db.execute(
                    "UPDATE orders SET last_sequence = ? WHERE id = ?",
                    (message["sequence"], order["id"]),
                )
                self._use(db, order, message)
        return {"event_id": event}

    def _use(self, db: sqlite3.Connection, order: sqlite3.Row, message: dict[str, Any]) -> None:
        order_id = order["id"]
        if message["type"] == "recovery.intent":
            # An address for an order that is over or was replaced is never shown to anybody.
            if order["ended"] is None and not order["replaced"]:
                # A real shop now writes to its customer. This one shows it on its own page.
                db.execute(
                    "UPDATE orders SET pay_url = ?, pay_until = ? WHERE id = ?",
                    (message["pay_url"], message["pay_until"], order_id),
                )
            return
        if message["type"] != "purchase.result":
            return
        if order["needs_person"] in OWN_FINDINGS:
            return  # Only a person here can settle what this shop found itself.
        if message["result"] == "recovered":
            if order["told_amount"] != order["amount_minor"]:
                # Paid on the old order, but the purchase costs something else now.
                db.execute(
                    "UPDATE orders SET pay_url = NULL, needs_person = 'paid_another_amount'"
                    " WHERE id = ?",
                    (order_id,),
                )
            elif self._fulfil(
                db, order_id, because=message["credit"], payment_id=message["payment_id"]
            ):
                db.execute("UPDATE orders SET needs_person = NULL WHERE id = ?", (order_id,))
            return
        # "stopped" never means paid, and it takes nothing back.
        # Two cases need a look before anybody pays again.
        unclear = message["result"] == "needs_attention" or message["reason"] == PAID_ELSEWHERE
        if order["replaced"] and not unclear:
            return  # Our own newer order goes on.
        db.execute(
            "UPDATE orders SET pay_url = NULL, pay_until = NULL, needs_person = ? WHERE id = ?",
            (message["reason"] if unclear else None, order_id),
        )


# --- Pages. ---------------------------------------------------------------------------------------


def page(title: str, content: str) -> bytes:
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex"><title>{html.escape(title)}</title>
<style>body{{font:17px/1.5 system-ui;max-width:34rem;margin:3rem auto;padding:0 1rem;color:#1c2733}}
button,.button{{display:inline-block;padding:.7rem 1.2rem;border:0;border-radius:.5rem;
background:#1a5fb4;color:#fff;font:inherit;font-weight:600;text-decoration:none;cursor:pointer}}
.quiet{{background:#e4e9ee;color:#1c2733}}textarea{{width:100%;font:inherit}}
small{{color:#52606d}}</style></head><body><h1>{html.escape(title)}</h1>{content}
<p><small>{SHOP_NAME}, a sample. Test Mode: no real money moves, nothing is delivered.</small></p>
</body></html>""".encode()


def money(order: sqlite3.Row) -> str:
    return f"{order['currency']} {order['amount_minor'] / 100:,.2f}"


def product_page() -> bytes:
    offers = "".join(
        f"""<h2>{html.escape(name)}</h2><p>{CURRENCY} {price / 100:,.2f}</p>
<form method="post" action="/orders"><input type="hidden" name="product" value="{key}">
<p><label><input type="checkbox" name="contact" value="yes">
If my payment does not work, you may send me a message about this order.</label></p>
<button>Buy</button></form>"""
        for key, (name, price) in PRODUCTS.items()
    )
    return page(SHOP_NAME, offers)


def _form(order: sqlite3.Row, action: str, label: str, hidden: str = "") -> str:
    return (
        f'<form method="post" action="/orders/{order["page_key"]}/{action}">{hidden}'
        f'<p><button class="quiet">{label}</button></p></form>'
    )


def _write_to_us(order: sqlite3.Row) -> str:
    return f"""<form method="post" action="/orders/{order["page_key"]}/message">
<p><label>Write to us about this order<br>
<textarea name="text" rows="3" maxlength="{MAXIMUM_MESSAGE}" required></textarea></label></p>
<p><button class="quiet">Send</button></p></form>"""


def order_page(order: sqlite3.Row, key_id: str) -> bytes:
    product = html.escape(PRODUCTS[order["product"]][0])
    facts = f"<p>Order {number_of(order)}: {product}, {html.escape(money(order))}</p>"
    write = _write_to_us(order)
    if order["because"] is not None:
        twice = "<p>We may have received a second payment. We are checking it.</p>"
        return page(
            "Thank you, your order is paid",
            facts + "<p>We are packing it now.</p>" + (twice if order["needs_person"] else ""),
        )
    if order["razorpay_order_id"] is None:
        return page("This order was not started", facts + '<p><a href="/">Start again</a></p>')
    if order["needs_person"] is not None:
        return page(
            "We are checking this order",
            facts + "<p>There may already be a payment. Please do not pay again.</p>" + write,
        )
    if order["ended"] is not None:
        return page(
            "This order is cancelled" if order["ended"] == CANCELLED else "This order has expired",
            facts
            + "<p>Please do not pay for it any more. If you have paid, please write to us.</p>"
            + write
            + '<p><a href="/">Start a new order</a></p>',
        )
    if order["confirming"] is not None:
        return page(
            "Your payment is being confirmed",
            facts
            + "<p>Please do not pay again. Load this page again in a few minutes.</p>"
            + write,
        )
    more = (
        write
        + _form(order, "again", "Start a new payment")
        + _form(
            order,
            "again",
            f"Add a gift wrap for {CURRENCY} {GIFT_WRAP_MINOR / 100:,.2f}",
            '<input type="hidden" name="gift_wrap" value="yes">',
        )
        + _form(order, "cancel", "Cancel this order")
    )
    if order["pay_url"] is not None:
        # We know of no payment. That is not the same as "there is none".
        unknown = "<p>If you have already paid, please do not pay again.</p>"
        if datetime.fromisoformat(order["pay_until"]).timestamp() <= time.time():
            return page(
                "This order is not confirmed as paid",
                f"{facts}{unknown}<p>If you have not paid, please write to us.</p>{write}",
            )
        return page(
            "This order is not confirmed as paid yet",
            f"""{facts}{unknown}<p>If you have not paid, you can finish this order here:</p>
<p><a class="button" rel="noreferrer"
 href="{html.escape(order["pay_url"])}">Complete payment</a></p>{more}""",
        )
    start = json.dumps(
        {
            "key": key_id,
            "order_id": order["razorpay_order_id"],
            "amount": order["amount_minor"],
            "currency": order["currency"],
            "name": SHOP_NAME,
        }
    ).replace("<", "\\u003c")
    return page(
        "Pay for your order",
        f"""{facts}<p id="note" role="status"></p><button id="pay">Pay</button>
<script src="{CHECKOUT_SCRIPT}"></script><script>
const note = document.getElementById("note");
const pay = document.getElementById("pay");
const start = {start};
pay.onclick = () => new Razorpay({{...start, handler: async (paid) => {{
  pay.disabled = true;
  note.textContent = "Checking your payment. Please do not pay again.";
  await fetch("/orders/{order["page_key"]}/paid", {{method: "POST", body: new URLSearchParams({{
    payment_id: paid.razorpay_payment_id, signature: paid.razorpay_signature}})}});
  location.reload();
}}}}).open();</script>{more}""",
    )


class Handler(BaseHTTPRequestHandler):
    shop: Shop
    timeout = 20

    def log_message(self, format: str, *args: Any) -> None:
        """No access log: the addresses of orders are secrets of the customers."""

    def _answer(self, status: int, body: bytes, kind: str = "text/html; charset=utf-8") -> None:
        self.send_response(status)
        for name, value in {
            "Content-Type": kind,
            "Content-Length": str(len(body)),
            "Cache-Control": "no-store",
            "Referrer-Policy": "strict-origin",
            "X-Content-Type-Options": "nosniff",
        }.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def _see(self, page_key: str) -> None:
        self.send_response(303)
        self.send_header("Location", f"/orders/{page_key}")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _problem(self, status: int, text: str) -> None:
        self._answer(status, page("Sorry", f"<p>{html.escape(text)}</p>"))

    def _body(self) -> bytes | None:
        length = self.headers.get("Content-Length") or ""
        if not re.fullmatch(r"[0-9]{1,9}", length) or int(length) > MAXIMUM_BODY:
            return None
        return self.rfile.read(int(length))

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        if path == "/":
            return self._answer(200, product_page())
        if path == "/health":
            return self._answer(200, b'{"status": "ok"}', "application/json")
        match = re.fullmatch(r"/orders/([A-Za-z0-9_-]{32})", path)
        order = self.shop.order(match[1]) if match else None
        if order is None:
            return self._problem(404, "This page does not exist.")
        try:
            if self.shop.look_again(order["page_key"]):
                order = self.shop.order(order["page_key"]) or order
        except NotPossible:
            pass  # The page says what is known: nobody pays again before it is clear.
        return self._answer(200, order_page(order, self.shop.config.key_id))

    def do_POST(self) -> None:
        path = urlsplit(self.path).path
        body = self._body()
        if body is None:
            return self._problem(413, "This is too much.")
        try:
            if path == "/reclaimrail/messages":
                answer = self.shop.receive(self.headers, body, time.time())  # type: ignore[arg-type]
                return self._answer(200, json.dumps(answer).encode(), "application/json")
            if path == "/razorpay/events":
                self.shop.razorpay_event(self.headers, body)  # type: ignore[arg-type]
                return self._answer(200, b"{}", "application/json")
            form = {name: values[0] for name, values in parse_qs(body.decode()).items()}
            if path == "/orders":
                order = self.shop.buy(
                    may_be_contacted=form.get("contact") == "yes",
                    product=form.get("product", "shirt"),
                )
                return self._see(order["page_key"])
            match = re.fullmatch(r"/orders/([A-Za-z0-9_-]{32})/(paid|cancel|again|message)", path)
            if match and self.shop.order(match[1]) is not None:
                key, action = match.groups()
                if action == "paid":
                    paid = self.shop.paid_in_checkout(
                        key, form.get("payment_id", ""), form.get("signature", "")
                    )
                    return self._answer(
                        200, json.dumps({"paid": paid}).encode(), "application/json"
                    )
                if action == "cancel":
                    self.shop.end(key)
                elif action == "again":
                    self.shop.order_again(key, gift_wrap=form.get("gift_wrap") == "yes")
                else:
                    self.shop.customer_writes(key, form.get("text", ""))
                return self._see(key)
        except NotGenuine:
            return self._problem(401, "This request is not signed correctly.")
        except NotPossible as problem:
            return self._problem(503, str(problem))
        except (KeyError, TypeError, ValueError, UnicodeDecodeError):
            return self._problem(400, "This request cannot be read.")
        return self._problem(404, "This page does not exist.")


def serve(config: Config) -> None:
    shop = Shop(config)

    def report_again() -> None:
        while True:
            time.sleep(REPORT_PAUSE_SECONDS)
            for step in (
                shop.expire_old_orders,
                shop.ask_about_ended_orders,
                shop.report_waiting_orders,
                shop.send_reports,
            ):
                try:
                    step()
                except Exception as error:  # noqa: BLE001 - this loop must outlive every surprise
                    print(f"Reports wait: {type(error).__name__}", file=sys.stderr)

    threading.Thread(target=report_again, daemon=True).start()
    server = ThreadingHTTPServer(
        (config.host, config.port), type("ShopHandler", (Handler,), {"shop": shop})
    )
    print(f"{SHOP_NAME} on http://{config.host}:{config.port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    try:
        serve(Config.from_environment(os.environ))
    except ValueError as problem:
        raise SystemExit(str(problem)) from None
