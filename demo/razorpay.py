"""The simulated Razorpay of the demo. It moves no money and is not Razorpay.

It is the stand-in of the tests, with three things beside it: it remembers everything across a
restart, it knows Payment Links, and it sends the signed notices itself.

Usage: python -m demo.razorpay PORT [HOST]
"""

import json
import os
import sys
import time
from pathlib import Path
from typing import Any
from urllib.request import ProxyHandler, Request, build_opener
from uuid import uuid4

from tests.simulated_razorpay import FAILED, Razorpay

LINKS = "/v1/payment_links"
WRONG = {"code": "BAD_REQUEST_ERROR"}
Answer = tuple[int, Any]


class PersistentRazorpay(Razorpay):
    def __init__(self, kept: Path, *, webhook: str, account_id: str, secret: str) -> None:
        super().__init__()
        self.kept, self.webhook = kept, webhook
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
        if path.startswith(LINKS):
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
            payment |= {"method": sent.get("method", payment["method"])}
            payment |= sent.get("reason", {}) if status == "failed" else dict.fromkeys(FAILED)
            # Nobody pays before the order exists.
            order = self.orders[payment["order_id"]]
            order["created_at"] = min(order["created_at"], int(time.time()) - age - 1)
            headers, body = self.notice(payment, status, self.account_id, self.secret, age=age)
        request = Request(self.webhook, data=body, headers=headers)  # noqa: S310
        for _ in range(int(sent.get("tell", 1))):
            with build_opener(ProxyHandler({})).open(request, timeout=10) as heard:
                if heard.status not in {200, 202}:
                    return 502, {"error": WRONG | {"description": "the notice was not taken"}}
        return 200, payment | {"signature": answered["signature"]}


def main() -> None:
    razorpay = PersistentRazorpay(
        Path(os.environ["DEMO_RAZORPAY_FILE"]),
        webhook=os.environ["DEMO_WEBHOOK_URL"],
        account_id=os.environ["RECLAIMRAIL_RAZORPAY_ACCOUNT_ID"],
        secret=os.environ["RECLAIMRAIL_RAZORPAY_WEBHOOK_SECRET"],
    )
    port, host = int(sys.argv[1]), (sys.argv[2:] or ["127.0.0.1"])[0]
    print(f"SIMULATED Razorpay on http://{host}:{port}", flush=True)
    razorpay.serve(port, host).serve_forever()


if __name__ == "__main__":
    main()
