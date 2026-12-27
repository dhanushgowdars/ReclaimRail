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
from datetime import datetime
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

RAZORPAY = "https://api.razorpay.com"
CHECKOUT_SCRIPT = "https://checkout.razorpay.com/v1/checkout.js"
SHOP_NAME = "Sample Shop"
PRODUCT, PRICE_MINOR, CURRENCY = "Cotton shirt", 49_900, "INR"
MAXIMUM_BODY = 64 * 1024
NO_ANSWER = "The payment provider cannot be reached. Please try again."
SIGNATURE_LIFETIME_SECONDS = 300
REPORT_PAUSE_SECONDS = 15
NO_CONNECTION = (OSError, HTTPException)
# ReclaimRail saw a payment that did not come through its own address.
PAID_ELSEWHERE = "paid_without_us"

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

    def __post_init__(self) -> None:
        if not self.key_id.startswith("rzp_test_"):
            raise ValueError("The sample shop starts only with a Razorpay Test Mode key")
        if len(self.shared_secret) < 32:
            raise ValueError("The secret shared with ReclaimRail needs at least 32 characters")
        if not self.account_id.startswith("acc_") or not self.key_secret:
            raise ValueError("The Razorpay account or its key secret is missing")
        if self.webhook_secret and len(self.webhook_secret) < 16:
            raise ValueError("The secret of the Razorpay webhook needs at least 16 characters")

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
        request = Request(
            f"{self.config.reclaimrail_url}/merchant/orders",
            data=body,
            headers=self.signed(body, time.time()),
        )
        try:
            with _opener.open(request, timeout=5) as response:
                done = response.status in (200, 202)
        except HTTPError as error:
            # 409: it was reported with other content. A person looks at it there.
            done = error.code == 409
        except NO_CONNECTION:
            done = False
        with self._write() as db:
            db.execute(
                "UPDATE orders SET reported = ?, report_tries = report_tries + 1 WHERE id = ?",
                (done, order["id"]),
            )
        return done

    def report_waiting_orders(self) -> None:
        with closing(self._connect()) as db:
            waiting = db.execute(
                "SELECT * FROM orders WHERE reported = 0 AND razorpay_order_id IS NOT NULL"
                # An order that is refused each time goes to the end and holds back no other.
                " ORDER BY report_tries, id LIMIT 20"
            ).fetchall()
        for order in waiting:
            if not self.report_order(order):
                return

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

    def buy(self, *, may_be_contacted: bool) -> sqlite3.Row:
        page_key = secrets.token_urlsafe(24)
        with self._write() as db:
            number = number_of(
                db.execute(
                    "INSERT INTO orders (page_key, amount_minor, currency, may_be_contacted)"
                    " VALUES (?, ?, ?, ?)",
                    (page_key, PRICE_MINOR, CURRENCY, may_be_contacted),
                ).lastrowid
                or 0
            )
        notes = {"purchase_id": number}
        if may_be_contacted:
            # Section 26: this customer agreed to be contacted about this purchase.
            notes["recovery_contact"] = "sms"
        created = self._razorpay(
            "POST",
            "/v1/orders",
            {"amount": PRICE_MINOR, "currency": CURRENCY, "receipt": number, "notes": notes},
        )
        if created.get("amount") != PRICE_MINOR or not isinstance(created.get("id"), str):
            raise NotPossible("The payment provider gave an unusable answer. Please try again.")
        with self._write() as db:
            db.execute(
                "UPDATE orders SET razorpay_order_id = ? WHERE page_key = ?",
                (created["id"], page_key),
            )
        order = self.order(page_key)
        assert order is not None
        # Selling never waits for ReclaimRail. A report that failed is repeated in the background.
        self.report_order(order)
        return order

    def paid_in_checkout(self, page_key: str, payment_id: str, signature: str) -> bool:
        """The browser says "paid". It counts only when signed, and when Razorpay says it too."""
        order = self.order(page_key)
        if order is None or order["razorpay_order_id"] is None:
            return False
        expected = hmac.new(
            self.config.key_secret.encode(),
            f"{order['razorpay_order_id']}|{payment_id}".encode(),
            hashlib.sha256,
        ).hexdigest()
        if not hmac.compare_digest(expected.encode(), signature.encode()):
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
                "UPDATE orders SET confirming = ? WHERE razorpay_order_id = ? RETURNING page_key",
                (str(payment["id"]), str(payment["order_id"])),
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
        if order is None or order["because"] is not None:
            return order is not None
        if order["needs_person"] != PAID_ELSEWHERE and (
            order["needs_person"] is not None or order["confirming"] is None
        ):
            return False
        found = self._razorpay("GET", f"/v1/orders/{order['razorpay_order_id']}/payments")
        for payment in found.get("items") or []:
            if payment.get("status") == "captured" and not payment.get("amount_refunded"):
                with self._write() as db:
                    self._fulfil(
                        db, order["id"], because="paid_in_the_shop", payment_id=payment["id"]
                    )
                return True
        if any(item.get("status") in ("captured", "refunded") for item in found.get("items") or []):
            # Paid, and at least a part was given back. A person looks before anybody pays again.
            with self._write() as db:
                db.execute(
                    "UPDATE orders SET needs_person = 'payment_returned' "
                    "WHERE id = ? AND needs_person IS NULL",
                    (order["id"],),
                )
        return False

    @staticmethod
    def _fulfil(db: sqlite3.Connection, order_id: int, *, because: str, payment_id: str) -> None:
        db.execute(
            "INSERT INTO fulfilments VALUES (?, ?, ?, ?) ON CONFLICT (order_id) DO NOTHING",
            (order_id, because, payment_id, int(time.time())),
        )
        db.execute("UPDATE orders SET pay_url = NULL, pay_until = NULL WHERE id = ?", (order_id,))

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
                "SELECT * FROM orders WHERE razorpay_order_id = ?", (message["order_id"],)
            ).fetchone()
            ours = order is not None and (
                message["purchase_number"],
                message["amount_minor"],
                message["currency"],
            ) == (number_of(order), order["amount_minor"], order["currency"])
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
                self._use(db, order["id"], message)
        return {"event_id": event}

    def _use(self, db: sqlite3.Connection, order_id: int, message: dict[str, Any]) -> None:
        if message["type"] == "recovery.intent":
            # A real shop now writes to its customer. This one shows the address on its own page.
            db.execute(
                "UPDATE orders SET pay_url = ?, pay_until = ? WHERE id = ?",
                (message["pay_url"], message["pay_until"], order_id),
            )
            return
        if message["type"] != "purchase.result":
            return
        db.execute("UPDATE orders SET pay_url = NULL, pay_until = NULL WHERE id = ?", (order_id,))
        if message["result"] == "recovered":
            self._fulfil(db, order_id, because=message["credit"], payment_id=message["payment_id"])
        # "stopped" never means paid, and it takes nothing back.
        # Two cases need a look before anybody pays again.
        unclear = message["result"] == "needs_attention" or message["reason"] == PAID_ELSEWHERE
        reason = message["reason"] if unclear else None
        db.execute("UPDATE orders SET needs_person = ? WHERE id = ?", (reason, order_id))


# --- Pages. ---------------------------------------------------------------------------------------


def page(title: str, content: str) -> bytes:
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex"><title>{html.escape(title)}</title>
<style>body{{font:17px/1.5 system-ui;max-width:34rem;margin:3rem auto;padding:0 1rem;color:#1c2733}}
button,.button{{display:inline-block;padding:.7rem 1.2rem;border:0;border-radius:.5rem;
background:#1a5fb4;color:#fff;font:inherit;font-weight:600;text-decoration:none;cursor:pointer}}
small{{color:#52606d}}</style></head><body><h1>{html.escape(title)}</h1>{content}
<p><small>{SHOP_NAME}, a sample. Test Mode: no real money moves, nothing is delivered.</small></p>
</body></html>""".encode()


def money(order: sqlite3.Row) -> str:
    return f"{order['currency']} {order['amount_minor'] / 100:,.2f}"


def product_page() -> bytes:
    return page(
        PRODUCT,
        f"""<p>{CURRENCY} {PRICE_MINOR / 100:,.2f}</p><form method="post" action="/orders">
<p><label><input type="checkbox" name="contact" value="yes">
If my payment does not work, you may send me a message about this order.</label></p>
<button>Buy</button></form>""",
    )


def order_page(order: sqlite3.Row, key_id: str) -> bytes:
    facts = f"<p>Order {number_of(order)}: {html.escape(PRODUCT)}, {html.escape(money(order))}</p>"
    if order["because"] is not None:
        return page("Thank you, your order is paid", facts + "<p>We are packing it now.</p>")
    if order["razorpay_order_id"] is None:
        return page("This order was not started", facts + '<p><a href="/">Start again</a></p>')
    if order["needs_person"] is not None:
        return page(
            "We are checking this order",
            facts + "<p>There may already be a payment. Please do not pay again.</p>",
        )
    if order["confirming"] is not None:
        return page(
            "Your payment is being confirmed",
            facts + "<p>Please do not pay again. Load this page again in a few minutes.</p>",
        )
    if order["pay_url"] is not None:
        # We know of no payment. That is not the same as "there is none".
        unknown = "<p>If you have already paid, please do not pay again.</p>"
        if datetime.fromisoformat(order["pay_until"]).timestamp() <= time.time():
            return page(
                "This order is not confirmed as paid",
                f"{facts}{unknown}<p>If you have not paid, please write to us.</p>",
            )
        return page(
            "This order is not confirmed as paid yet",
            f"""{facts}{unknown}<p>If you have not paid, you can finish this order here:</p>
<p><a class="button" rel="noreferrer"
 href="{html.escape(order["pay_url"])}">Complete payment</a></p>""",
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
}}}}).open();</script>""",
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
                order = self.shop.buy(may_be_contacted=form.get("contact") == "yes")
                self.send_response(303)
                self.send_header("Location", f"/orders/{order['page_key']}")
                self.send_header("Content-Length", "0")
                return self.end_headers()
            match = re.fullmatch(r"/orders/([A-Za-z0-9_-]{32})/paid", path)
            if match:
                paid = self.shop.paid_in_checkout(
                    match[1], form.get("payment_id", ""), form.get("signature", "")
                )
                return self._answer(200, json.dumps({"paid": paid}).encode(), "application/json")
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
            try:
                shop.report_waiting_orders()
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
