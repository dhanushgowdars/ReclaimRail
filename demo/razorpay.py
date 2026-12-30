"""The simulated Razorpay of the demo. It moves no money and is not Razorpay.

It is the stand-in of the tests, with three things beside it: it remembers everything across a
restart, it knows Payment Links, and it sends the signed notices itself.

For the rehearsal of a Test Mode run it can also pay a link and give money back. **What it answers
there is made up where Razorpay documents nothing**: which names the payment of a link carries, and
when the returned total of a payment changes. It proves nothing about the real Razorpay.

Usage: python -m demo.razorpay PORT [HOST]
"""

import json
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener
from uuid import uuid4

from tests.simulated_razorpay import FAILED, Razorpay, signed

LINKS = "/v1/payment_links"
WRONG = {"code": "BAD_REQUEST_ERROR"}
Answer = tuple[int, Any]
Notice = tuple[dict[str, str], bytes]
# What the second webhook, the one of the shop itself, is told (apps/sample-shop/README.md).
FOR_THE_SHOP = {"payment.captured", "order.paid", "refund.failed"}


class PersistentRazorpay(Razorpay):
    def __init__(
        self,
        kept: Path,
        *,
        webhook: str,
        account_id: str,
        secret: str,
        shop: tuple[str, str] | None = None,
    ) -> None:
        """``shop``: address and secret of the second webhook. Without it there is only one."""
        super().__init__()
        self.kept, self.webhook, self.shop = kept, webhook, shop
        self.account_id, self.secret = account_id, secret
        self.links: dict[str, dict[str, Any]] = {}
        if kept.exists():
            for name, value in json.loads(kept.read_text(encoding="utf-8")).items():
                setattr(self, name, value)

    def keep(self) -> None:
        """The whole file or nothing, also when the power goes."""
        names = ("orders", "payments", "refunds", "links", "asked")
        new = self.kept.with_suffix(".new")
        with new.open("w", encoding="utf-8") as file:
            json.dump({name: getattr(self, name) for name in names}, file)
            file.flush()
            os.fsync(file.fileno())
        new.replace(self.kept)

    def answer(self, method: str, path: str, sent: Any) -> Answer:
        if (method, path) == ("GET", "/simulate/state"):
            with self.lock:
                return 200, {"links": self.links, "asked": self.asked}
        if (method, path) == ("GET", "/simulate/health"):
            return 200, {"simulated": True}
        if path == "/simulate/links/pay":
            found = self._link_paid(str(sent["link_id"]))
        elif path == "/simulate/refunds":
            found = self._refunded(sent)
        elif path.startswith(LINKS):
            with self.lock:
                self.asked.append(f"{method} {path}")
                found = self._link(method, path.removeprefix(LINKS).strip("/"), sent)
        else:
            found = super().answer(method, path, sent)
        if method == "GET":
            # Reading is no money request, and the product looks again and again.
            with self.lock:
                self.asked = [each for each in self.asked if not each.startswith("GET ")]
            return found
        if path == "/simulate/payments":
            found = self._told(sent, found[1])
        with self.lock:
            self.keep()
        return found

    def _link(self, method: str, rest: str, sent: Any) -> Answer:
        name, _, action = rest.partition("/")
        link = self.links.get(name)
        if not name:
            same = [
                each
                for each in self.links.values()
                if each["reference_id"] == sent.get("reference_id")
            ]
            if method == "GET":
                return 200, {"payment_links": same}
            if same:
                return 400, {"error": WRONG | {"description": "reference_id already exists"}}
            name = f"plink_{uuid4().hex[:20]}"
            link = self.links[name] = {
                "id": name,
                "entity": "payment_link",
                "status": "created",
                "amount": sent["amount"],
                "amount_paid": 0,
                "currency": sent["currency"],
                "reference_id": sent["reference_id"],
                "description": sent.get("description"),
                "expire_by": sent.get("expire_by"),
                "notes": sent.get("notes") or {},
                "short_url": f"https://simulated.example/{name}",
                "payments": None,
                "updated_at": int(time.time()),
            }
            return 200, link
        if link is None:
            return 404, {"error": WRONG | {"description": "unknown"}}
        if method == "GET" and not action:
            return 200, link
        if link["status"] != "created":
            return 400, {"error": WRONG | {"description": f"the link is {link['status']}"}}
        if action == "cancel":
            link |= {"status": "cancelled", "updated_at": int(time.time())}
            return 200, link
        if action.startswith("notify_by/"):
            # Nobody gets it. There is no phone and no mailbox behind this.
            return 200, {"success": True}
        return 404, {"error": WRONG | {"description": "unknown"}}

    def _told(self, sent: dict[str, Any], answered: dict[str, Any]) -> Answer:
        """The customer tried to pay. Now Razorpay tells it to the product, `tell` times."""
        age, status = int(sent.get("age", 0)), str(sent["status"])
        with self.lock:
            payment = self.payments[answered["id"]]
            payment |= {name: sent.get(name, payment[name]) for name in ("method", "contact")}
            payment |= sent.get("reason", {}) if status == "failed" else dict.fromkeys(FAILED)
            # Nobody pays before the order exists.
            order = self.orders[payment["order_id"]]
            order["created_at"] = min(order["created_at"], int(time.time()) - age - 1)
            headers, body = self.notice(payment, status, self.account_id, self.secret, age=age)
        for _ in range(int(sent.get("tell", 1))):
            if not self._send(headers, body):
                return 502, {"error": WRONG | {"description": "the notice was not taken"}}
        self._tell_the_shop(
            f"payment.{status}",
            lambda secret: self.notice(payment, status, self.account_id, secret, age=age),
        )
        return 200, payment | {"signature": answered["signature"]}

    def _send(self, headers: dict[str, str], body: bytes, address: str | None = None) -> bool:
        request = Request(address or self.webhook, data=body, headers=headers)  # noqa: S310
        try:
            with build_opener(ProxyHandler({})).open(request, timeout=10) as heard:
                return heard.status in {200, 202}
        except HTTPError:
            return False

    def _tell_the_shop(self, event: str, made: Callable[[str], Notice]) -> None:
        """A shop may answer "not now". Razorpay would send it again; here it is asked once."""
        if self.shop is not None and event in FOR_THE_SHOP:
            address, secret = self.shop
            self._send(*made(secret), address)

    def _tell(self, kind: str, status: str, entity: dict[str, Any], **beside: Any) -> Answer | None:
        def made(secret: str) -> Notice:
            return signed(kind, status, entity, self.account_id, secret, **beside)

        if not self._send(*made(self.secret)):
            return 502, {"error": WRONG | {"description": "the notice was not taken"}}
        self._tell_the_shop(f"{kind}.{status}", made)
        return None

    def _link_paid(self, name: str) -> Answer:
        """The customer pays the link. Its payment names an order that nobody else knows."""
        with self.lock:
            link = self.links.get(name)
            if link is None or link["status"] != "created":
                return 400, {"error": WRONG | {"description": "the link is not open"}}
            order = self.create_order(
                {"amount": link["amount"], "currency": link["currency"], "receipt": None}
            )
            payment = self.pay(order["id"], "captured", method="netbanking")
            link |= {
                "status": "paid",
                "amount_paid": link["amount"],
                "order_id": order["id"],
                "updated_at": int(time.time()),
                "payments": [{"payment_id": payment["id"], "status": "captured"}],
            }
        return (
            self._tell("payment", "captured", payment)
            or self._tell("payment_link", "paid", link, payment=payment, order=order)
            or (200, payment)
        )

    def _refunded(self, sent: dict[str, Any]) -> Answer:
        """The shop gives money back in the Dashboard. ``status``: created, processed or failed.

        Made up: the total on the payment rises when the refund is made and falls when it fails.
        """
        status = str(sent["status"])
        with self.lock:
            payment = self.payments[sent["payment_id"]]
            name = sent.get("refund_id") or f"rfnd_{uuid4().hex[:20]}"
            refund = self.refunds.setdefault(
                name,
                {
                    "id": name,
                    "entity": "refund",
                    "amount": int(sent["amount"]),
                    "currency": payment["currency"],
                    "payment_id": payment["id"],
                    "created_at": int(time.time()),
                },
            )
            refund["status"] = "pending" if status == "created" else status
            returned = sum(
                each["amount"]
                for each in self.refunds.values()
                if each["payment_id"] == payment["id"] and each["status"] != "failed"
            )
            whole = returned == payment["amount"]
            payment |= {
                "amount_refunded": returned,
                "refund_status": ("full" if whole else "partial") if returned else None,
                "status": "refunded" if whole else "captured",
            }
        return self._tell("refund", status, refund, payment=payment) or (200, refund)


def main() -> None:
    shop = os.environ.get("DEMO_SHOP_WEBHOOK_URL")
    razorpay = PersistentRazorpay(
        Path(os.environ["DEMO_RAZORPAY_FILE"]),
        webhook=os.environ["DEMO_WEBHOOK_URL"],
        account_id=os.environ["RECLAIMRAIL_RAZORPAY_ACCOUNT_ID"],
        secret=os.environ["RECLAIMRAIL_RAZORPAY_WEBHOOK_SECRET"],
        shop=(shop, os.environ["SAMPLE_SHOP_RAZORPAY_WEBHOOK_SECRET"]) if shop else None,
    )
    port, host = int(sys.argv[1]), (sys.argv[2:] or ["127.0.0.1"])[0]
    print(f"SIMULATED Razorpay on http://{host}:{port}", flush=True)
    razorpay.serve(port, host).serve_forever()


if __name__ == "__main__":
    main()
