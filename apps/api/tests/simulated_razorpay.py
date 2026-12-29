"""A stand-in for Razorpay, for tests only. It answers on this computer and moves no money.

Orders, payments and notices have the form Razorpay documents. `POST /simulate/...` plays the part
of the customer and is no part of Razorpay.
"""

import hashlib
import hmac
import json
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qsl, urlsplit
from uuid import uuid4

KEY_ID, KEY_SECRET = "rzp_test_Simulated", "simulated-key-secret"  # noqa: S105
FAILED = {
    "error_code": "BAD_REQUEST_ERROR",
    "error_description": "Payment failed",
    "error_source": "customer",
    "error_step": "payment_authentication",
    "error_reason": "incorrect_pin",
}


def signature_of(order_id: str, payment_id: str) -> str:
    return hmac.new(
        KEY_SECRET.encode(), f"{order_id}|{payment_id}".encode(), hashlib.sha256
    ).hexdigest()


def signed(
    kind: str,
    status: str,
    entity: dict[str, Any],
    account_id: str,
    secret: str,
    *,
    age: int = 0,
    **beside: dict[str, Any],
) -> tuple[dict[str, str], bytes]:
    """One event with its headers. ``beside``: what else it is about."""
    body = json.dumps(
        {
            "entity": "event",
            "account_id": account_id,
            "event": f"{kind}.{status}",
            "contains": [kind, *beside],
            "payload": {name: {"entity": item} for name, item in {kind: entity, **beside}.items()},
            "created_at": int(time.time()) - age,
        }
    ).encode()
    return {
        "Content-Type": "application/json",
        "X-Razorpay-Event-Id": f"evt_{uuid4().hex}",
        "X-Razorpay-Signature": hmac.new(secret.encode(), body, hashlib.sha256).hexdigest(),
    }, body


@dataclass
class Razorpay:
    orders: dict[str, dict[str, Any]] = field(default_factory=dict)
    payments: dict[str, dict[str, Any]] = field(default_factory=dict)
    refunds: dict[str, dict[str, Any]] = field(default_factory=dict)
    # Every question, so that a test can count them.
    asked: list[str] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def create_order(self, sent: dict[str, Any], *, age: int = 0) -> dict[str, Any]:
        order = {
            "id": sent.get("id") or f"order_{uuid4().hex[:20]}",
            "entity": "order",
            "amount": sent["amount"],
            "amount_paid": 0,
            "amount_due": sent["amount"],
            "currency": sent["currency"],
            "receipt": sent["receipt"],
            "status": "created",
            "attempts": 0,
            "notes": sent.get("notes") or [],
            "created_at": int(time.time()) - age,
        }
        self.orders[order["id"]] = order
        return order

    def pay(
        self,
        order_id: str,
        status: str,
        *,
        age: int = 0,
        payment_id: str | None = None,
        **paid_with: Any,
    ) -> dict[str, Any]:
        """The customer tries to pay. "authorized" can become "captured" later."""
        order = self.orders[order_id]
        payment = self.payments.get(payment_id or "") or {
            "id": payment_id or f"pay_{uuid4().hex[:20]}",
            "entity": "payment",
            "amount": order["amount"],
            "currency": order["currency"],
            "order_id": order_id,
            "method": "upi",
            "amount_refunded": 0,
            "email": None,
            "contact": "+919999999999",
            "notes": [],
            "created_at": int(time.time()) - age,
            **paid_with,
        }
        self.payments[payment["id"]] = payment
        payment |= {"status": status, "captured": status == "captured"}
        if status == "failed":
            payment |= FAILED
        order["attempts"] += 1
        if status == "captured":
            order |= {"status": "paid", "amount_paid": order["amount"], "amount_due": 0}
        elif order["status"] == "created":
            order["status"] = "attempted"
        return payment

    def refund(self, payment_id: str) -> dict[str, Any]:
        """The shop gives everything back."""
        payment = self.payments[payment_id]
        payment |= {"status": "refunded", "amount_refunded": payment["amount"]}
        return payment

    @staticmethod
    def notice(
        payment: dict[str, Any], status: str, account_id: str, secret: str, *, age: int = 0
    ) -> tuple[dict[str, str], bytes]:
        """The signed notice about a payment, as Razorpay sends it to a webhook."""
        entity = payment | {"status": status, "captured": status == "captured"}
        return signed("payment", status, entity, account_id, secret, age=age)

    def refund_notice(
        self, payment_id: str, status: str, account_id: str, secret: str, *, refund_id: str
    ) -> tuple[dict[str, str], bytes]:
        """The signed notice about one refund of everything. How Razorpay shows the payment after a
        refund failed is not documented. Here it stands there as paid again."""
        payment = self.payments[payment_id]
        back = status == "processed"
        payment |= {
            "status": "refunded" if back else "captured",
            "amount_refunded": payment["amount"] if back else 0,
        }
        refund = {
            "id": refund_id,
            "entity": "refund",
            "amount": payment["amount"],
            "currency": payment["currency"],
            "payment_id": payment_id,
            "status": status,
            "created_at": int(time.time()) - 60,
        }
        self.refunds[refund_id] = refund
        return signed("refund", status, refund, account_id, secret, payment=payment)

    @staticmethod
    def downtime_notice(
        status: str, account_id: str, secret: str, *, begun: int, **changes: Any
    ) -> tuple[dict[str, str], bytes]:
        """The signed notice about an outage. In Razorpay's Test Mode it says nothing about a real
        bank, and here it is made up as well."""
        now = int(time.time())
        entity = {
            "id": "down_Simulated1",
            "entity": "payment.downtime",
            "method": "netbanking",
            "begin": begun,
            "end": now if status == "resolved" else None,
            "status": status,
            "scheduled": False,
            "severity": "high",
            "instrument": {"bank": "HDFC"},
            "created_at": begun,
            "updated_at": now,
        } | changes
        return signed("payment.downtime", status, entity, account_id, secret)

    def answer(self, method: str, path: str, sent: Any) -> tuple[int, Any]:
        with self.lock:
            if path.startswith("/simulate/"):
                if path == "/simulate/orders":
                    return 200, self.create_order(sent, age=sent.get("age", 0))
                payment = self.pay(
                    sent["order_id"],
                    sent["status"],
                    age=sent.get("age", 0),
                    payment_id=sent.get("payment_id"),
                )
                return 200, payment | {"signature": signature_of(sent["order_id"], payment["id"])}
            self.asked.append(f"{method} {path}")
            if (method, path) == ("POST", "/v1/orders"):
                return 200, self.create_order(sent)
            if method == "GET":
                if match := re.fullmatch(r"/v1/orders/(\w+)(/payments)?", path):
                    order = self.orders.get(match[1])
                    if order is not None and match[2] is None:
                        return 200, order
                    if order is not None:
                        items = [p for p in self.payments.values() if p["order_id"] == match[1]]
                        return 200, {"entity": "collection", "count": len(items), "items": items}
                if (match := re.fullmatch(r"/v1/payments/(\w+)", path)) and (
                    payment := self.payments.get(match[1])
                ):
                    return 200, payment
                if match := re.fullmatch(r"/v1/payments/(\w+)/refunds", path):
                    items = [r for r in self.refunds.values() if r["payment_id"] == match[1]]
                    return 200, {"entity": "collection", "count": len(items), "items": items}
            return 404, {"error": {"code": "BAD_REQUEST_ERROR", "description": "unknown"}}

    def serve(self, port: int = 0, host: str = "127.0.0.1") -> ThreadingHTTPServer:
        razorpay = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                pass

            def reply(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                asked = urlsplit(self.path)
                sent = (
                    json.loads(self.rfile.read(length)) if length else dict(parse_qsl(asked.query))
                )
                status, found = razorpay.answer(self.command, asked.path, sent)
                body = json.dumps(found).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST = reply

        return ThreadingHTTPServer((host, port), Handler)


if __name__ == "__main__":
    Razorpay().serve(int(sys.argv[1])).serve_forever()
