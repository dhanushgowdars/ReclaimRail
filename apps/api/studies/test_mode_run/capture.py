"""The only public door of a run. It keeps a redacted copy and passes the original on unchanged.

The tunnel leads to this door, and the door to two fixed addresses on this computer: the webhook
entry of the product and that of the sample shop. Everything else is refused.

1. The signature is checked over the exact bytes that came. Without a right one nothing goes on.
2. **The same bytes** with the same signature go on. The product and the shop check them again.
   The product keeps the original in its own database. This tool never writes it anywhere.
3. A redacted copy is written, and beside it what step 1 and 2 gave. The copy has no signature.
"""

import json
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from app.integrations.razorpay.webhooks import MAX_WEBHOOK_BODY_BYTES, verify_webhook_signature
from studies.test_mode_run import redaction
from studies.test_mode_run.store import Store

PORT = 8002
PRODUCT, SHOP = "/webhooks/razorpay", "/razorpay/events"
PASSED_ON = ("Content-Type", "User-Agent", "X-Razorpay-Signature", "X-Razorpay-Event-Id")


@dataclass(frozen=True)
class Way:
    who: str
    target: str
    secret: str = field(repr=False)


def ways(product_secret: str, shop_secret: str) -> dict[str, Way]:
    return {
        PRODUCT: Way("product", "127.0.0.1:8001", product_secret),
        SHOP: Way("shop", "127.0.0.1:8100", shop_secret),
    }


def pass_on(way: Way, path: str, headers: Mapping[str, str], body: bytes) -> int:
    """The original, byte for byte. 502 when nobody answers: then Razorpay sends it again."""
    connection = HTTPConnection(way.target, timeout=30)
    try:
        connection.request("POST", path, body=body, headers=dict(headers))
        answer = connection.getresponse()
        answer.read()
        return answer.status
    except (OSError, HTTPException):
        return 502
    finally:
        connection.close()


def names_in(raw: Mapping[str, Any]) -> dict[str, str]:
    """The labels of everything this event is about, in a fixed order."""
    payload = raw.get("payload")
    found = {}
    for kind in ("payment", "order", "payment_link", "refund"):
        wrapper = payload.get(kind) if isinstance(payload, Mapping) else None
        inside = wrapper.get("entity") if isinstance(wrapper, Mapping) else None
        if isinstance(inside, Mapping):
            found[kind] = inside.get("id")
            if kind == "payment":
                found["order"] = inside.get("order_id")
    return {kind: name for kind, name in found.items() if isinstance(name, str)}


class Door:
    def __init__(self, store: Store, ways: Mapping[str, Way], account_id: str) -> None:
        self.store, self.ways, self.account_id = store, ways, account_id

    def take(self, path: str, headers: Mapping[str, str], body: bytes) -> tuple[int, str]:
        """The status for Razorpay, and one line for the person at the screen."""
        way = self.ways[path]
        signature = headers.get("X-Razorpay-Signature") or ""
        if not signature.isascii() or not verify_webhook_signature(body, signature, way.secret):
            # Whoever sent this, it is not proven to be Razorpay. So nothing of it is copied.
            self.store.add("refused", to=way.who, why="no right signature", bytes=len(body))
            return 401, f"REFUSED for the {way.who}: no right signature. Is the secret the same?"
        status = pass_on(way, path, headers, body)
        try:
            return status, self._keep(way, headers, body, status)
        except Exception as error:  # noqa: BLE001 - a copy must never cost us the event itself
            return status, f"NOT KEPT ({type(error).__name__}), but passed on: {status}"

    def _keep(self, way: Way, headers: Mapping[str, str], body: bytes, status: int) -> str:
        raw = json.loads(body)
        labels = {kind: self.store.label(name) for kind, name in names_in(raw).items()}
        copy = redaction.event(raw, self.store.label_of_text)
        ours = raw.get("account_id") == self.account_id
        self.store.add(
            "event",
            to=way.who,
            original={
                "signature": "right, checked over the exact bytes before anything was removed",
                "bytes": len(body),
                "passed_on": "unchanged",
                "answer": status,
                "account_is_ours": ours,
            },
            labels=labels,
            event_id_seen=headers.get("X-Razorpay-Event-Id") is not None,
            redacted_copy=copy,
        )
        payment = copy["payload"].get("payment") or {}
        more = [f"{kind} {label}" for kind, label in labels.items() if label]
        if isinstance(payment.get("amount"), int):
            more.append(f"Rs {payment['amount'] / 100:,.2f}")
        if str(payment.get("description")).startswith("#L"):
            more.append(f"its text names link {payment['description'][1:]}")
        if payment.get("error_reason"):
            more.append(f"reason {payment['error_reason']}, source {payment.get('error_source')}")
        if isinstance(payment.get("amount_refunded"), int) and "refund" in copy["payload"]:
            more.append(f"returned in all Rs {payment['amount_refunded'] / 100:,.2f}")
        if not ours:
            more.append("ANOTHER ACCOUNT than in your settings")
        return f"{copy['event']} for the {way.who}: {', '.join(more)}. It answered {status}"


def serve(door: Door, port: int = PORT) -> ThreadingHTTPServer:
    printing = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            pass

        def reply(self, status: int) -> None:
            self.send_response_only(status)
            self.send_header("Content-Length", "0")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True

        def do_POST(self) -> None:
            length = self.headers.get("Content-Length") or ""
            if self.path not in door.ways:
                return self.reply(404)
            if not length.isdecimal():
                return self.reply(411)
            if int(length) > MAX_WEBHOOK_BODY_BYTES:
                return self.reply(413)
            # A tunnel may write the names of headers in small letters.
            headers = {name: self.headers[name] for name in PASSED_ON if name in self.headers}
            status, said = door.take(self.path, headers, self.rfile.read(int(length)))
            with printing:
                print(f"{door.store.kind} | {self.log_date_time_string()[12:]} {said}", flush=True)
            return self.reply(status)

        def do_GET(self) -> None:
            self.reply(404)

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)
