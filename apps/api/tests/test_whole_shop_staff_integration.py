"""Lost answers, a restart and a failed refund, with the real shop and all processes (EFF-09).

It adds to the eight situations of `test_shop_acceptance_integration.py` what goes wrong between
the shop and ReclaimRail, and what the staff then sees. Razorpay is a stand-in on this computer.
"""

import json
import os
import re
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import httpx2
import pytest

from tests.simulated_razorpay import KEY_ID, KEY_SECRET
from tests.test_shop_acceptance_integration import (
    ASKS,
    SETTINGS,
    Bought,
    World,
    own_database,
    sql,
)
from tests.test_whole_way_integration import (
    ACCOUNT,
    SHARED,
    WEBHOOK_SECRET,
    wait_for,
    whole_product,
)

PASSWORD = "the-staff-of-this-shop"
STATUS = "/merchant/purchase-status"
ORDERS = "/merchant/orders"


@dataclass
class Line:
    """The way from the shop to ReclaimRail. It can lose answers after the request arrived."""

    entry: str
    loses: set[str] = field(default_factory=set)
    seen: list[tuple[str, bytes, int, str]] = field(default_factory=list)

    def serve(self) -> ThreadingHTTPServer:
        line = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                pass

            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers["Content-Length"]))
                answer = httpx2.post(
                    f"{line.entry}{self.path}",
                    headers=dict(self.headers.items()),
                    content=body,
                    trust_env=False,
                )
                signature = next(
                    value for name, value in self.headers.items() if name.endswith("Signature")
                )
                line.seen.append((self.path, body, answer.status_code, signature))
                if self.path in line.loses:
                    self.connection.close()
                    return
                self.send_response(answer.status_code)
                self.send_header("Content-Length", str(len(answer.content)))
                self.end_headers()
                self.wfile.write(answer.content)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server

    def about(self, path: str, order_id: str) -> list[tuple[bytes, int, str]]:
        return [
            (body, status, signature)
            for seen, body, status, signature in self.seen
            if seen == path and order_id.encode() in body
        ]


@dataclass
class Shop:
    world: World
    line: Line
    start: str
    environment: dict[str, str]

    def restart(self) -> None:
        """As when the power goes, and the shop comes back with the same database."""
        processes = self.world.all.processes
        processes.kill("shop")
        before, processes.environment = processes.environment, self.environment
        try:
            processes.run("shop", "-I", "-c", self.start)
        finally:
            processes.environment = before

        def up() -> bool:
            try:
                return self.world.all.shop.get("/health").status_code == 200
            except httpx2.TransportError:
                return False

        wait_for("the shop", up)

    def staff(self, path: str = "") -> str:
        answer = self.world.all.shop.get(f"/staff{path}", auth=("asha", PASSWORD))
        assert answer.status_code == 200, answer.text
        return answer.text

    def press(self, path: str) -> None:
        token = re.findall(r'name="token" value="(\w+)"', self.staff())[0]
        form = {"token": token}
        answer = self.world.all.shop.post(f"/staff/{path}", data=form, auth=("asha", PASSWORD))
        assert answer.status_code == 303, answer.text


@pytest.fixture(scope="module")
def shop(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Shop]:
    with (
        own_database() as copy,
        whole_product(copy, tmp_path_factory.mktemp("staff"), **SETTINGS) as everything,
    ):
        line = Line(everything.url("webhook"))
        server = line.serve()
        give_refunds(everything.razorpay)
        found = Shop(
            World(everything, copy.url),
            line,
            str(everything.processes.started["shop"].args[-1]),  # type: ignore[index]
            {
                "PATH": os.environ["PATH"],
                "NO_PROXY": "127.0.0.1",
                "SAMPLE_SHOP_DATABASE": str(everything.shop_database),
                "SAMPLE_SHOP_RAZORPAY_ACCOUNT_ID": ACCOUNT,
                "SAMPLE_SHOP_RAZORPAY_KEY_ID": KEY_ID,
                "SAMPLE_SHOP_RAZORPAY_KEY_SECRET": KEY_SECRET,
                "SAMPLE_SHOP_SHARED_SECRET": SHARED,
                "SAMPLE_SHOP_STAFF_PASSWORD": PASSWORD,
                "SAMPLE_SHOP_RECLAIMRAIL_URL": f"http://127.0.0.1:{server.server_address[1]}",
                "SAMPLE_SHOP_PORT": str(everything.gate.shop_port),
            },
        )
        found.restart()
        yield found
        server.shutdown()
        server.server_close()


def give_refunds(razorpay: Any) -> None:
    """The stand-in has no list of refunds of a payment, and the page of the staff asks for it."""
    whole, razorpay.given_back = razorpay.answer, {}

    def answer(method: str, path: str, sent: Any) -> tuple[int, Any]:
        if match := re.fullmatch(r"/v1/payments/(\w+)/refunds", path):
            items = [item for item in razorpay.given_back.values() if item["of"] == match[1]]
            return 200, {"entity": "collection", "count": len(items), "items": items}
        found: tuple[int, Any] = whole(method, path, sent)
        return found

    razorpay.answer = answer


def refund(world: World, payment: dict[str, Any], status: str, name: str) -> None:
    razorpay: Any = world.all.razorpay
    sent = razorpay.refund_notice(payment["id"], status, ACCOUNT, WEBHOOK_SECRET, refund_id=name)
    razorpay.given_back[name] = {"of": payment["id"], "amount": payment["amount"], "status": status}
    assert world.all.notify(sent) in {200, 202}


def test_a_lost_answer_is_repeated_with_the_same_bytes_and_counts_once(shop: Shop) -> None:
    world, line = shop.world, shop.line
    line.loses = {ORDERS}
    page = world.all.shop.post("/orders", data={"contact": "yes"}).headers["Location"]
    row = world.all.shop_rows("orders")[-1]
    order_id = row["razorpay_order_id"]
    customer = Bought(world, page, row["id"], order_id)
    assert row["reported"] == 0 and 'id="pay"' in customer.text, "the shop sells all the same"
    assert "Report it now" in shop.staff() and "no answer" in shop.staff()
    line.loses = set()
    shop.press(f"orders/{customer.number}/report")
    assert customer.row["reported"] == 1 and "Report it now" not in shop.staff()
    reports = line.about(ORDERS, order_id)
    assert len({body for body, _, _ in reports}) == 1
    assert (reports[0][1], reports[-1][1]) == (202, 200), "new once, then known already"
    known = sql(
        world.database,
        "SELECT id FROM merchant_order_registrations WHERE provider_order_id = :order_id",
        order_id=order_id,
    )
    assert len(known) == 1

    # The customer cancels, the answer is lost, and the shop stops in the middle of it.
    line.loses = {STATUS}
    time.sleep(1.1)  # A new second, so a repeated report has a new time and signature.
    assert customer.press("cancel").status_code == 303
    (waiting,) = world.all.shop_rows("reports")
    assert waiting["confirmed_with"] is None and "it was cancelled" in shop.staff()
    shop.restart()
    assert "it was cancelled" in shop.staff()
    line.loses = set()
    time.sleep(1.1)
    if world.all.shop_rows("reports")[0]["confirmed_with"] is None:
        shop.press(f"reports/{waiting['id']}/send")
    (confirmed,) = world.all.shop_rows("reports")
    assert (confirmed["confirmed_with"], confirmed["body"]) == (200, waiting["body"])
    sent = line.about(STATUS, "")
    assert {body.decode() for body, _, _ in sent} == {waiting["body"]}
    assert sent[0][1] == 202 and {status for _, status, _ in sent[1:]} == {200}
    assert sent[0][2] != sent[-1][2], "only the time and its signature are new"
    purchase = json.loads(waiting["body"])["purchase_number"]
    found = sql(
        world.database,
        "SELECT status FROM purchase_status_reports WHERE purchase_number = :purchase",
        purchase=purchase,
    )
    assert len(found) == 1


def test_a_refund_that_fails_brings_the_warning_back_and_delivers_nothing(shop: Shop) -> None:
    world = shop.world
    # Two Razorpay orders of one purchase, and the customer pays on the second one.
    customer = world.bought_and_failed()
    wait_for("the address", lambda: ASKS in customer.text)
    assert customer.press("again").status_code == 303
    second_order = customer.row["razorpay_order_id"]
    assert second_order != customer.order_id
    wait_for("the second report", lambda: customer.row["reported"] == 1)
    first = customer.pays("captured", order_id=second_order)
    assert customer.comes_back_from_checkout(first) and customer.delivered == [first["id"]]

    def results() -> list[dict[str, Any]]:
        said = [json.loads(row["body"]) for row in world.all.shop_rows("messages")]
        mine = [item for item in said if item["purchase_number"] == f"A-{1000 + customer.number}"]
        return [item for item in mine if item["type"] == "purchase.result"]

    # The customer still had the other window open and paid there too.
    second = customer.pays("captured")
    wait_for("the warning", lambda: customer.row["needs_person"] == "possible_double_payment", 90)
    page = shop.staff(f"/orders/{customer.number}")
    assert first["id"] in page and second["id"] in page

    time.sleep(1.1)
    refund(world, second, "processed", "rfnd_staff")
    # ReclaimRail now says "paid without us". The shop has delivered for that payment already.
    wait_for("the warning is gone", lambda: customer.row["needs_person"] is None, 90)
    assert results()[-1]["reason"] == "paid_without_us"
    time.sleep(1.1)
    refund(world, second, "failed", "rfnd_staff")
    wait_for("the warning is back", lambda: customer.row["needs_person"] is not None, 90)
    assert customer.row["needs_person"] == "possible_double_payment"
    page = shop.staff(f"/orders/{customer.number}")
    assert "refund failed, still with us" in page

    # Three results and more, each with a higher number, and one delivery.
    told = [(item["sequence"], item["result"]) for item in results()]
    assert [number for number, _ in told] == sorted({number for number, _ in told})
    assert [result for _, result in told][-1] == "needs_attention"
    # A restart forgets nothing of it.
    shop.restart()
    assert customer.row["needs_person"] == "possible_double_payment"
    assert customer.delivered == [first["id"]]
