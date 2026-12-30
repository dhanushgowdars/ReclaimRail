"""A small shop that uses ReclaimRail as any other shop would. An example, not a product.

It knows only what `docs/contracts.md` tells every shop (sections 26, 27 and 36). It shares no code,
no database and no table with ReclaimRail, and needs nothing beside Python itself.

It works only with Razorpay Test Mode keys. No real money moves and nothing is really delivered.
"""

import base64
import binascii
import email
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
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import closing, contextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone
from email import policy
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import format_datetime, make_msgid
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, NamedTuple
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
# Slows down whoever tries passwords.
WRONG_PASSWORD_SECONDS = 1.0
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
    "refund_failed",
    "paid_after_closing",
}

# What Razorpay knows about the payments of one purchase.
PAID, UNCLEAR, ON_ITS_WAY, NOTHING_PAID = "paid", "unclear", "on_its_way", "nothing_paid"

# How a person can settle an order. None of them delivers, refunds or asks for money.
MONEY_RETURNED, NO_PAYMENT, BY_HAND = "money_returned", "no_payment", "by_hand"
SHORTEST_NOTE, LONGEST_NOTE = 10, 500
STAFF_LIST = 200

# The test inbox is a folder on this computer. ".invalid" can never be the address of anybody.
MAIL_DOMAIN = "sample-shop.invalid"
# HTTPS, or this computer. No path, no sign-in data.
WEB_ADDRESS = (
    r"https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?|http://(?:127\.0\.0\.1|localhost)(?::[0-9]{1,5})?"
)
# ReclaimRail looks first and signs then. What came this shortly before, it may not have seen.
UNSEEN_SECONDS = 30
# How long ReclaimRail's "you may write now" can count at most.
LONGEST_PERMISSION_SECONDS = 60
WRITE, DO_NOT_WRITE = "write", "do_not_write"
PERMISSION, OUTCOME = "/merchant/delivery-permission", "/merchant/delivery-outcome"
# India has one time zone and no summer time, so this needs no table of time zones.
INDIA = timezone(timedelta(hours=5, minutes=30))
STOP, ALREADY_PAID = "stop", "already-paid"
# Why a letter was not written. For the staff, and for ReclaimRail as one of these words.
NOT_WRITTEN = {
    "paid": "the order is paid",
    "order_over": "the order is over",
    "payment_unclear": "a payment is unclear or on its way",
    "new_try": "the customer tried to pay again meanwhile",
    "customer_stopped": "the customer wants no messages",
    "customer_wrote": "the customer wrote, and ReclaimRail had not weighed it yet",
    "no_permission": "the customer did not agree to an e-mail",
    "replaced": "something newer took its place",
    "address_ended": "the time of the address was over",
    "too_old": "the check of ReclaimRail was too old, and no newer one came",
    "not_allowed": "ReclaimRail said just before that it must not leave",
    "wrong_address": "the address is not on the page for payments that this shop knows",
}

# A payment that is said to exist, and not the one that the order was delivered for.
OPEN_PAYMENT = """(confirming IS NOT NULL AND confirming IS NOT
    (SELECT payment_id FROM fulfilments WHERE order_id = orders.id))"""

# Columns that a shop from before does not have yet.
NEW_COLUMNS = {
    "orders": {
        "must_ask": "INTEGER NOT NULL DEFAULT 0",
        # 0: from before, so nobody knows. Such an order never expires.
        "created_at": "INTEGER NOT NULL DEFAULT 0",
        "product": "TEXT NOT NULL DEFAULT 'shirt'",
        # "cancelled" or "expired". Over for good.
        "ended": "TEXT",
        # Counts what we told ReclaimRail about the purchase itself.
        "status_reports": "INTEGER NOT NULL DEFAULT 0",
        # What a person decided last (settlements). From then on nothing is delivered by itself.
        "closed": "INTEGER",
        # When Razorpay is asked next about the payment in "confirming", and how often it was.
        "ask_at": "INTEGER NOT NULL DEFAULT 0",
        "asks": "INTEGER NOT NULL DEFAULT 0",
        # What ReclaimRail said to the report about the order.
        "last_answer": "INTEGER",
        # What the customer agreed to: a yes for one channel is no yes for another.
        "contact_channel": "TEXT NOT NULL DEFAULT 'sms'",
        # The customer pressed "stop". The shop itself then writes no more, whoever asks for it.
        "no_messages": "INTEGER NOT NULL DEFAULT 0",
        # The message of ReclaimRail after which the customer said "already paid".
        "said_paid": "INTEGER",
    },
    "replaced_orders": {"last_answer": "INTEGER"},
    # 1: ReclaimRail is told what became of the letter. It is told once.
    "letters": {"told": "INTEGER NOT NULL DEFAULT 0"},
    "reports": {"last_answer": "INTEGER", "confirmed_at": "INTEGER NOT NULL DEFAULT 0"},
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
-- What a person decided, with what Razorpay showed at that moment. Never changed afterwards.
CREATE TABLE IF NOT EXISTS settlements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL REFERENCES orders (id),
    problem TEXT NOT NULL,
    outcome TEXT NOT NULL,
    note TEXT NOT NULL,
    decided_by TEXT NOT NULL,
    payments TEXT NOT NULL,
    settled_at INTEGER NOT NULL
);
-- Everything that needs a person, each for itself. What ReclaimRail said, it can take back. What
-- the shop found itself, only a person settles. "needs_person" of the order shows the first one.
CREATE TABLE IF NOT EXISTS warnings (
    order_id INTEGER NOT NULL REFERENCES orders (id),
    source TEXT NOT NULL CHECK (source IN ('shop', 'reclaimrail')),
    reason TEXT NOT NULL,
    PRIMARY KEY (order_id, source, reason)
);
CREATE TRIGGER IF NOT EXISTS warning_comes AFTER INSERT ON warnings BEGIN
    UPDATE orders SET needs_person = (SELECT reason FROM warnings WHERE order_id = NEW.order_id
        ORDER BY source DESC, rowid LIMIT 1) WHERE id = NEW.order_id;
END;
CREATE TRIGGER IF NOT EXISTS warning_goes AFTER DELETE ON warnings BEGIN
    UPDATE orders SET needs_person = (SELECT reason FROM warnings WHERE order_id = OLD.order_id
        ORDER BY source DESC, rowid LIMIT 1) WHERE id = OLD.order_id;
END;
-- One failed refund asks for a person once, however often Razorpay tells it.
CREATE TABLE IF NOT EXISTS failed_refunds (
    refund_id TEXT PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES orders (id)
);
-- What this shop writes to its customer because of one message of ReclaimRail. One row for each, so
-- a repeat writes nothing twice. "unclear" is stored before a letter leaves, and "sent" after it:
-- whatever stops in between leaves "unclear", and that is never tried again.
CREATE TABLE IF NOT EXISTS letters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL UNIQUE REFERENCES messages (event_id),
    order_id INTEGER NOT NULL REFERENCES orders (id),
    sequence INTEGER NOT NULL,
    -- When ReclaimRail signed it, and so had checked everything.
    checked_at INTEGER NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('waiting', 'unclear', 'sent', 'not_sent')),
    reason TEXT,
    file TEXT NOT NULL UNIQUE,
    changed_at INTEGER NOT NULL
);
"""


class NotGenuine(Exception):
    """The message is not signed as agreed, or it is old. Nothing is done with it."""


class NotPossible(Exception):
    """Another system could not be asked or said no. The text is for the customer."""


class NotSettled(Exception):
    """A person cannot close the order in this way now. The text is for the staff."""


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
    # Opens the page of the staff. Empty: there is no such page.
    staff_password: str = field(default="", repr=False)
    # A folder on this computer that takes what customers would get. None: nobody is written to.
    test_inbox: Path | None = None
    # Where the addresses for payments must lie. Another one never reaches a customer.
    pay_page_url: str = ""
    # Where customers reach this shop. Empty: on this computer.
    own_url: str = ""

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
        if self.staff_password and len(self.staff_password) < 16:
            raise ValueError("The password of the staff page needs at least 16 characters")
        if self.staff_password in {self.shared_secret, self.key_secret, self.webhook_secret} - {""}:
            raise ValueError("The password of the staff page is used for something else")
        if self.test_inbox is not None and not re.fullmatch(WEB_ADDRESS, self.pay_page_url):
            raise ValueError("The test inbox needs the address of the page for payments")
        if self.own_url and not re.fullmatch(WEB_ADDRESS, self.own_url):
            raise ValueError("The address of this shop must be HTTPS or on this computer")

    @classmethod
    def from_environment(cls, names: Mapping[str, str]) -> "Config":
        def need(name: str) -> str:
            value = names.get(f"SAMPLE_SHOP_{name}", "").strip()
            if not value:
                raise ValueError(f"SAMPLE_SHOP_{name} is missing")
            return value

        inbox = names.get("SAMPLE_SHOP_TEST_INBOX", "").strip()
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
            staff_password=names.get("SAMPLE_SHOP_STAFF_PASSWORD", "").strip(),
            order_lifetime_minutes=int(names.get("SAMPLE_SHOP_ORDER_LIFETIME_MINUTES") or 0),
            test_inbox=Path(inbox) if inbox else None,
            pay_page_url=names.get("SAMPLE_SHOP_PAY_PAGE_URL", "").strip().rstrip("/"),
            own_url=names.get("SAMPLE_SHOP_OWN_URL", "").strip().rstrip("/"),
        )


def number_of(order: sqlite3.Row | int) -> str:
    """The shop's own number of a purchase, as its customer knows it."""
    return f"A-{1000 + (order if isinstance(order, int) else order['id'])}"


class Until(NamedTuple):
    """An end by the clock of this computer, and by one that nobody can set."""

    clock: float
    steady: float


class Shop:
    def __init__(self, config: Config) -> None:
        self.config = config
        if config.test_inbox is not None:
            try:
                config.test_inbox.mkdir(mode=0o700, parents=True, exist_ok=True)
            except OSError:
                raise ValueError("The test inbox is not a folder that can be used") from None
        with closing(self._connect()) as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.executescript(TABLES)
            for table, columns in NEW_COLUMNS.items():
                known = {column["name"] for column in db.execute(f"PRAGMA table_info({table})")}
                for name, kind in columns.items():
                    if name not in known:
                        db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
            for old in db.execute(
                "SELECT id, needs_person FROM orders WHERE needs_person IS NOT NULL"
                " AND id NOT IN (SELECT order_id FROM warnings)"
            ).fetchall():
                source = "shop" if old["needs_person"] in OWN_FINDINGS else "reclaimrail"
                self._warn(db, old["id"], old["needs_person"], source)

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

    @staticmethod
    def _warn(db: sqlite3.Connection, order_id: int, reason: str, source: str = "shop") -> None:
        db.execute(
            "INSERT INTO warnings VALUES (?, ?, ?) ON CONFLICT DO NOTHING",
            (order_id, source, reason),
        )

    @classmethod
    def _told(cls, db: sqlite3.Connection, order_id: int, reason: str | None) -> None:
        """The newest word of ReclaimRail replaces its earlier one. The shop's own findings stay."""
        db.execute(
            "DELETE FROM warnings WHERE order_id = ? AND source = 'reclaimrail'", (order_id,)
        )
        if reason is not None:
            cls._warn(db, order_id, reason, "reclaimrail")

    @staticmethod
    def _found_here(db: sqlite3.Connection, order_id: int) -> bool:
        return (
            db.execute(
                "SELECT 1 FROM warnings WHERE order_id = ? AND source = 'shop'", (order_id,)
            ).fetchone()
            is not None
        )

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
        answer = self._tell("/merchant/orders", body)
        done = answer in (200, 202, 409)
        with self._write() as db:
            # The order may have been replaced while we were waiting for the answer.
            db.execute(
                "UPDATE orders SET reported = MAX(reported, ?), report_tries = report_tries + 1,"
                " last_answer = ? WHERE id = ? AND razorpay_order_id = ?",
                (done, answer, order["id"], order["razorpay_order_id"]),
            )
            db.execute(
                "UPDATE replaced_orders SET reported = MAX(reported, ?), last_answer = ?"
                " WHERE razorpay_order_id = ?",
                (done, answer, order["razorpay_order_id"]),
            )
        return done

    def _tell(self, path: str, body: bytes) -> int | None:
        return self._post(path, body)[0]

    def _post(self, path: str, body: bytes) -> tuple[int | None, Mapping[str, str], bytes]:
        """One signed request. The status of the answer, or None without one."""
        request = Request(
            self.config.reclaimrail_url + path, data=body, headers=self.signed(body, time.time())
        )
        try:
            with _opener.open(request, timeout=5) as response:
                return int(response.status), response.headers, response.read(MAXIMUM_BODY)
        except HTTPError as error:
            return error.code, {}, b""
        except NO_CONNECTION:
            return None, {}, b""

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
            if self._send(report, moment) is None:
                return  # Nobody answers. The others wait for the next round.

    def _send(self, report: sqlite3.Row, moment: int) -> int | None:
        """The bytes are the stored ones, each time. Only the time and its signature are new,
        because ReclaimRail takes a signature for five minutes only."""
        answer = self._tell(report["path"], report["body"].encode())
        confirmed = answer if answer in (200, 202, 409) else None
        pause = min(REPORT_PAUSE_SECONDS << min(report["tries"], 10), LONGEST_REPORT_PAUSE_SECONDS)
        with self._write() as db:
            db.execute(
                "UPDATE reports SET tries = tries + 1, next_try_at = ?, last_answer = ?,"
                " confirmed_at = CASE WHEN confirmed_with IS NULL THEN ? ELSE confirmed_at END,"
                " confirmed_with = COALESCE(confirmed_with, ?) WHERE id = ?",
                (moment + pause, answer, int(time.time()), confirmed, report["id"]),
            )
        return answer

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
        channel = "sms" if self.config.test_inbox is None else "email"
        with self._write() as db:
            number = number_of(
                db.execute(
                    "INSERT INTO orders"
                    " (page_key, amount_minor, currency, may_be_contacted, created_at, product,"
                    " contact_channel) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        page_key,
                        price,
                        CURRENCY,
                        may_be_contacted,
                        int(time.time()),
                        product,
                        channel,
                    ),
                ).lastrowid
                or 0
            )
        created = self._create_order(number, number, price, channel if may_be_contacted else None)
        with self._write() as db:
            db.execute(
                "UPDATE orders SET razorpay_order_id = ? WHERE page_key = ?", (created, page_key)
            )
        order = self.order(page_key)
        assert order is not None
        # Selling never waits for ReclaimRail. A report that failed is repeated in the background.
        self.report_order(order)
        return order

    def _create_order(self, number: str, receipt: str, amount: int, channel: str | None) -> str:
        notes = {"purchase_id": number}
        if channel is not None:
            # Section 26: this customer agreed to be contacted about this purchase in this way.
            notes["recovery_contact"] = channel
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
            and order["closed"] is None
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
        agreed = order["may_be_contacted"] and not order["no_messages"]
        created = self._create_order(
            number_of(order), receipt, amount, order["contact_channel"] if agreed else None
        )
        with self._write() as db:
            old = order["razorpay_order_id"]
            changed = db.execute(
                "UPDATE orders SET razorpay_order_id = ?, amount_minor = ?, reported = 0,"
                " report_tries = 0, last_answer = NULL, pay_url = NULL, pay_until = NULL,"
                " created_at = ? WHERE id = ? AND razorpay_order_id = ?"
                " AND ended IS NULL AND closed IS NULL"
                " AND needs_person IS NULL AND confirming IS NULL"
                " AND NOT EXISTS (SELECT 1 FROM fulfilments WHERE order_id = orders.id)",
                (created, amount, int(time.time()), order["id"], old),
            ).rowcount
            # Not changed: something happened meanwhile. Nobody ever sees the new order then.
            if changed:
                db.execute(
                    "INSERT INTO replaced_orders"
                    " (razorpay_order_id, order_id, amount_minor, reported, last_answer)"
                    " VALUES (?, ?, ?, ?, ?)",
                    (
                        old,
                        order["id"],
                        order["amount_minor"],
                        order["reported"],
                        order["last_answer"],
                    ),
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
                " WHERE id = ? AND ended IS NULL AND closed IS NULL"
                " AND confirming IS NULL AND needs_person IS NULL"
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
                " AND ended IS NULL AND closed IS NULL AND needs_person IS NULL"
                " AND confirming IS NULL AND razorpay_order_id IS NOT NULL"
                " AND NOT EXISTS (SELECT 1 FROM fulfilments WHERE order_id = orders.id)"
                " ORDER BY id LIMIT 20",
                (int(time.time() if now is None else now) - lifetime,),
            ).fetchall()
        return sum(self.end(order["page_key"], EXPIRED) for order in old)

    def ask_about_ended_orders(self) -> None:
        """Cancelled while Razorpay was silent, or the customer says "paid". Is there a payment?"""
        with closing(self._connect()) as db:
            open_questions = db.execute(
                "SELECT page_key FROM orders WHERE must_ask = 1 AND ended IS NOT NULL"
                " ORDER BY id LIMIT 20"
            ).fetchall()
        for each in open_questions:
            order = self.order(each["page_key"])
            if order is not None and self._ask_razorpay(order) != ON_ITS_WAY:
                with self._write() as db:
                    db.execute("UPDATE orders SET must_ask = 0 WHERE id = ?", (order["id"],))

    def ask_about_waiting_payments(self, now: float | None = None) -> None:
        """Somebody is said to have paid, and Razorpay did not say yes or no yet. The pause grows to
        an hour. Until then the order stands on the page of the staff."""
        moment = int(time.time() if now is None else now)
        with self._write() as db:
            waiting = db.execute(
                f"SELECT page_key, asks FROM orders WHERE ({OPEN_PAYMENT}"
                " OR (must_ask = 1 AND ended IS NULL)) AND ask_at <= ?"
                " ORDER BY ask_at, id LIMIT 20",
                (moment,),
            ).fetchall()
            for each in waiting:
                pause = REPORT_PAUSE_SECONDS << min(each["asks"], 10)
                db.execute(
                    "UPDATE orders SET asks = asks + 1, ask_at = ? WHERE page_key = ?",
                    (moment + min(pause, LONGEST_REPORT_PAUSE_SECONDS), each["page_key"]),
                )
        for each in waiting:
            with suppress(NotPossible):
                self.look_again(each["page_key"])

    def customer_writes(self, page_key: str, text: str) -> bool:
        """Hand over what the customer wrote about this order (section 28). We answer nobody."""
        order, words = self.order(page_key), " ".join(text.split())
        if order is None or order["razorpay_order_id"] is None or not words:
            return False
        with self._write() as db:
            self._pass_on(db, order, words)
        self.send_reports()
        return True

    def customer_presses(self, page_key: str, button: str) -> None:
        """ "Stop" or "already paid", from a letter. It goes the same way as written words.

        Pressing again passes nothing on. "Already paid" is a claim: Razorpay is asked until it
        answers, and until then the page of the order offers no payment.
        """
        order = self.order(page_key)
        if order is None or order["razorpay_order_id"] is None:
            return
        with self._write() as db:
            new = db.execute(
                "UPDATE orders SET no_messages = 1 WHERE id = ? AND no_messages = 0"
                if button == STOP
                else "UPDATE orders SET said_paid = last_sequence"
                " WHERE id = ? AND said_paid IS NOT last_sequence",
                (order["id"],),
            ).rowcount
            if new:
                self._pass_on(db, order, BUTTONS[button].words)
            if button == ALREADY_PAID:
                # An order that is delivered, closed or with a person is left as it is.
                db.execute(
                    "UPDATE orders SET must_ask = 1, asks = 0, ask_at = 0 WHERE id = ?"
                    " AND must_ask = 0 AND closed IS NULL"
                    " AND (needs_person IS NULL OR needs_person = ?)"
                    " AND NOT EXISTS (SELECT 1 FROM fulfilments WHERE order_id = orders.id)",
                    (order["id"], PAID_ELSEWHERE),
                )
        self.send_reports()
        if button == ALREADY_PAID:
            with suppress(NotPossible):
                self.look_again(page_key)

    @staticmethod
    def _pass_on(db: sqlite3.Connection, order: sqlite3.Row, words: str) -> None:
        message = {
            "message_id": f"shop-{uuid4()}",
            "purchase_number": number_of(order),
            "channel": "chat",
            "text": words[:MAXIMUM_MESSAGE],
            "sent_at": datetime.now(UTC).isoformat(),
        }
        db.execute(
            "INSERT INTO reports (order_id, path, body)"
            " VALUES (?, '/merchant/customer-messages', ?)",
            (order["id"], json.dumps(message)),
        )

    # --- Writing to the customer: one letter for each address, into the test inbox only. ---

    def write_to_customers(self, clock: Callable[[], float] = time.time) -> None:
        """Try every letter that waits. Each one leaves once, or never."""
        if self.config.test_inbox is None:
            return
        self._tell_of_unclear_letters(clock())
        with closing(self._connect()) as db:
            waiting = db.execute(
                "SELECT letters.id, page_key FROM letters JOIN orders"
                " ON orders.id = letters.order_id WHERE state = 'waiting'"
                " ORDER BY letters.id LIMIT 20"
            ).fetchall()
        for letter in waiting:
            try:
                self._write_letter(letter["id"], letter["page_key"], clock)
            except Exception as error:  # noqa: BLE001 - one letter must not hold back the others
                # If it had begun to leave, it stays "unclear": a part of it may have arrived.
                print(f"A letter did not leave: {type(error).__name__}", file=sys.stderr)

    def _write_letter(self, letter_id: int, page_key: str, clock: Callable[[], float]) -> None:
        letter = self._weigh(letter_id, clock)
        if letter is None:
            return
        order = self.order(page_key)
        assert order is not None
        try:
            seen = self._payments_seen(order)
            # The list of payments can be behind the order itself.
            nothing_came = all(
                self._razorpay("GET", f"/v1/orders/{each['razorpay_order_id']}").get("amount_paid")
                == 0
                for each in self._orders_of(order)
            )
        except NotPossible:
            return  # Asked again in the next round, until the check of ReclaimRail is too old.
        if not seen:
            return  # A payment failed, or there would be no letter. So this answer is not whole.
        found = self._judge(order, seen)
        if found == NOTHING_PAID and not nothing_came:
            return
        payments = tuple(item for item, _ in seen)
        until: Until | None = None  # Without a permission nothing leaves, whatever changes below.
        if self._why_not_after_asking(letter, found, payments) is None:
            # The last question before the letter. Its answer is for this one try only and is
            # stored nowhere, so nothing can use it a second time.
            permission = self._ask_permission(letter["event_id"], clock)
            if permission is None:
                return  # Without a clear answer nobody is written to. Asked again next time.
            may, until = permission
            if may == DO_NOT_WRITE:
                return self._not_allowed(letter_id, int(clock()))
        letter = self._weigh(letter_id, clock, found, payments)
        if letter is None:
            return
        if not self._hand_over(letter, until, clock):
            # The time ran out before the folder was touched, so nothing left. The next round has
            # to ask for a new permission.
            with self._write() as db:
                db.execute(
                    "UPDATE letters SET state = 'waiting' WHERE id = ? AND state = 'unclear'",
                    (letter_id,),
                )
            return
        with self._write() as db:
            db.execute(
                "UPDATE letters SET state = 'sent', changed_at = ? WHERE id = ?",
                (int(clock()), letter_id),
            )
            self._tell_outcome(db, letter_id, "written")

    def _ask_permission(
        self, event_id: str, clock: Callable[[], float]
    ) -> tuple[str, Until] | None:
        """May the letter leave now, and until when? None: no answer that counts."""
        question, asked = str(uuid4()), Until(clock(), time.monotonic())
        body = json.dumps({"event_id": event_id, "question_id": question}).encode()
        status, headers, content = self._post(PERMISSION, body)
        if status != 200:
            return None
        stamp = headers.get("X-ReclaimRail-Timestamp") or ""
        text = f"reclaimrail-letter-permission.v1.{self.config.account_id}.{question}.{stamp}."
        expected = hmac.new(
            self.config.shared_secret.encode(), text.encode() + content, hashlib.sha256
        ).hexdigest()
        given = headers.get("X-ReclaimRail-Signature") or ""
        if not hmac.compare_digest(expected.encode(), given.encode()):
            return None
        try:
            said = json.loads(content)
            if (said["event_id"], said["question_id"]) != (event_id, question):
                return None
            if said["answer"] == DO_NOT_WRITE:
                return DO_NOT_WRITE, asked
            if said["answer"] != WRITE:
                return None
            answered, ends = (
                datetime.fromisoformat(said[name]).timestamp()
                for name in ("answered_at", "valid_until")
            )
        except (KeyError, TypeError, ValueError):
            return None
        if not 0 <= ends - answered <= LONGEST_PERMISSION_SECONDS:
            return None
        # Counted from our question as well: the clocks of two computers can differ, and ours can
        # be set back meanwhile.
        lasts = ends - answered
        return WRITE, Until(min(ends, asked.clock + lasts), asked.steady + lasts)

    def _not_allowed(self, letter_id: int, moment: int) -> None:
        with self._write() as db:
            if db.execute(
                "UPDATE letters SET state = 'not_sent', reason = 'not_allowed', changed_at = ?"
                " WHERE id = ? AND state = 'waiting'",
                (moment, letter_id),
            ).rowcount:
                self._tell_outcome(db, letter_id, "not_written", "not_allowed")

    @staticmethod
    def _tell_outcome(
        db: sqlite3.Connection, letter_id: int, outcome: str, reason: str | None = None
    ) -> None:
        """Kept together with the end of the letter, and repeated like every other report. Only the
        first word counts there, so there is never a second one."""
        letter = db.execute(
            "UPDATE letters SET told = 1 WHERE id = ? AND told = 0 RETURNING event_id, order_id",
            (letter_id,),
        ).fetchone()
        if letter is None:
            return
        report = {"event_id": letter["event_id"], "outcome": outcome, "reason": reason}
        db.execute(
            "INSERT INTO reports (order_id, path, body) VALUES (?, ?, ?)",
            (letter["order_id"], OUTCOME, json.dumps(report)),
        )

    def _tell_of_unclear_letters(self, now: float) -> None:
        """A letter that began to leave and has no end after five minutes. Nobody knows more."""
        with self._write() as db:
            for letter in db.execute(
                "SELECT id FROM letters WHERE state = 'unclear' AND told = 0 AND changed_at <= ?",
                (int(now) - SIGNATURE_LIFETIME_SECONDS,),
            ).fetchall():
                self._tell_outcome(db, letter["id"], "unclear")

    def _weigh(
        self,
        letter_id: int,
        clock: Callable[[], float],
        found: str | None = None,
        payments: Sequence[dict[str, Any]] = (),
    ) -> sqlite3.Row | None:
        """A letter against which nothing speaks. Otherwise the reason is kept and it never leaves.

        With ``found``, what Razorpay said just now, the letter is also taken: it is "unclear" from
        then on, and nobody else gets it.
        """
        with self._write() as db:
            letter: sqlite3.Row | None = db.execute(
                "SELECT orders.*, fulfilments.because, letters.sequence, letters.checked_at,"
                " letters.file, letters.event_id"
                " FROM letters JOIN orders ON orders.id = letters.order_id"
                " LEFT JOIN fulfilments ON fulfilments.order_id = orders.id"
                " WHERE letters.id = ? AND state = 'waiting'",
                (letter_id,),
            ).fetchone()
            if letter is None:
                return None
            now = clock()
            why = self._why_not(db, letter, now)
            if why is None and found is not None:
                why = self._why_not_after_asking(letter, found, payments)
            if why is not None or found is not None:
                db.execute(
                    "UPDATE letters SET state = ?, reason = ?, changed_at = ? WHERE id = ?",
                    ("unclear" if why is None else "not_sent", why, int(now), letter_id),
                )
            if why is not None:
                self._tell_outcome(db, letter_id, "not_written", why)
        return letter if why is None else None

    @staticmethod
    def _why_not_after_asking(
        letter: sqlite3.Row, found: str, payments: Sequence[dict[str, Any]]
    ) -> str | None:
        """Only payments that failed, and that ReclaimRail knew, leave room for a letter."""
        if found == PAID:
            return "paid"
        if found != NOTHING_PAID or any(item.get("status") != "failed" for item in payments):
            return "payment_unclear"
        # Why a newer one failed is not judged here. It may need a wait of 24 hours.
        known_until = letter["checked_at"] - UNSEEN_SECONDS
        if any(int(item.get("created_at") or known_until) >= known_until for item in payments):
            return "new_try"
        return None

    def _why_not(self, db: sqlite3.Connection, letter: sqlite3.Row, now: float) -> str | None:
        """What the shop itself knows against writing now. None: nothing."""
        if letter["because"] is not None:
            return "paid"
        if letter["ended"] is not None or letter["closed"] is not None:
            return "order_over"
        if not self._can_change(letter):
            return "payment_unclear"
        if letter["no_messages"]:
            return "customer_stopped"
        if not letter["may_be_contacted"] or letter["contact_channel"] != "email":
            return "no_permission"
        if letter["last_sequence"] != letter["sequence"] or letter["pay_url"] is None:
            return "replaced"
        if db.execute(
            "SELECT 1 FROM reports WHERE order_id = ? AND path = '/merchant/customer-messages'"
            " AND (confirmed_with IS NULL OR confirmed_at >= ?)",
            (letter["id"], letter["checked_at"] - UNSEEN_SECONDS),
        ).fetchone():
            return "customer_wrote"
        if datetime.fromisoformat(letter["pay_until"]).timestamp() <= now:
            return "address_ended"
        # Hours, limits, approvals and a stop on another order are known only to ReclaimRail. Its
        # word about them is as good as its signature, and not longer.
        if now - letter["checked_at"] > SIGNATURE_LIFETIME_SECONDS:
            return "too_old"
        return None

    def _hand_over(
        self, letter: sqlite3.Row, until: Until | None, clock: Callable[[], float]
    ) -> bool:
        """Into the folder. There is no other way out: this shop cannot send an e-mail.

        False: there is no permission, or it was over. Nothing was touched."""
        assert self.config.test_inbox is not None
        content = letter_to_customer(letter, self.own_url, clock())
        # Looked at last. It ends before the last minutes of the address and before the hours do.
        if until is None or clock() > until.clock or time.monotonic() > until.steady:
            return False
        # "x": a letter that is there already is never written over.
        way = os.open(
            self.config.test_inbox / letter["file"], os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600
        )
        with os.fdopen(way, "wb") as file:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        return True

    @property
    def own_url(self) -> str:
        return self.config.own_url or f"http://127.0.0.1:{self.config.port}"

    def letters(self) -> list[sqlite3.Row]:
        with closing(self._connect()) as db:
            return db.execute(
                f"SELECT * FROM letters ORDER BY id DESC LIMIT {STAFF_LIST + 1}"
            ).fetchall()

    def letter_page(self, letter_id: int) -> bytes | None:
        """One letter as the customer would see it."""
        with closing(self._connect()) as db:
            found = db.execute("SELECT file FROM letters WHERE id = ?", (letter_id,)).fetchone()
        if found is None or self.config.test_inbox is None:
            return None
        try:
            content = (self.config.test_inbox / found["file"]).read_bytes()
        except OSError:
            return None
        body = email.message_from_bytes(content, policy=policy.default).get_body(("html",))
        return None if body is None else str(body.get_content()).encode()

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
            db.execute(
                "UPDATE orders SET confirming = ?, asks = 0, ask_at = 0 WHERE id = ?",
                (payment_id, order["id"]),
            )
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
        if event["account_id"] != self.config.account_id:
            return
        if event["event"] == "refund.failed":
            return self._refund_failed(event["payload"])
        if event["event"] not in ("payment.captured", "order.paid"):
            return
        payment = event["payload"]["payment"]["entity"]
        with self._write() as db:
            order = db.execute(
                "UPDATE orders SET confirming = ?, asks = 0, ask_at = 0"
                " WHERE razorpay_order_id = ? OR id ="
                " (SELECT order_id FROM replaced_orders WHERE razorpay_order_id = ?)"
                " RETURNING page_key",
                (str(payment["id"]), str(payment["order_id"]), str(payment["order_id"])),
            ).fetchone()
        if order is None or self.look_again(order["page_key"]):
            return
        current = self.order(order["page_key"])
        if current is None or (current["closed"] is not None and current["confirming"] is None):
            return  # A person closed this order and knew this payment.
        if current["needs_person"] is None:
            # Razorpay's own list does not show the payment yet. It shall send the event again.
            raise NotPossible("Razorpay does not show this payment as paid yet")

    def _refund_failed(self, payload: dict[str, Any]) -> None:
        """Money that we gave back is with us again. Only a person can say what follows."""
        refund, payment = payload["refund"]["entity"], payload["payment"]["entity"]
        if refund["payment_id"] != payment["id"]:
            return
        with self._write() as db:
            order = db.execute(
                "SELECT id FROM orders WHERE razorpay_order_id = :order OR id IN"
                " (SELECT order_id FROM replaced_orders WHERE razorpay_order_id = :order"
                # Paid through a link of ReclaimRail: another order at Razorpay, the same payment.
                " UNION SELECT order_id FROM fulfilments WHERE payment_id = :payment"
                " UNION SELECT order_id FROM messages"
                " WHERE json_extract(body, '$.payment_id') = :payment)",
                {"order": str(payment["order_id"]), "payment": str(payment["id"])},
            ).fetchone()
            if order is None:
                return
            new = db.execute(
                "INSERT INTO failed_refunds VALUES (?, ?) ON CONFLICT (refund_id) DO NOTHING",
                (str(refund["id"]), order["id"]),
            ).rowcount
            if new:
                self._warn(db, order["id"], "refund_failed")

    def look_again(self, page_key: str) -> bool:
        """Ask Razorpay about a payment that is said to exist. True: the order is paid."""
        order = self.order(page_key)
        if order is None:
            return False
        if order["because"] is not None or order["closed"] is not None:
            self._look_at_another_payment(order)
            return order["because"] is not None
        if order["needs_person"] != PAID_ELSEWHERE and (
            order["needs_person"] is not None
            or (order["confirming"] is None and (order["ended"] or not order["must_ask"]))
        ):
            return False
        answer = self._ask_razorpay(order)
        if order["must_ask"] and order["ended"] is None:
            with self._write() as db:
                db.execute(
                    "UPDATE orders SET must_ask = 0 WHERE id = ? AND ended IS NULL", (order["id"],)
                )
        return answer == PAID

    def _look_at_another_payment(self, order: sqlite3.Row) -> None:
        """The order is delivered or closed, and a payment for it is said to exist."""
        other = order["confirming"]
        if other is None:
            return
        with closing(self._connect()) as db:
            known = self._known_as_kept(db, order["closed"], other)
        if known or (known is None and other == order["paid_with"]):
            problem = None
        else:
            status = self._razorpay("GET", f"/v1/payments/{other}").get("status")
            if status in ("created", "authorized"):
                raise NotPossible("Razorpay does not show this payment as paid yet")
            # A refund that is only started does not count: the money is still with us.
            problem = self._paid_too_late(order) if status == "captured" else None
        with self._write() as db:
            if problem is not None:
                self._warn(db, order["id"], problem)
            db.execute(
                "UPDATE orders SET confirming = NULL WHERE id = ? AND confirming IS ?",
                (order["id"], other),
            )

    @staticmethod
    def _paid_too_late(order: sqlite3.Row) -> str:
        if order["because"] is not None:
            return "paid_twice"
        return "paid_after_closing" if order["ended"] is None else f"paid_and_{order['ended']}"

    @staticmethod
    def _known_as_kept(db: sqlite3.Connection, closed: int | None, payment_id: str) -> bool | None:
        """Did the person who closed the order know that we keep this payment? None: not seen."""
        if closed is None:
            return None
        found = db.execute("SELECT payments FROM settlements WHERE id = ?", (closed,)).fetchone()
        for payment in json.loads(found["payments"]):
            if payment["id"] == payment_id:
                return bool(payment["kept"])
        return None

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
        return self._judge(order, self._payments_seen(order))

    def _payments_seen(self, order: sqlite3.Row) -> list[tuple[dict[str, Any], bool]]:
        """Every payment, and whether it was for the present amount."""
        seen: list[tuple[dict[str, Any], bool]] = []
        for each in self._orders_of(order):
            found = self._razorpay("GET", f"/v1/orders/{each['razorpay_order_id']}/payments")
            fits = each["amount_minor"] == order["amount_minor"]
            seen += [(item, fits) for item in found.get("items") or []]
        return seen

    def _judge(self, order: sqlite3.Row, seen: list[tuple[dict[str, Any], bool]]) -> str:
        kept = [
            (item, fits)
            for item, fits in seen
            if item.get("status") == "captured" and not item.get("amount_refunded")
        ]
        # A payment of which only a part went back, or whose refund only began, is still a payment.
        several = sum(item.get("status") == "captured" for item, _ in seen) > 1
        if len(kept) == 1 and kept[0][1] and not several:
            with self._write() as db:
                now = db.execute(
                    "SELECT amount_minor FROM orders WHERE id = ?", (order["id"],)
                ).fetchone()
                if self._found_here(db, order["id"]):
                    return UNCLEAR
                # The amount can have changed while Razorpay was asked.
                if now["amount_minor"] == order["amount_minor"]:
                    done = self._fulfil(
                        db, order["id"], because="paid_in_the_shop", payment_id=kept[0][0]["id"]
                    )
                    if done:
                        # ReclaimRail knew a payment that this shop had not seen. This is it.
                        db.execute(
                            "DELETE FROM warnings WHERE order_id = ? AND reason = ?",
                            (order["id"], PAID_ELSEWHERE),
                        )
                    return PAID if done else UNCLEAR
            kept = [(kept[0][0], False)]
        problem = None
        if several:
            problem = "paid_twice"
        elif kept:
            problem = "paid_another_amount"
        elif any(item.get("status") in ("captured", "refunded") for item, _ in seen):
            # Paid, and at least a part was given back. A person looks before anybody pays again.
            problem = "payment_returned"
        if problem is not None:
            with self._write() as db:
                self._warn(db, order["id"], problem)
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
        order = db.execute(
            "SELECT orders.*, fulfilments.because FROM orders"
            " LEFT JOIN fulfilments ON fulfilments.order_id = orders.id WHERE orders.id = ?",
            (order_id,),
        ).fetchone()
        if order["closed"] is not None and order["because"] is None:
            # A person settled this order, perhaps by handing it over. Nothing leaves twice.
            if not Shop._known_as_kept(db, order["closed"], payment_id):
                Shop._warn(db, order_id, Shop._paid_too_late(order))
            return False
        ended = order["ended"]
        if ended is not None:
            Shop._warn(db, order_id, f"paid_and_{ended}")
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
            Shop._warn(db, order_id, "paid_twice")
            return False
        return True

    # --- The staff. Nothing here delivers, gives money back or asks a customer for money. ---

    def staff_lists(self) -> dict[str, list[sqlite3.Row]]:
        """Everything that waits for a person or for an answer. The oldest first."""
        questions = {
            "attention": "SELECT orders.*, fulfilments.because FROM orders"
            " LEFT JOIN fulfilments ON fulfilments.order_id = orders.id"
            " WHERE needs_person IS NOT NULL ORDER BY orders.id",
            "waiting": "SELECT * FROM orders WHERE needs_person IS NULL"
            f" AND (must_ask = 1 OR {OPEN_PAYMENT}) ORDER BY id",
            "reports": "SELECT * FROM reports WHERE confirmed_with IS NULL ORDER BY id",
            "orders": "SELECT id, razorpay_order_id, amount_minor, currency, last_answer"
            " FROM orders WHERE reported = 0 AND razorpay_order_id IS NOT NULL UNION ALL"
            " SELECT orders.id, old.razorpay_order_id, old.amount_minor, orders.currency,"
            " old.last_answer FROM replaced_orders AS old JOIN orders ON orders.id = old.order_id"
            " WHERE old.reported = 0 ORDER BY 1",
            # Heard and kept there, but it contradicts something that ReclaimRail knew before.
            "conflicts": "SELECT order_id, path FROM reports WHERE confirmed_with = 409"
            " UNION SELECT id, '/merchant/orders' FROM orders WHERE last_answer = 409"
            " UNION SELECT order_id, '/merchant/orders' FROM replaced_orders"
            " WHERE last_answer = 409 ORDER BY 1",
            "settled": "SELECT * FROM settlements ORDER BY id DESC",
            "letters": "SELECT * FROM letters WHERE state = 'unclear' ORDER BY id",
        }
        with closing(self._connect()) as db:
            return {
                name: db.execute(f"{question} LIMIT {STAFF_LIST + 1}").fetchall()
                for name, question in questions.items()
            }

    def order_number(self, order_id: int) -> sqlite3.Row | None:
        with closing(self._connect()) as db:
            found = db.execute("SELECT page_key FROM orders WHERE id = ?", (order_id,)).fetchone()
        return None if found is None else self.order(found["page_key"])

    def history(self, order: sqlite3.Row) -> tuple[list[dict[str, Any]], list[sqlite3.Row]]:
        """What ReclaimRail said about this order, and what the staff decided. Newest first."""
        with closing(self._connect()) as db:
            said = db.execute(
                "SELECT body, used FROM messages WHERE order_id = ? ORDER BY rowid DESC LIMIT 20",
                (order["id"],),
            ).fetchall()
            settled = db.execute(
                "SELECT * FROM settlements WHERE order_id = ? ORDER BY id DESC LIMIT 20",
                (order["id"],),
            ).fetchall()
        return [json.loads(item["body"]) | {"used": item["used"]} for item in said], settled

    def payments_of(self, order: sqlite3.Row) -> list[dict[str, Any]]:
        """What Razorpay shows now about every payment we know. It only reads.

        Money counts as given back only when Razorpay says that the refund is processed. One that
        was started or failed is still with us.
        """
        found: dict[str, dict[str, Any]] = {}
        for each in self._orders_of(order):
            answer = self._razorpay("GET", f"/v1/orders/{each['razorpay_order_id']}/payments")
            found |= {str(item["id"]): item for item in answer.get("items") or []}
        # A payment through a link of ReclaimRail belongs to another order. It told us the number.
        # Also a message that came late: it moves nothing, but its payment is a payment.
        with closing(self._connect()) as db:
            told = [
                row["payment_id"]
                for row in db.execute(
                    "SELECT DISTINCT json_extract(body, '$.payment_id') AS payment_id"
                    " FROM messages WHERE order_id = ?",
                    (order["id"],),
                )
            ]
        for name in (order["paid_with"], order["confirming"], *told):
            if name is not None and name not in found:
                found[name] = self._razorpay("GET", f"/v1/payments/{name}")
        payments = []
        for name, item in sorted(found.items()):
            taken = item.get("status") in ("captured", "refunded")
            refunds = (
                self._razorpay("GET", f"/v1/payments/{name}/refunds?count=100").get("items") or []
                if taken
                else []
            )
            back = {
                state: sum(int(r["amount"]) for r in refunds if r.get("status") == state)
                for state in ("processed", "pending", "failed")
            }
            payments.append(
                {
                    "id": name,
                    "status": str(item.get("status")),
                    "amount_minor": int(item["amount"]),
                    "returned_minor": back["processed"],
                    "started_minor": back["pending"],
                    "failed_minor": back["failed"],
                    "kept": taken and back["processed"] < int(item["amount"]),
                }
            )
        return payments

    @staticmethod
    def _facts(db: sqlite3.Connection, order_id: int) -> list[Any]:
        """Everything the shop itself knows about the order and a person may have decided on."""
        order = db.execute(
            "SELECT last_sequence, ended, closed, confirming, razorpay_order_id, amount_minor"
            " FROM orders WHERE id = ?",
            (order_id,),
        ).fetchone()
        return [
            [*order],
            *(
                [[*row] for row in db.execute(question, (order_id,))]
                for question in (
                    "SELECT source, reason FROM warnings WHERE order_id = ? ORDER BY 1 DESC, 2",
                    "SELECT refund_id FROM failed_refunds WHERE order_id = ? ORDER BY 1",
                    "SELECT payment_id FROM fulfilments WHERE order_id = ?",
                )
            ),
        ]

    def facts(self, order_id: int) -> list[Any]:
        with closing(self._connect()) as db:
            return self._facts(db, order_id)

    def warnings(self, order_id: int) -> list[sqlite3.Row]:
        with closing(self._connect()) as db:
            return db.execute(
                "SELECT source, reason FROM warnings WHERE order_id = ?"
                " ORDER BY source DESC, rowid",
                (order_id,),
            ).fetchall()

    @staticmethod
    def seen(facts: list[Any], payments: list[dict[str, Any]]) -> str:
        """Stands for everything a person saw. Another value means that something changed."""
        return hashlib.sha256(json.dumps([facts, payments], sort_keys=True).encode()).hexdigest()

    @staticmethod
    def why_not(order: sqlite3.Row, payments: list[dict[str, Any]], outcome: str) -> str | None:
        """Why this way to settle the order does not fit to what Razorpay shows. None: it fits."""
        states = {item["status"] for item in payments}
        if outcome not in OUTCOMES:
            return "This is no way to settle an order."
        if "authorized" in states or (outcome != BY_HAND and "created" in states):
            return "A payment is still on its way."
        if outcome == MONEY_RETURNED:
            if not any(item["returned_minor"] >= item["amount_minor"] for item in payments):
                return "Razorpay shows no payment that was given back in full."
            if sum(item["kept"] for item in payments) > (order["because"] is not None):
                return "Razorpay shows money that is still with us."
        if outcome == NO_PAYMENT:
            if order["because"] is not None:
                return "This order is delivered."
            if states & {"captured", "refunded"}:
                return "Razorpay shows a payment."
        return None

    def settle(self, order_id: int, *, outcome: str, note: str, decided_by: str, seen: str) -> None:
        """Keep what a person decided about exactly the facts that this person saw."""
        order, note = self.order_number(order_id), " ".join(note.split())
        if order is None or order["needs_person"] is None:
            raise NotSettled("This order does not wait for a person any more.")
        if not SHORTEST_NOTE <= len(note) <= LONGEST_NOTE:
            raise NotSettled("Please write in a few words what you did.")
        # First what is stored here. What comes in while Razorpay is asked then makes a difference.
        facts = self.facts(order_id)
        payments = self.payments_of(order)
        if not hmac.compare_digest(self.seen(facts, payments).encode(), seen.encode()):
            raise NotSettled("Something changed since you opened this page. Please look again.")
        if (problem := self.why_not(order, payments, outcome)) is not None:
            raise NotSettled(problem)
        # Without a delivery the purchase is over, and ReclaimRail has to hear it.
        ends = outcome != BY_HAND and order["because"] is None and order["ended"] is None
        with self._write() as db:
            if self._facts(db, order_id) != facts:
                raise NotSettled("Something changed in this moment. Please look again.")
            settlement = db.execute(
                "INSERT INTO settlements (order_id, problem, outcome, note, decided_by, payments,"
                " settled_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    order_id,
                    ", ".join(dict.fromkeys(reason for _, reason in facts[1])),
                    outcome,
                    note,
                    decided_by,
                    json.dumps(payments),
                    int(time.time()),
                ),
            ).lastrowid
            db.execute("DELETE FROM warnings WHERE order_id = ?", (order_id,))
            db.execute(
                "UPDATE orders SET confirming = NULL, must_ask = 0, pay_url = NULL,"
                " pay_until = NULL, closed = ?, ended = ? WHERE id = ?",
                (settlement, CANCELLED if ends else order["ended"], order_id),
            )
            if ends:
                self._write_status(db, order_id, CANCELLED)
        if ends:
            self.send_reports()

    def send_again(self, report_id: int) -> None:
        """Send one waiting report now. Confirmed ones stay as they are."""
        with closing(self._connect()) as db:
            report = db.execute(
                "SELECT * FROM reports WHERE id = ? AND confirmed_with IS NULL", (report_id,)
            ).fetchone()
        if report is not None:
            self._send(report, int(time.time()))

    def report_again(self, order_id: int) -> None:
        """Report the orders of one purchase now that ReclaimRail did not confirm yet."""
        with closing(self._connect()) as db:
            waiting = db.execute(
                "SELECT orders.id, orders.currency, razorpay_order_id, amount_minor FROM orders"
                " WHERE id = ? AND reported = 0 AND razorpay_order_id IS NOT NULL"
                " UNION ALL SELECT orders.id, orders.currency, old.razorpay_order_id,"
                " old.amount_minor FROM replaced_orders AS old JOIN orders"
                " ON orders.id = old.order_id WHERE orders.id = ? AND old.reported = 0",
                (order_id, order_id),
            ).fetchall()
        for order in waiting:
            self.report_order(order)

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
                # A repeat was checked anew by ReclaimRail. A letter that has its end keeps it:
                # ReclaimRail was told, and may already have given the customer a newer address.
                db.execute(
                    "UPDATE letters SET checked_at = MAX(checked_at, ?)"
                    " WHERE event_id = ? AND state = 'waiting'",
                    (min(int(stamp), int(now)), event),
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
                self._use(db, order, message, min(int(stamp), int(now)))
        return {"event_id": event}

    def _may_be_shown(self, message: dict[str, Any]) -> bool:
        """With a test inbox, only an address on the one known page, with a certain end."""
        if self.config.test_inbox is None:
            return True
        try:
            certain = datetime.fromisoformat(message["pay_until"]).tzinfo is not None
        except (TypeError, ValueError):
            certain = False
        known = re.escape(self.config.pay_page_url) + r"/r/[A-Za-z0-9_-]{43}"
        return certain and re.fullmatch(known, str(message["pay_url"])) is not None

    @staticmethod
    def _payment_is_known(db: sqlite3.Connection, order: sqlite3.Row) -> bool:
        """The shop delivered for a payment, or a person closed the order and saw one we keep.
        Then "paid without us" is no news. A second payment has its own reason."""
        if db.execute("SELECT 1 FROM fulfilments WHERE order_id = ?", (order["id"],)).fetchone():
            return True
        found = db.execute(
            "SELECT payments FROM settlements WHERE id = ?", (order["closed"],)
        ).fetchone()
        return found is not None and any(item["kept"] for item in json.loads(found["payments"]))

    def _use(
        self, db: sqlite3.Connection, order: sqlite3.Row, message: dict[str, Any], checked_at: int
    ) -> None:
        order_id = order["id"]
        if message["type"] == "recovery.intent":
            # An address for an order that is over or was replaced is never shown to anybody.
            why = None if self._may_be_shown(message) else "wrong_address"
            if order["ended"] is not None or order["closed"] is not None:
                why = "order_over"
            elif order["replaced"]:
                why = "replaced"
            else:
                db.execute(
                    "UPDATE orders SET pay_url = ?, pay_until = ? WHERE id = ?",
                    (
                        *((None,) * 2 if why else (message["pay_url"], message["pay_until"])),
                        order_id,
                    ),
                )
            # The page of the order shows it. A real shop also writes to its customer now, and this
            # one does with a test inbox: soon, and not before ReclaimRail has its answer.
            if self.config.test_inbox is not None:
                new = db.execute(
                    "INSERT INTO letters (event_id, order_id, sequence, checked_at, state,"
                    " reason, file, changed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        message["event_id"],
                        order_id,
                        message["sequence"],
                        checked_at,
                        "not_sent" if why else "waiting",
                        why,
                        f"{number_of(order)}-{secrets.token_hex(6)}.eml",
                        checked_at,
                    ),
                ).lastrowid
                if why:
                    assert new is not None
                    self._tell_outcome(db, new, "not_written", why)
            return
        if message["type"] != "purchase.result":
            return
        if message["result"] == "recovered":
            self._told(db, order_id, None)
            paid = message["payment_id"]
            if self._found_here(db, order_id):
                pass  # Only a person here can settle what this shop found itself.
            elif order["told_amount"] == order["amount_minor"]:
                self._fulfil(db, order_id, because=message["credit"], payment_id=paid)
            elif not self._known_as_kept(db, order["closed"], paid):
                # Paid on the old order, but the purchase costs something else now.
                db.execute("UPDATE orders SET pay_url = NULL WHERE id = ?", (order_id,))
                self._warn(db, order_id, "paid_another_amount")
            return
        # "stopped" never means paid, and it takes nothing back.
        # Two cases need a look before anybody pays again.
        elsewhere = message["reason"] == PAID_ELSEWHERE and not self._payment_is_known(db, order)
        unclear = message["result"] == "needs_attention" or elsewhere
        self._told(db, order_id, message["reason"] if unclear else None)
        if unclear or not order["replaced"]:  # Otherwise our own newer order goes on.
            db.execute(
                "UPDATE orders SET pay_url = NULL, pay_until = NULL WHERE id = ?", (order_id,)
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


def product_page(by_email: bool = False) -> bytes:
    way = "an e-mail" if by_email else "a message"
    offers = "".join(
        f"""<h2>{html.escape(name)}</h2><p>{CURRENCY} {price / 100:,.2f}</p>
<form method="post" action="/orders"><input type="hidden" name="product" value="{key}">
<p><label><input type="checkbox" name="contact" value="yes">
If my payment does not work, you may send me {way} about this order.</label></p>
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


@dataclass(frozen=True)
class Button:
    """One answer to a letter. A program that only opens the page presses nothing."""

    title: str
    text: str
    label: str
    # What is passed on as the words of the customer.
    words: str
    done: str
    then: str


BUTTONS = {
    ALREADY_PAID: Button(
        "Have you already paid?",
        "If you have paid, or if money has left your account, please tell us here and do not pay"
        " again. We will check it.",
        "Yes, I have already paid",
        "I have already paid for this order.",
        "Thank you, we are checking it",
        "Please do not pay again meanwhile. This page does not confirm a payment yet.",
    ),
    STOP: Button(
        "Stop messages about this payment?",
        "We will then not write to you about paying for this order any more. The order itself stays"
        " as it is.",
        "Stop these messages",
        "Please stop messaging me.",
        "We will not write to you about this again",
        "You get no more messages from us about paying for this order. The order itself stays as it"
        " is.",
    ),
}


def button_page(order: sqlite3.Row, name: str) -> bytes:
    button = BUTTONS[name]
    pressed = order["no_messages"] if name == STOP else order["said_paid"] == order["last_sequence"]
    facts = f"<p>Order {number_of(order)}, {html.escape(money(order))}</p>"
    back = f'<p><a href="/orders/{order["page_key"]}">See your order</a></p>'
    if pressed:
        return page(button.done, f"{facts}<p>{button.then}</p>{back}")
    return page(
        button.title,
        f"""{facts}<p>{button.text}</p>
<form method="post" action="/orders/{order["page_key"]}/{name}">
<p><button>{button.label}</button></p></form>
<p><small>Nothing happens until you press the button.</small></p>{back}""",
    )


def _until(pay_until: str) -> str:
    end = datetime.fromisoformat(pay_until).astimezone(INDIA)
    return f"{end.day} {end:%B %Y, %H:%M} India time (UTC+05:30)"


def letter_to_customer(order: sqlite3.Row, own_url: str, now: float) -> bytes:
    """One letter with only what the shop knows for certain: no reason, no guess, no number of ours.

    All words for the customer stand here. Another language, or a hint for a proven cause, would be
    another version of this function and changes nothing about when a letter may leave.
    """
    number, amount, until = number_of(order), money(order), _until(order["pay_until"])
    here = f"{own_url}/orders/{order['page_key']}"
    paid, stop, pay = f"{here}/{ALREADY_PAID}", f"{here}/{STOP}", str(order["pay_url"])
    subject = f"Your order {number} at {SHOP_NAME}: payment not confirmed yet"
    status = "So far we see no confirmed payment for this order."
    calm = "You do not have to do anything. We never take a payment by ourselves."
    care = (
        "We never ask for a card number, PIN or one-time password in a message. Nobody reads"
        " answers to this e-mail, so please use the links above."
    )
    test = "Test Mode: this is a test. No real money moves."
    text = f"""{SHOP_NAME}

Your order {number} is not confirmed as paid yet

{status}

Order:   {number}
Amount:  {amount}

YOU WANT TO FINISH THE ORDER
Complete your payment here:
{pay}
You can pay there until {until}.

YOU HAVE ALREADY PAID, OR MONEY HAS LEFT YOUR ACCOUNT
Please do not pay again. Tell us, and we will check it:
{paid}

YOU DO NOT WANT THESE MESSAGES
{stop}

{calm}

{care}

{test}
"""

    def e(words: str) -> str:
        return html.escape(words)

    small = "margin:0 0 12px;font-size:14px;color:#52606d"
    head = "margin:28px 0 8px;font-size:17px"
    link = "color:#1a5fb4;font-weight:600"
    page_of_letter = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(subject)}</title></head>
<body style="margin:0;padding:16px;background:#f3f5f7;color:#1c2733;\
font:16px/1.5 system-ui,-apple-system,'Segoe UI',Roboto,Arial,sans-serif">
<div style="max-width:520px;margin:0 auto;padding:24px;background:#fff;border-radius:12px">
<p style="margin:0 0 16px;font-weight:700">{e(SHOP_NAME)}</p>
<h1 style="margin:0 0 12px;font-size:22px;line-height:1.3">\
Your order {e(number)} is not confirmed as paid yet</h1>
<p style="margin:0 0 16px">{e(status)}</p>
<p style="margin:0 0 20px;padding:12px 16px;background:#f3f5f7;border-radius:8px">\
Order <strong>{e(number)}</strong><br>Amount <strong>{e(amount)}</strong></p>
<h2 style="{head}">You want to finish the order</h2>
<p style="margin:0 0 12px"><a href="{e(pay)}" style="display:block;padding:14px 20px;\
border-radius:8px;background:#1a5fb4;color:#fff;font-weight:600;text-align:center;\
text-decoration:none">Complete payment</a></p>
<p style="{small}">You can pay there until {e(until)}.
The button opens {e(urlsplit(pay).netloc)}.</p>
<h2 style="{head}">You have already paid, or money has left your account</h2>
<p style="margin:0 0 12px">Please do not pay again. \
<a href="{e(paid)}" style="{link}">Tell us that you have paid</a>, and we will check it.</p>
<h2 style="{head}">You do not want these messages</h2>
<p style="margin:0 0 24px">\
<a href="{e(stop)}" style="{link}">Stop messages about this payment</a></p>
<p style="margin:0 0 12px">{e(calm)}</p>
<p style="{small}">{e(care)}</p>
<p style="{small}">{e(test)}</p>
</div></body></html>
"""
    letter = EmailMessage(policy=policy.SMTP)
    letter["From"] = Address(SHOP_NAME, "orders", MAIL_DOMAIN)
    # The shop knows no address of its customers. All letters go to the one test inbox.
    letter["To"] = Address("Test inbox", "customer", MAIL_DOMAIN)
    letter["Subject"] = subject
    letter["Date"] = format_datetime(datetime.fromtimestamp(now, UTC))
    letter["Message-ID"] = make_msgid(domain=MAIL_DOMAIN)
    letter.set_content(text, cte="8bit")
    letter.add_alternative(page_of_letter, subtype="html", cte="8bit")
    return letter.as_bytes()


PAID_TWICE = {"paid_twice", "possible_double_payment"}


def order_page(order: sqlite3.Row, key_id: str) -> bytes:
    product = html.escape(PRODUCTS[order["product"]][0])
    facts = f"<p>Order {number_of(order)}: {product}, {html.escape(money(order))}</p>"
    write = _write_to_us(order)
    if order["because"] is not None:
        twice = "<p>We may have received a second payment. We are checking it.</p>"
        return page(
            "Thank you, your order is paid",
            facts
            + "<p>We are packing it now.</p>"
            + (twice if order["needs_person"] in PAID_TWICE else ""),
        )
    if order["razorpay_order_id"] is None:
        return page("This order was not started", facts + '<p><a href="/">Start again</a></p>')
    if order["needs_person"] is not None:
        return page(
            "We are checking this order",
            facts + "<p>There may already be a payment. Please do not pay again.</p>" + write,
        )
    if order["closed"] is not None:
        return page(
            "This order is closed",
            facts
            + "<p>We have looked after it. Please do not pay for it any more. If something is not"
            " right, please write to us.</p>" + write + '<p><a href="/">Start a new order</a></p>',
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
    if order["must_ask"]:
        return page(
            "We are checking whether this order is paid",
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


# What happened, and what a person may want to do about it. Money moves only at Razorpay.
PROBLEMS = {
    "paid_and_cancelled": (
        "Paid, but the order was cancelled",
        "Nothing was delivered. Give the money back in the Razorpay Dashboard.",
    ),
    "paid_and_expired": (
        "Paid, but the order had expired",
        "Nothing was delivered. Give the money back, or agree with the customer on a new order.",
    ),
    "paid_another_amount": (
        "Paid, but not the present price",
        "Nothing was delivered. Ask the customer, then give the money back or hand over yourself.",
    ),
    "paid_twice": (
        "Two payments for one order",
        "Give one of them back in the Razorpay Dashboard. Check first which one we keep.",
    ),
    "payment_returned": (
        "A payment was given back, at least in part",
        "Check whether all of it went back, and whether the order still counts.",
    ),
    "refund_failed": (
        "A refund failed. The money is with us again",
        "Give it back once more, or ask Razorpay why it failed.",
    ),
    "paid_after_closing": (
        "Paid after a person had closed the order",
        "Nothing was delivered by itself. Give the money back, or hand over yourself.",
    ),
    "possible_double_payment": (
        "ReclaimRail sees two payments",
        "Compare both. One may stand on a separate payment link that this page does not know.",
    ),
    "conflicting_evidence": (
        "The records of Razorpay do not agree",
        "Look at the payment in the Razorpay Dashboard before you do anything.",
    ),
    "dispute": ("The customer disputed a payment", "Answer the dispute in the Razorpay Dashboard."),
    "purchase_ended": (
        "ReclaimRail saw money for an order that is over",
        "Look for the payment and give it back. It may stand on a separate payment link.",
    ),
    "amount_changed": (
        "ReclaimRail saw money for the old price",
        "Ask the customer, then give the money back or hand over yourself.",
    ),
    PAID_ELSEWHERE: (
        "ReclaimRail saw a payment that this shop has not seen",
        "Open the page of the customer once: then the shop asks Razorpay by itself.",
    ),
    "other": ("ReclaimRail asks for a person", "Look at the case in ReclaimRail."),
}
OUTCOMES = {
    MONEY_RETURNED: "The money went back. Razorpay is asked whether that is true.",
    NO_PAYMENT: "Nobody paid. The order is over. The customer can start a new one.",
    BY_HAND: "I settled it in another way, for example I handed it over. The shop does nothing.",
}
SAID = {
    "/merchant/orders": "a new order",
    "/merchant/purchase-status": "the order is over or costs something else",
    "/merchant/customer-messages": "a message of the customer",
    OUTCOME: "what became of a letter",
}


def _when(moment: int) -> str:
    return datetime.fromtimestamp(moment, UTC).strftime("%d %B %Y, %H:%M UTC")


def _answered(status: int | None) -> str:
    return "no answer" if status is None else f"answer {status}"


def _staff_form(address: str, token: str, label: str, inside: str = "") -> str:
    return (
        f'<form method="post" action="/staff/{address}">'
        f'<input type="hidden" name="token" value="{token}">{inside}'
        f'<p><button class="quiet">{label}</button></p></form>'
    )


def _staff_list(title: str, rows: list[sqlite3.Row], show: Callable[[sqlite3.Row], str]) -> str:
    if not rows:
        return f"<h2>{title}</h2><p>None.</p>"
    more = f"<p>Only the first {STAFF_LIST} are shown.</p>" if len(rows) > STAFF_LIST else ""
    items = "".join(f"<li>{show(row)}</li>" for row in rows[:STAFF_LIST])
    return f"<h2>{title}</h2><ul>{items}</ul>{more}"


def staff_page(shop: Shop, token: str) -> bytes:
    lists = shop.staff_lists()

    def attention(row: sqlite3.Row) -> str:
        reasons = dict.fromkeys(item["reason"] for item in shop.warnings(row["id"]))
        words = ". ".join(PROBLEMS.get(reason, PROBLEMS["other"])[0] for reason in reasons)
        state = "delivered" if row["because"] else row["ended"] or "not delivered"
        return (
            f'<a href="/staff/orders/{row["id"]}">{number_of(row)}</a>, '
            f"{html.escape(money(row))}, {state}: <strong>{html.escape(words)}</strong>"
        )

    def waiting(row: sqlite3.Row) -> str:
        why = "somebody paid, or says so"
        if row["ended"] and row["must_ask"] and row["said_paid"] is None:
            why = "it was cancelled while Razorpay was silent"
        return f"{number_of(row)}: {why}. The shop asks Razorpay by itself."

    def report(row: sqlite3.Row) -> str:
        what = SAID.get(row["path"], "something")
        if row["path"] == "/merchant/purchase-status":
            what = {
                CANCELLED: "it was cancelled",
                EXPIRED: "it expired",
                "amount_changed": "it costs something else",
            }.get(json.loads(row["body"])["status"], what)
        return (
            f"{number_of(row['order_id'])}: {what}. Tries: {row['tries']},"
            f" {_answered(row['last_answer'])}. Again at {_when(row['next_try_at'])}."
            + _staff_form(f"reports/{row['id']}/send", token, "Send the same report now")
        )

    def order(row: sqlite3.Row) -> str:
        return (
            f"{number_of(row)}: a new order, {html.escape(money(row))},"
            f" {_answered(row['last_answer'])}."
            + _staff_form(f"orders/{row['id']}/report", token, "Report it now")
        )

    def settled(row: sqlite3.Row) -> str:
        return (
            f'<a href="/staff/orders/{row["order_id"]}">{number_of(row["order_id"])}</a>,'
            f" {_when(row['settled_at'])}, {html.escape(row['decided_by'])}:"
            f" {html.escape(row['note'])}"
        )

    inbox = '<p><a href="/staff/inbox">Test inbox: letters to customers</a></p>'
    unsure = "<p>Until ReclaimRail confirms these, it may still act on what it knew before.</p>"
    return page(
        "For the staff",
        "<p>Nothing on this page delivers, gives money back or writes to a customer.</p>"
        + (inbox if shop.config.test_inbox is not None else "")
        + _staff_list("Needs a person", lists["attention"], attention)
        + _staff_list("Waits for Razorpay", lists["waiting"], waiting)
        + _staff_list("Not confirmed by ReclaimRail", lists["reports"], report)
        + _staff_list("Orders it does not know", lists["orders"], order)
        + (unsure if lists["reports"] or lists["orders"] else "")
        + _staff_list(
            "Reports that contradict what ReclaimRail knew",
            lists["conflicts"],
            lambda row: f"{number_of(row['order_id'])}: {SAID.get(row['path'], 'something')}",
        )
        + (
            _staff_list("Letters that may have arrived or not", lists["letters"], _letter_line)
            + "<p>These are not sent again. Look into the test inbox.</p>"
            if lists["letters"]
            else ""
        )
        + _staff_list("Settled", lists["settled"], settled),
    )


def _letter_line(row: sqlite3.Row) -> str:
    state = {
        "waiting": "waits",
        "sent": "in the test inbox",
        "unclear": "nobody knows whether it arrived. It is not sent again",
    }.get(row["state"]) or f"not written: {NOT_WRITTEN[row['reason']]}"
    look = f' <a href="/staff/inbox/{row["id"]}">Read it</a>' if row["state"] == "sent" else ""
    return f"{number_of(row['order_id'])}, {_when(row['changed_at'])}: {state}.{look}"


def inbox_page(shop: Shop) -> bytes:
    return page(
        "Test inbox",
        '<p><a href="/staff">All orders</a></p><p>What customers would have received. It lies in a'
        " folder on this computer. Nothing was sent to anybody.</p>"
        + _staff_list("Letters", shop.letters(), _letter_line),
    )


def staff_order_page(
    shop: Shop, order: sqlite3.Row, token: str, problem: str | None = None
) -> tuple[int, bytes]:
    """One order with what Razorpay shows now. The form names exactly these facts."""
    # In this order: what comes in meanwhile makes the form outdated, and is not overlooked.
    facts, warnings = shop.facts(order["id"]), shop.warnings(order["id"])
    try:
        payments: list[dict[str, Any]] | None = shop.payments_of(order)
    except NotPossible:
        payments = None
    said, settled = shop.history(order)
    state = "delivered" if order["because"] else order["ended"] or "not delivered"
    content = f'<p><a href="/staff">All orders</a></p><p>{html.escape(money(order))}, {state}.</p>'
    if problem is not None:
        content += f'<p role="alert"><strong>{html.escape(problem)}</strong></p>'
    for reason in dict.fromkeys(item["reason"] for item in warnings):
        words, advice = PROBLEMS.get(reason, PROBLEMS["other"])
        content += f"<h2>{html.escape(words)}</h2><p>{html.escape(advice)}</p>"
    content += "<h2>Payments at Razorpay now</h2>"
    if payments is None:
        content += "<p>Razorpay does not answer. Please try again later.</p>"
    elif not payments:
        content += "<p>None that we know.</p>"
    else:
        content += "<ul>"
        for item in payments:
            parts = [html.escape(item["status"]), f"{item['amount_minor'] / 100:,.2f}"]
            for name, word in (
                ("returned_minor", "given back"),
                ("started_minor", "refund started, still with us"),
                ("failed_minor", "refund failed, still with us"),
            ):
                if item[name]:
                    parts.append(f"{word}: {item[name] / 100:,.2f}")
            content += f"<li>{html.escape(item['id'])}: {', '.join(parts)}</li>"
        content += "</ul>"
    if any(item["source"] == "reclaimrail" for item in warnings):
        content += (
            "<p>ReclaimRail asks for a person here. It may know a payment that is not in this list,"
            " for example on a link of its own. Look at the case there first.</p>"
        )
    if warnings and payments is not None:
        choices = ""
        for name, words in OUTCOMES.items():
            against = shop.why_not(order, payments, name)
            choices += (
                f'<p><label><input type="radio" name="outcome" value="{name}" required'
                f"{' disabled' if against else ''}> {html.escape(words)}"
                f"{f' <small>Not now: {html.escape(against)}</small>' if against else ''}"
                "</label></p>"
            )
        choices += (
            f'<input type="hidden" name="seen" value="{shop.seen(facts, payments)}">'
            f'<p><label>What did you do?<br><textarea name="note" rows="3" required'
            f' minlength="{SHORTEST_NOTE}" maxlength="{LONGEST_NOTE}"></textarea></label></p>'
        )
        content += "<h2>Settle it</h2>" + _staff_form(
            f"orders/{order['id']}/settle", token, "Keep this decision", choices
        )
    if settled:
        content += "<h2>Decided before</h2><ul>"
        for item in settled:
            content += (
                f"<li>{_when(item['settled_at'])}, {html.escape(item['decided_by'])}:"
                f" {html.escape(item['note'])}</li>"
            )
        content += "</ul>"
    if said:
        content += "<h2>What ReclaimRail said</h2><ul>"
        for message in said:
            words = message.get("result") or "the customer may finish the order"
            why = message.get("reason") or message.get("credit") or ""
            old = "" if message["used"] else " (came late, not used)"
            content += (
                f"<li>{message['sequence']}: {html.escape(str(words))}"
                f" {html.escape(str(why))}{old}</li>"
            )
        content += "</ul>"
    return 200 if problem is None else 409, page(f"Order {number_of(order)}", content)


# A staff page runs no script, stands in no frame and sends its forms only to this shop.
STAFF_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self';"
    " frame-ancestors 'none'; base-uri 'none'",
}


class Handler(BaseHTTPRequestHandler):
    shop: Shop
    timeout = 20

    def log_message(self, format: str, *args: Any) -> None:
        """No access log: the addresses of orders are secrets of the customers."""

    def _answer(
        self,
        status: int,
        body: bytes,
        kind: str = "text/html; charset=utf-8",
        more: Mapping[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        for name, value in {
            "Content-Type": kind,
            "Content-Length": str(len(body)),
            "Cache-Control": "no-store",
            "Referrer-Policy": "strict-origin",
            "X-Content-Type-Options": "nosniff",
            **(more or {}),
        }.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def _see(self, page_key: str) -> None:
        self._go(f"/orders/{page_key}")

    def _go(self, address: str) -> None:
        self.send_response(303)
        self.send_header("Location", address)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _problem(self, status: int, text: str) -> None:
        self._answer(status, page("Sorry", f"<p>{html.escape(text)}</p>"))

    def _body(self) -> bytes | None:
        length = self.headers.get("Content-Length") or ""
        if not re.fullmatch(r"[0-9]{1,9}", length) or int(length) > MAXIMUM_BODY:
            return None
        return self.rfile.read(int(length))

    # --- The staff. ---

    def _person(self) -> str | None:
        """The name of the person who signed in. The answer is given already when it is None."""
        password = self.shop.config.staff_password
        if not password:
            self._problem(404, "This page does not exist.")
            return None
        try:
            kind, _, sent = (self.headers.get("Authorization") or "").partition(" ")
            name, _, given = base64.b64decode(sent, validate=True).decode().partition(":")
        except (binascii.Error, UnicodeDecodeError):
            kind = name = given = ""
        right = hmac.compare_digest(given.encode(), password.encode())
        name = name.strip()
        if kind.lower() == "basic" and right and name.isprintable() and 0 < len(name) <= 60:
            return name
        if given:
            time.sleep(WRONG_PASSWORD_SECONDS)
        self._answer(
            401,
            page("Sign in", "<p>Use your own name and the password of the staff.</p>"),
            more=STAFF_HEADERS | {"WWW-Authenticate": 'Basic realm="Staff", charset="UTF-8"'},
        )
        return None

    def _token(self, name: str) -> str:
        """Another website can make the browser send the password, but it cannot know this."""
        return hmac.new(
            self.shop.config.staff_password.encode(), f"staff-form.v1.{name}".encode(), "sha256"
        ).hexdigest()

    def _staff_get(self, path: str) -> None:
        name = self._person()
        if name is None:
            return
        if path == "/staff":
            return self._answer(200, staff_page(self.shop, self._token(name)), more=STAFF_HEADERS)
        if self.shop.config.test_inbox is not None:
            if path == "/staff/inbox":
                return self._answer(200, inbox_page(self.shop), more=STAFF_HEADERS)
            if match := re.fullmatch(r"/staff/inbox/([0-9]{1,15})", path):
                shown = self.shop.letter_page(int(match[1]))
                if shown is None:
                    return self._problem(404, "This letter does not exist.")
                return self._answer(200, shown, more=STAFF_HEADERS)
        match = re.fullmatch(r"/staff/orders/([0-9]{1,15})", path)
        order = self.shop.order_number(int(match[1])) if match else None
        if order is None:
            return self._problem(404, "This page does not exist.")
        status, body = staff_order_page(self.shop, order, self._token(name))
        return self._answer(status, body, more=STAFF_HEADERS)

    def _staff_post(self, path: str, form: dict[str, str]) -> None:
        name = self._person()
        if name is None:
            return
        if not hmac.compare_digest(self._token(name).encode(), form.get("token", "").encode()):
            return self._problem(403, "Please open the page again and repeat this.")
        if match := re.fullmatch(r"/staff/reports/([0-9]{1,15})/send", path):
            self.shop.send_again(int(match[1]))
            return self._go("/staff")
        match = re.fullmatch(r"/staff/orders/([0-9]{1,15})/(report|settle)", path)
        order = self.shop.order_number(int(match[1])) if match else None
        if match is None or order is None:
            return self._problem(404, "This page does not exist.")
        if match[2] == "report":
            self.shop.report_again(order["id"])
            return self._go("/staff")
        try:
            self.shop.settle(
                order["id"],
                outcome=form.get("outcome", ""),
                note=form.get("note", ""),
                decided_by=name,
                seen=form.get("seen", ""),
            )
        except NotSettled as problem:
            current = self.shop.order_number(order["id"]) or order
            status, body = staff_order_page(self.shop, current, self._token(name), str(problem))
            return self._answer(status, body, more=STAFF_HEADERS)
        return self._go("/staff")

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        if path == "/staff" or path.startswith("/staff/"):
            return self._staff_get(path)
        if path == "/":
            return self._answer(200, product_page(self.shop.config.test_inbox is not None))
        if path == "/health":
            return self._answer(200, b'{"status": "ok"}', "application/json")
        match = re.fullmatch(r"/orders/([A-Za-z0-9_-]{32})(?:/(stop|already-paid))?", path)
        order = self.shop.order(match[1]) if match else None
        if match is None or order is None:
            return self._problem(404, "This page does not exist.")
        if match[2] is not None and not (match[2] == ALREADY_PAID and order["because"]):
            # Only a look. A program that checks the links of a letter changes nothing.
            return self._answer(200, button_page(order, match[2]), more=STAFF_HEADERS)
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
            if path.startswith("/staff/"):
                return self._staff_post(path, form)
            if path == "/orders":
                order = self.shop.buy(
                    may_be_contacted=form.get("contact") == "yes",
                    product=form.get("product", "shirt"),
                )
                return self._see(order["page_key"])
            match = re.fullmatch(
                r"/orders/([A-Za-z0-9_-]{32})/(paid|cancel|again|message|stop|already-paid)", path
            )
            if match and self.shop.order(match[1]) is not None:
                key, action = match.groups()
                if action == "paid":
                    paid = self.shop.paid_in_checkout(
                        key, form.get("payment_id", ""), form.get("signature", "")
                    )
                    return self._answer(
                        200, json.dumps({"paid": paid}).encode(), "application/json"
                    )
                if action in BUTTONS:
                    self.shop.customer_presses(key, action)
                    return self._go(f"/orders/{key}/{action}")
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
                shop.ask_about_waiting_payments,
                shop.report_waiting_orders,
                shop.send_reports,
                shop.write_to_customers,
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
