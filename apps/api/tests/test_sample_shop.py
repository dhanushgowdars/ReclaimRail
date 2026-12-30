"""The sample shop does what the contract asks of every shop (sections 26, 27 and 36).

Our own message code signs what it receives here. The shop itself shares no code with us.
"""

import ast
import email
import email.policy
import hashlib
import importlib.util
import json
import re
import socket
import sqlite3
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import pairwise
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx2
import pytest

from app.api.routes.customer_messages import message_signature
from app.domain.customer_messages.baseline import read_by_rules
from app.domain.recovery import shop_messages
from app.domain.recovery.shop_letters import (
    OutcomeReport,
    PermissionQuestion,
    permission_signature,
)
from app.services.customer_message_service import IncomingCustomerMessage
from app.services.purchase_ending_service import read_report
from tests.simulated_razorpay import KEY_ID, KEY_SECRET, Razorpay, signature_of
from tests.test_whole_way_integration import SHOP_FILE

NOW = 1_798_452_000
ACCOUNT, SECRET = "acc_shop", "k" * 32
SHA = "a" * 64


def load() -> Any:
    spec = importlib.util.spec_from_file_location("sample_shop", SHOP_FILE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["sample_shop"] = module
    spec.loader.exec_module(module)
    return module


shop_module = load()


def config(folder: Path, **changes: Any) -> Any:
    values = {
        "database": folder / "shop.sqlite3",
        "account_id": ACCOUNT,
        "shared_secret": SECRET,
        "key_id": KEY_ID,
        "key_secret": KEY_SECRET,
        # Nobody listens there: selling must work without ReclaimRail.
        "reclaimrail_url": "http://127.0.0.1:9",
    }
    return shop_module.Config(**(values | changes))


@pytest.fixture
def razorpay(monkeypatch: pytest.MonkeyPatch) -> Iterator[Razorpay]:
    found = Razorpay()
    server = found.serve()
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    monkeypatch.setattr(shop_module, "RAZORPAY", f"http://127.0.0.1:{server.server_address[1]}")
    yield found
    server.shutdown()
    server.server_close()


@pytest.fixture
def shop(tmp_path: Path, razorpay: Razorpay) -> Any:
    return shop_module.Shop(config(tmp_path))


def message(order: Any, sequence: int, **changes: Any) -> dict[str, Any]:
    result = {
        "type": "purchase.result",
        "version": 1,
        "test_mode": True,
        "event_id": str(uuid4()),
        "sequence": sequence,
        "created_at": "2026-12-28T10:00:00Z",
        "purchase_number": shop_module.number_of(order),
        "order_id": order["razorpay_order_id"],
        "amount_minor": order["amount_minor"],
        "currency": "INR",
        "result": "recovered",
        "credit": "reported_by_address",
        "payment_id": "pay_1",
        "reason": None,
        "receipt_sha256": SHA,
    }
    return result | changes


def intent(order: Any, sequence: int) -> dict[str, Any]:
    kept = ("version", "test_mode", "purchase_number", "order_id", "amount_minor", "currency")
    base = message(order, sequence)
    return {name: base[name] for name in (*kept, "event_id", "sequence", "created_at")} | {
        "type": "recovery.intent",
        "pay_url": "https://pay.example/r/" + "t" * 43,
        "pay_until": "2099-01-01T00:00:00Z",
    }


def send(shop: Any, sent: dict[str, Any], *, now: float = NOW, **changes: Any) -> dict[str, str]:
    body = json.dumps(sent, separators=(",", ":"), sort_keys=True).encode()
    headers = shop_messages.delivery_headers(
        SECRET,
        account_id=ACCOUNT,
        event_id=UUID(sent["event_id"]),
        sent_at=datetime.fromtimestamp(NOW, UTC),
        body=body,
    )
    answer: dict[str, str] = shop.receive({**headers, **changes}, body, now)
    return answer


def rows(shop: Any, table: str) -> list[dict[str, Any]]:
    with shop_module.closing(shop._connect()) as db:
        return [dict(row) for row in db.execute(f"SELECT * FROM {table}")]  # noqa: S608


def test_the_shop_stands_alone() -> None:
    tree = ast.parse(SHOP_FILE.read_text(encoding="utf-8"))
    names = {
        name.split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.Import | ast.ImportFrom)
        for name in ([node.module or ""] if isinstance(node, ast.ImportFrom) else [])
        + ([alias.name for alias in node.names] if isinstance(node, ast.Import) else [])
    }
    assert names <= set(sys.stdlib_module_names)


def test_the_example_of_the_contract_is_understood(tmp_path: Path) -> None:
    """The bytes and the signature printed in section 36, checked by code that is not ours."""
    contract = (SHOP_FILE.parents[2] / "docs/contracts.md").read_text(encoding="utf-8")
    body = contract.split("```json\n")
    (example,) = [part.split("\n")[0] for part in body if '"recovery.intent"' in part[:600]]
    signature = contract.split("Signature: `")[1][:64]
    found = shop_module.Shop(config(tmp_path))
    event = json.loads(example)["event_id"]
    headers = {
        "X-ReclaimRail-Account": ACCOUNT,
        "X-ReclaimRail-Event": event,
        "X-ReclaimRail-Timestamp": str(NOW),
        "X-ReclaimRail-Signature": signature,
    }
    assert found.receive(headers, example.encode(), NOW) == {"event_id": event}
    # No such order here: confirmed, kept and not used.
    assert [row["used"] for row in rows(found, "messages")] == [0]


@pytest.mark.parametrize(
    "changes",
    [
        {"key_id": "rzp_live_x"},
        {"shared_secret": "short"},
        {"account_id": "shop"},
        {"key_secret": ""},
    ],
)
def test_it_starts_only_in_test_mode_and_fully_configured(
    tmp_path: Path, changes: dict[str, str]
) -> None:
    with pytest.raises(ValueError) as problem:
        config(tmp_path, **changes)
    assert KEY_SECRET not in str(problem.value)


def test_an_order_carries_the_number_and_the_yes_of_the_customer(
    shop: Any, razorpay: Razorpay
) -> None:
    agreed, silent = shop.buy(may_be_contacted=True), shop.buy(may_be_contacted=False)
    first, second = (razorpay.orders[order["razorpay_order_id"]] for order in (agreed, silent))
    assert first["notes"] == {"purchase_id": "A-1001", "recovery_contact": "sms"}
    assert second["notes"] == {"purchase_id": "A-1002"}
    # ReclaimRail was not reachable. Both reports wait for the next round.
    assert [row["reported"] for row in rows(shop, "orders")] == [0, 0]


def test_nothing_happens_without_a_true_and_recent_signature(shop: Any) -> None:
    order = shop.buy(may_be_contacted=True)
    good = message(order, 1)
    for case in (
        {"X-ReclaimRail-Signature": "0" * 64},
        {"X-ReclaimRail-Signature": "é"},
        {"X-ReclaimRail-Account": "acc_other"},
        {"X-ReclaimRail-Event": str(uuid4())},
        {"X-ReclaimRail-Timestamp": str(NOW + 1)},
        {"now": NOW + 301},
        {"now": NOW - 301},
    ):
        with pytest.raises(shop_module.NotGenuine):
            send(shop, good, **case)
    assert rows(shop, "messages") == [] and rows(shop, "fulfilments") == []


def test_it_delivers_once_and_keeps_the_hash_of_the_receipt(shop: Any) -> None:
    order = shop.buy(may_be_contacted=True)
    send(shop, intent(order, 1))
    assert (
        "Complete payment" in shop_module.order_page(shop.order(order["page_key"]), KEY_ID).decode()
    )
    result = message(order, 2)
    together = [threading.Thread(target=send, args=(shop, result)) for _ in range(6)]
    for thread in together:
        thread.start()
    for thread in together:
        thread.join()
    # A second word about the same purchase, for example after a second payment.
    send(shop, message(order, 3, payment_id="pay_2", receipt_sha256="b" * 64))

    (delivered,) = rows(shop, "fulfilments")
    assert (delivered["payment_id"], delivered["because"]) == ("pay_1", "reported_by_address")
    kept = {row["receipt_sha256"]: row["times_received"] for row in rows(shop, "messages")}
    assert kept == {None: 1, SHA: 6, "b" * 64: 1}
    page = shop_module.order_page(shop.order(order["page_key"]), KEY_ID).decode()
    assert "your order is paid" in page and "pay.example" not in page


def test_an_older_message_that_comes_late_changes_nothing(shop: Any) -> None:
    order = shop.buy(may_be_contacted=True)
    stopped = message(
        order, 2, result="stopped", credit=None, payment_id=None, reason="customer_stopped"
    )
    send(shop, stopped)
    assert send(shop, intent(order, 1))["event_id"]
    assert shop.order(order["page_key"])["pay_url"] is None
    assert [row["used"] for row in rows(shop, "messages")] == [1, 0]


@pytest.mark.parametrize(
    "changes",
    [
        {"amount_minor": 1},
        {"currency": "USD"},
        {"purchase_number": "A-9999"},
        {"order_id": "order_other"},
        {"result": "stopped", "reason": "paid_without_us", "credit": None, "payment_id": None},
        {
            "result": "needs_attention",
            "reason": "possible_double_payment",
            "credit": None,
            "payment_id": None,
        },
    ],
)
def test_only_recovered_for_exactly_this_order_delivers(shop: Any, changes: dict[str, Any]) -> None:
    order = shop.buy(may_be_contacted=True)
    sent = message(order, 1, **changes)
    assert send(shop, sent) == {"event_id": sent["event_id"]}
    assert rows(shop, "fulfilments") == []


def test_a_used_event_id_with_other_content_is_refused(shop: Any) -> None:
    order = shop.buy(may_be_contacted=True)
    first = message(order, 1)
    send(shop, first)
    with pytest.raises(shop_module.NotGenuine):
        send(shop, first | {"payment_id": "pay_other"})


def test_a_payment_in_its_own_checkout_needs_the_signature_and_razorpay(
    shop: Any, razorpay: Razorpay
) -> None:
    order = shop.buy(may_be_contacted=False)
    order_id, key = order["razorpay_order_id"], order["page_key"]
    with pytest.raises(shop_module.NotGenuine):
        shop.paid_in_checkout(key, "pay_1", "0" * 64)
    waiting = razorpay.pay(order_id, "authorized")
    signature = signature_of(order_id, waiting["id"])
    assert shop.paid_in_checkout(key, waiting["id"], signature) is False
    assert rows(shop, "fulfilments") == []
    assert offers_payment(shop, key) is False
    razorpay.pay(order_id, "captured", payment_id=waiting["id"])
    assert shop.paid_in_checkout(key, waiting["id"], signature) is True
    assert shop.paid_in_checkout(key, waiting["id"], signature) is True
    assert [row["because"] for row in rows(shop, "fulfilments")] == ["paid_in_the_shop"]


def offers_payment(shop: Any, key: str) -> bool:
    page = shop_module.order_page(shop.order(key), KEY_ID).decode()
    offered = 'id="pay"' in page or "Complete payment" in page
    assert offered or "do not pay again" in page
    assert "did not go through" not in page
    return offered


def test_nobody_pays_again_while_a_payment_is_unclear(
    shop: Any, razorpay: Razorpay, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Razorpay is silent just when the browser reports a payment.
    order = shop.buy(may_be_contacted=False)
    order_id, key = order["razorpay_order_id"], order["page_key"]
    assert offers_payment(shop, key)
    paid = razorpay.pay(order_id, "captured")
    with monkeypatch.context() as silent:
        silent.setattr(shop_module, "RAZORPAY", "http://127.0.0.1:9")
        with pytest.raises(shop_module.NotPossible):
            shop.paid_in_checkout(key, paid["id"], signature_of(order_id, paid["id"]))
        assert offers_payment(shop, key) is False
    # The next visit of the page asks again and finds it.
    assert shop.look_again(key) is True
    assert [row["payment_id"] for row in rows(shop, "fulfilments")] == [paid["id"]]


@pytest.mark.parametrize(
    ("result", "reason", "offered", "found"),
    [
        ("needs_attention", "possible_double_payment", False, False),
        ("needs_attention", "payment_returned", False, False),
        ("needs_attention", "other", False, False),
        ("stopped", "paid_without_us", False, True),
        ("stopped", "customer_stopped", True, False),
    ],
)
def test_what_the_page_offers_after_a_result_without_recovery(
    shop: Any, razorpay: Razorpay, result: str, reason: str, offered: bool, found: bool
) -> None:
    order = shop.buy(may_be_contacted=True)
    razorpay.pay(order["razorpay_order_id"], "captured")
    sent = message(order, 1, result=result, reason=reason, credit=None, payment_id=None)
    send(shop, sent)
    assert offers_payment(shop, order["page_key"]) is offered
    # Only "paid without us" is settled by asking Razorpay. The others wait for a person.
    assert shop.look_again(order["page_key"]) is found


def test_an_address_is_offered_only_while_it_lasts(shop: Any) -> None:
    order = shop.buy(may_be_contacted=True)
    send(shop, intent(order, 1) | {"pay_until": "2099-01-01T00:00:00Z"})
    assert offers_payment(shop, order["page_key"]) is True
    send(shop, intent(order, 2) | {"pay_until": "2020-01-01T00:00:00Z"})
    assert offers_payment(shop, order["page_key"]) is False


def test_an_answer_that_is_not_http_holds_back_no_order(tmp_path: Path, razorpay: Razorpay) -> None:
    asked: list[bytes] = []
    with socket.create_server(("127.0.0.1", 0)) as entry:

        def answer() -> None:
            while True:
                try:
                    caller, _ = entry.accept()
                except OSError:
                    return
                with caller:
                    asked.append(caller.recv(65_536))
                    caller.sendall(b"this is not HTTP\r\n\r\n")

        threading.Thread(target=answer, daemon=True).start()
        address = f"http://127.0.0.1:{entry.getsockname()[1]}"
        shop = shop_module.Shop(config(tmp_path, reclaimrail_url=address))
        for _ in range(2):
            assert shop.buy(may_be_contacted=True) is not None
        shop.report_waiting_orders()
        shop.report_waiting_orders()
    # Each round stops at the first failure and the next one begins with another order.
    assert len(asked) == 4
    assert [row["report_tries"] for row in rows(shop, "orders")] == [2, 2]


EVENTS = "w" * 32


@pytest.fixture
def listening(tmp_path: Path, razorpay: Razorpay) -> Iterator[tuple[Any, httpx2.Client]]:
    """A shop with a webhook of its own at Razorpay."""
    shop = shop_module.Shop(config(tmp_path, webhook_secret=EVENTS))
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0), type("Entry", (shop_module.Handler,), {"shop": shop})
    )
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    address = f"http://127.0.0.1:{server.server_address[1]}"
    with httpx2.Client(base_url=address, trust_env=False) as client:
        yield shop, client
    server.shutdown()
    server.server_close()


def notify(client: httpx2.Client, notice: tuple[dict[str, str], bytes]) -> int:
    return client.post("/razorpay/events", headers=notice[0], content=notice[1]).status_code


def test_a_payment_counts_when_the_customer_closed_the_browser(
    listening: tuple[Any, httpx2.Client], razorpay: Razorpay
) -> None:
    shop, client = listening
    order = shop.buy(may_be_contacted=False)
    paid = razorpay.pay(order["razorpay_order_id"], "captured")
    notice = razorpay.notice(paid, "captured", ACCOUNT, EVENTS)
    # Nobody called "/paid", and nobody opens the page again.
    assert [notify(client, notice) for _ in range(3)] == [200, 200, 200]
    (delivered,) = rows(shop, "fulfilments")
    assert (delivered["order_id"], delivered["payment_id"]) == (order["id"], paid["id"])
    # The result of ReclaimRail for the same order delivers nothing a second time.
    send(shop, message(order, 1, payment_id=paid["id"]))
    assert rows(shop, "fulfilments") == [delivered]


def test_an_event_that_proves_nothing_delivers_nothing(
    listening: tuple[Any, httpx2.Client], razorpay: Razorpay
) -> None:
    shop, client = listening
    order = shop.buy(may_be_contacted=False)
    failed = razorpay.pay(order["razorpay_order_id"], "failed")
    assert notify(client, razorpay.notice(failed, "failed", ACCOUNT, EVENTS)) == 200
    assert offers_payment(shop, order["page_key"]), "a failed try may be repeated"
    paid = razorpay.pay(order["razorpay_order_id"], "captured")
    for notice, status in (
        (razorpay.notice(paid, "captured", ACCOUNT, "x" * 32), 401),
        (razorpay.notice(paid, "captured", "acc_other", EVENTS), 200),
        (razorpay.notice(paid | {"order_id": "order_other"}, "captured", ACCOUNT, EVENTS), 200),
    ):
        assert notify(client, notice) == status
    # A true event, but the money was given back since.
    paid["amount_refunded"] = paid["amount"]
    assert notify(client, razorpay.notice(paid, "captured", ACCOUNT, EVENTS)) == 200
    assert rows(shop, "fulfilments") == []
    (kept,) = [row for row in rows(shop, "orders") if row["id"] == order["id"]]
    assert kept["needs_person"] == "payment_returned", "a person looks, nobody waits for ever"
    assert not offers_payment(shop, order["page_key"])


def test_an_event_is_sent_again_until_razorpay_shows_the_payment(
    listening: tuple[Any, httpx2.Client], razorpay: Razorpay
) -> None:
    shop, client = listening
    order = shop.buy(may_be_contacted=False)
    payment = razorpay.pay(order["razorpay_order_id"], "authorized")
    notice = razorpay.notice(payment, "captured", ACCOUNT, EVENTS)
    assert notify(client, notice) == 503
    assert rows(shop, "fulfilments") == [] and not offers_payment(shop, order["page_key"])
    payment["status"] = "captured"
    assert notify(client, notice) == 200
    assert len(rows(shop, "fulfilments")) == 1


def test_an_event_is_sent_again_while_razorpay_cannot_be_asked(
    listening: tuple[Any, httpx2.Client], razorpay: Razorpay, monkeypatch: pytest.MonkeyPatch
) -> None:
    shop, client = listening
    order = shop.buy(may_be_contacted=False)
    notice = razorpay.notice(
        razorpay.pay(order["razorpay_order_id"], "captured"), "captured", ACCOUNT, EVENTS
    )
    with monkeypatch.context() as patched:
        patched.setattr(shop_module, "RAZORPAY", "http://127.0.0.1:9")
        assert notify(client, notice) == 503
        assert not offers_payment(shop, order["page_key"])
    assert notify(client, notice) == 200
    assert len(rows(shop, "fulfilments")) == 1


def test_without_a_secret_no_event_is_taken(shop: Any, razorpay: Razorpay) -> None:
    order = shop.buy(may_be_contacted=False)
    paid = razorpay.pay(order["razorpay_order_id"], "captured")
    headers, body = razorpay.notice(paid, "captured", ACCOUNT, "")
    with pytest.raises(shop_module.NotGenuine):
        shop.razorpay_event(headers, body)


# --- Ending, changing and writing (C3). --------------------------------------------------------


class Listener:
    """ReclaimRail as the shop sees it: it notes every request and answers what the test says."""

    def __init__(self) -> None:
        self.heard: list[tuple[str, dict[str, str], bytes]] = []
        self.answers: list[int] = []
        # What it says to "may I write now?". The changes are made before it signs.
        self.permission: dict[str, Any] = {}
        self.secret, self.clock = SECRET, time.time
        self.before_it_answers: Callable[[], object] = lambda: None
        listener = self

        class Entry(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                pass

            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers["Content-Length"]))
                listener.heard.append((self.path, dict(self.headers.items()), body))
                if self.path == PERMISSION:
                    return self.permit(body)
                self.send_response(listener.answers.pop(0) if listener.answers else 202)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def permit(self, body: bytes) -> None:
                listener.before_it_answers()
                asked, now = PermissionQuestion.model_validate_json(body), listener.clock()
                said = {
                    "event_id": str(asked.event_id),
                    "question_id": str(asked.question_id),
                    "answer": "write",
                    "reason": None,
                    "answered_at": datetime.fromtimestamp(now, UTC).isoformat(),
                    "valid_until": datetime.fromtimestamp(now + 60, UTC).isoformat(),
                } | listener.permission
                content, stamp = json.dumps(said).encode(), str(int(now))
                self.send_response(200)
                self.send_header("Content-Length", str(len(content)))
                self.send_header(shop_messages.TIMESTAMP_HEADER, stamp)
                self.send_header(
                    shop_messages.SIGNATURE_HEADER,
                    permission_signature(
                        listener.secret,
                        account_id=ACCOUNT,
                        question_id=asked.question_id,
                        timestamp=stamp,
                        body=content,
                    ),
                )
                self.end_headers()
                self.wfile.write(content)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Entry)
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()
        self.address = f"http://127.0.0.1:{self.server.server_address[1]}"

    def bodies(self, path: str) -> list[bytes]:
        return [body for heard, _, body in self.heard if heard == path]

    def outcomes(self) -> list[tuple[str, str | None]]:
        """What the shop said about its letters, in the form of the contract."""
        said = [OutcomeReport.model_validate_json(body) for body in self.bodies(OUTCOME)]
        return [(report.outcome.value, report.reason and report.reason.value) for report in said]


@pytest.fixture
def listener() -> Iterator[Listener]:
    found = Listener()
    yield found
    found.server.shutdown()
    found.server.server_close()


@pytest.fixture
def heard_shop(tmp_path: Path, razorpay: Razorpay, listener: Listener) -> Any:
    return shop_module.Shop(
        config(tmp_path, reclaimrail_url=listener.address, webhook_secret=EVENTS)
    )


STATUS = "/merchant/purchase-status"
PERMISSION, OUTCOME = "/merchant/delivery-permission", "/merchant/delivery-outcome"


def page_of(shop: Any, key: str) -> str:
    text: str = shop_module.order_page(shop.order(key), KEY_ID).decode()
    return text


def test_a_cancelled_order_is_told_once_with_the_same_bytes_until_it_is_heard(
    heard_shop: Any, listener: Listener
) -> None:
    order = heard_shop.buy(may_be_contacted=True)
    listener.answers = [404, 503, 202]
    assert heard_shop.end(order["page_key"]) is True
    assert heard_shop.end(order["page_key"]) is False, "over is over"
    now = time.time()
    for later in (0, 16, 20, 60, 5_000):
        heard_shop.send_reports(now + later)
    bodies = listener.bodies(STATUS)
    assert len(bodies) == 3 and len(set(bodies)) == 1
    report = read_report(bodies[0])
    assert (report.purchase_number, report.sequence, report.status) == ("A-1001", 1, "cancelled")
    # Signed exactly as ReclaimRail checks it.
    _, headers, body = listener.heard[-1]
    names = {name.lower(): value for name, value in headers.items()}
    assert names["x-reclaimrail-signature"] == message_signature(
        SECRET, account_id=ACCOUNT, timestamp=names["x-reclaimrail-timestamp"], body=body
    )
    page = page_of(heard_shop, order["page_key"])
    assert "This order is cancelled" in page and 'id="pay"' not in page


def test_the_pauses_of_a_report_grow_and_never_end(heard_shop: Any, listener: Listener) -> None:
    order = heard_shop.buy(may_be_contacted=True)
    listener.answers = [404] * 40
    heard_shop.end(order["page_key"])
    now, tries = time.time(), []
    for minute in range(24 * 60):
        before = len(listener.bodies(STATUS))
        heard_shop.send_reports(now + 60 * minute)
        tries += [minute] * (len(listener.bodies(STATUS)) - before)
    gaps = [after - before for before, after in pairwise(tries)]
    assert gaps == sorted(gaps) and gaps[-1] == 60 and len(tries) < 40


def test_an_address_never_reaches_the_page_of_a_cancelled_order(shop: Any) -> None:
    order = shop.buy(may_be_contacted=True)
    send(shop, intent(order, 1))
    assert "Complete payment" in page_of(shop, order["page_key"])
    shop.end(order["page_key"])
    send(shop, intent(order, 2))
    assert "pay.example" not in page_of(shop, order["page_key"])


def test_a_payment_after_the_cancellation_is_never_delivered(
    heard_shop: Any, razorpay: Razorpay
) -> None:
    order = heard_shop.buy(may_be_contacted=True)
    heard_shop.end(order["page_key"])
    paid = razorpay.pay(order["razorpay_order_id"], "captured")
    heard_shop.razorpay_event(*razorpay.notice(paid, "captured", ACCOUNT, EVENTS))
    send(heard_shop, message(order, 1, payment_id=paid["id"]))
    send(
        heard_shop,
        message(order, 2, result="stopped", reason="ended_by_person", credit=None, payment_id=None),
    )
    assert rows(heard_shop, "fulfilments") == []
    assert heard_shop.order(order["page_key"])["needs_person"] == "paid_and_cancelled"
    assert "do not pay again" in page_of(heard_shop, order["page_key"])


def test_what_is_paid_cannot_be_cancelled(heard_shop: Any, razorpay: Razorpay) -> None:
    order = heard_shop.buy(may_be_contacted=True)
    # The customer paid and closed the browser. The shop has not heard it yet.
    razorpay.pay(order["razorpay_order_id"], "captured")
    assert heard_shop.end(order["page_key"]) is False
    assert len(rows(heard_shop, "fulfilments")) == 1 and rows(heard_shop, "reports") == []
    unclear = heard_shop.buy(may_be_contacted=True)
    waiting = razorpay.pay(unclear["razorpay_order_id"], "authorized")
    signature = signature_of(unclear["razorpay_order_id"], waiting["id"])
    heard_shop.paid_in_checkout(unclear["page_key"], waiting["id"], signature)
    assert heard_shop.end(unclear["page_key"]) is False, "a payment is on its way"


def test_a_customer_can_cancel_while_razorpay_is_silent_and_it_is_asked_later(
    shop: Any, razorpay: Razorpay, monkeypatch: pytest.MonkeyPatch
) -> None:
    order = shop.buy(may_be_contacted=True)
    razorpay.pay(order["razorpay_order_id"], "captured")
    whole = shop_module.RAZORPAY
    monkeypatch.setattr(shop_module, "RAZORPAY", "http://127.0.0.1:9")
    with pytest.raises(shop_module.NotPossible):
        shop.order_again(order["page_key"])
    assert shop.end(order["page_key"], "expired") is False, "no answer is not unpaid"
    assert shop.end(order["page_key"]) is True
    with pytest.raises(shop_module.NotPossible):
        shop.ask_about_ended_orders()
    monkeypatch.setattr(shop_module, "RAZORPAY", whole)
    for _ in range(2):
        shop.ask_about_ended_orders()
    assert shop.order(order["page_key"])["needs_person"] == "paid_and_cancelled"
    assert shop.order(order["page_key"])["must_ask"] == 0 and rows(shop, "fulfilments") == []


def test_a_payment_in_the_window_of_the_old_order_counts(shop: Any, razorpay: Razorpay) -> None:
    order = shop.buy(may_be_contacted=True)
    newer = shop.order_again(order["page_key"])
    paid = razorpay.pay(order["razorpay_order_id"], "captured")
    signature = signature_of(order["razorpay_order_id"], paid["id"])
    assert shop.paid_in_checkout(order["page_key"], paid["id"], signature) is True
    with pytest.raises(shop_module.NotGenuine):
        shop.paid_in_checkout(order["page_key"], "pay_other", signature)
    # A second payment after the delivery is not swallowed.
    second = razorpay.pay(newer["razorpay_order_id"], "captured")
    signature = signature_of(newer["razorpay_order_id"], second["id"])
    assert shop.paid_in_checkout(order["page_key"], second["id"], signature) is True
    assert shop.order(order["page_key"])["needs_person"] == "paid_twice"
    assert [row["payment_id"] for row in rows(shop, "fulfilments")] == [paid["id"]]
    assert "second payment" in page_of(shop, order["page_key"])


def test_no_new_order_when_the_first_one_is_paid_or_a_payment_waits(
    shop: Any, razorpay: Razorpay
) -> None:
    paid, waits = shop.buy(may_be_contacted=True), shop.buy(may_be_contacted=True)
    razorpay.pay(paid["razorpay_order_id"], "captured")
    waiting = razorpay.pay(waits["razorpay_order_id"], "authorized")
    for order in (paid, waits):
        again = shop.order_again(order["page_key"], gift_wrap=True)
        assert again["razorpay_order_id"] == order["razorpay_order_id"]
        assert again["amount_minor"] == order["amount_minor"]
    assert [row["order_id"] for row in rows(shop, "fulfilments")] == [paid["id"]]
    assert 'id="pay"' not in page_of(shop, waits["page_key"])
    assert shop.end(waits["page_key"], "expired") is False
    # The waiting payment fails after all, and the customer can pay again.
    razorpay.pay(waits["razorpay_order_id"], "failed", payment_id=waiting["id"])
    shop.look_again(waits["page_key"])
    assert 'id="pay"' in page_of(shop, waits["page_key"])


def test_a_result_does_not_settle_what_the_shop_found_itself(
    heard_shop: Any, razorpay: Razorpay
) -> None:
    order = heard_shop.buy(may_be_contacted=True)
    newer = heard_shop.order_again(order["page_key"])
    pays = [razorpay.pay(o["razorpay_order_id"], "captured") for o in (order, newer)]
    heard_shop.razorpay_event(*razorpay.notice(pays[1], "captured", ACCOUNT, EVENTS))
    send(heard_shop, message(newer, 1, payment_id=pays[1]["id"]))
    assert rows(heard_shop, "fulfilments") == []
    assert heard_shop.order(order["page_key"])["needs_person"] == "paid_twice"


def test_two_results_for_two_payments_are_a_double_payment(shop: Any) -> None:
    order = shop.buy(may_be_contacted=True)
    send(shop, message(order, 1))
    send(shop, message(order, 2, payment_id="pay_2"))
    assert [row["payment_id"] for row in rows(shop, "fulfilments")] == ["pay_1"]
    assert shop.order(order["page_key"])["needs_person"] == "paid_twice"


def test_an_amount_that_changes_during_the_question_is_not_delivered(
    shop: Any, razorpay: Razorpay, monkeypatch: pytest.MonkeyPatch
) -> None:
    order = shop.buy(may_be_contacted=True)
    whole = shop._razorpay

    def meanwhile(method: str, path: str, *sent: Any) -> Any:
        monkeypatch.setattr(shop, "_razorpay", whole)
        shop.order_again(order["page_key"], gift_wrap=True)
        razorpay.pay(order["razorpay_order_id"], "captured")
        return whole(method, path, *sent)

    monkeypatch.setattr(shop, "_razorpay", meanwhile)
    assert shop.end(order["page_key"]) is False
    assert rows(shop, "fulfilments") == []
    assert shop.order(order["page_key"])["needs_person"] == "paid_another_amount"


def test_an_old_unpaid_order_expires_only_when_the_shop_wants_it(
    tmp_path: Path, razorpay: Razorpay
) -> None:
    shop = shop_module.Shop(config(tmp_path, order_lifetime_minutes=60))
    old, paid = shop.buy(may_be_contacted=True), shop.buy(may_be_contacted=True)
    razorpay.pay(paid["razorpay_order_id"], "captured")
    now = time.time()
    assert shop.expire_old_orders(now + 3_590) == 0
    assert shop.expire_old_orders(now + 3_610) == 1
    assert shop.expire_old_orders(now + 9_999) == 0
    assert shop.order(old["page_key"])["ended"] == "expired"
    assert [row["order_id"] for row in rows(shop, "fulfilments")] == [paid["id"]]
    shop.config = config(tmp_path)
    shop.buy(may_be_contacted=True)
    assert shop.expire_old_orders(now + 10**9) == 0


def test_a_new_amount_is_a_new_order_and_is_told_before_it(
    heard_shop: Any, razorpay: Razorpay, listener: Listener
) -> None:
    order = heard_shop.buy(may_be_contacted=True)
    changed = heard_shop.order_again(order["page_key"], gift_wrap=True)
    assert changed["amount_minor"] == order["amount_minor"] + 5_000
    assert changed["razorpay_order_id"] != order["razorpay_order_id"]
    new = razorpay.orders[changed["razorpay_order_id"]]
    assert new["notes"] == {"purchase_id": "A-1001", "recovery_contact": "sms"}
    assert [path for path, _, _ in listener.heard] == [
        "/merchant/orders",
        STATUS,
        "/merchant/orders",
    ]
    report = read_report(listener.bodies(STATUS)[0])
    assert (report.status, report.amount_minor) == ("amount_changed", changed["amount_minor"])
    # The customer still had the old window open and paid there.
    paid = razorpay.pay(order["razorpay_order_id"], "captured")
    heard_shop.razorpay_event(*razorpay.notice(paid, "captured", ACCOUNT, EVENTS))
    assert rows(heard_shop, "fulfilments") == []
    assert heard_shop.order(order["page_key"])["needs_person"] == "paid_another_amount"


def test_a_second_order_for_the_same_amount_can_be_paid_on_either_one(
    heard_shop: Any, razorpay: Razorpay, listener: Listener
) -> None:
    order = heard_shop.buy(may_be_contacted=True)
    newer = heard_shop.order_again(order["page_key"])
    assert newer["amount_minor"] == order["amount_minor"] and listener.bodies(STATUS) == []
    paid = razorpay.pay(order["razorpay_order_id"], "captured")
    heard_shop.razorpay_event(*razorpay.notice(paid, "captured", ACCOUNT, EVENTS))
    assert [row["payment_id"] for row in rows(heard_shop, "fulfilments")] == [paid["id"]]


def test_two_payments_on_two_orders_go_to_a_person(heard_shop: Any, razorpay: Razorpay) -> None:
    order = heard_shop.buy(may_be_contacted=True)
    newer = heard_shop.order_again(order["page_key"])
    for each in (order, newer):
        paid = razorpay.pay(each["razorpay_order_id"], "captured")
    heard_shop.razorpay_event(*razorpay.notice(paid, "captured", ACCOUNT, EVENTS))
    assert rows(heard_shop, "fulfilments") == []
    assert heard_shop.order(order["page_key"])["needs_person"] == "paid_twice"


def test_a_message_about_the_replaced_order_moves_only_what_it_may(shop: Any) -> None:
    order = shop.buy(may_be_contacted=True)
    shop.order_again(order["page_key"])
    send(shop, intent(order, 1))
    assert shop.order(order["page_key"])["pay_url"] is None, "nobody pays on the old order"
    stopped = {"result": "stopped", "credit": None, "payment_id": None}
    send(shop, message(order, 2, reason="no_confirmed_payment", **stopped))
    assert offers_payment(shop, order["page_key"]) is True
    send(shop, message(order, 3))
    assert [row["payment_id"] for row in rows(shop, "fulfilments")] == ["pay_1"]


def test_an_old_order_that_was_never_reported_is_still_reported(
    heard_shop: Any, listener: Listener
) -> None:
    listener.answers = [503]
    order = heard_shop.buy(may_be_contacted=True)
    heard_shop.order_again(order["page_key"])
    heard_shop.report_waiting_orders()
    told = {json.loads(body)["order_id"] for body in listener.bodies("/merchant/orders")[1:]}
    assert order["razorpay_order_id"] in told and len(told) == 2
    heard_shop.report_waiting_orders()
    assert len(listener.bodies("/merchant/orders")) == 3


def test_what_a_customer_writes_is_handed_over_as_it_is(
    heard_shop: Any, listener: Listener
) -> None:
    order = heard_shop.buy(may_be_contacted=True)
    listener.answers = [404, 202]
    assert heard_shop.customer_writes(order["page_key"], "  paisa kat\ngaya  ") is True
    assert heard_shop.customer_writes(order["page_key"], "   ") is False
    heard_shop.send_reports(time.time() + 20)
    first, second = listener.bodies("/merchant/customer-messages")
    assert first == second
    sent = IncomingCustomerMessage.model_validate_json(first)
    assert (sent.text, sent.purchase_number, sent.channel) == ("paisa kat gaya", "A-1001", "chat")
    # The page does not repeat it, and nothing on the order changed.
    assert "paisa" not in page_of(heard_shop, order["page_key"])


def test_a_database_from_before_works_and_its_orders_never_expire(
    tmp_path: Path, razorpay: Razorpay
) -> None:
    with shop_module.closing(sqlite3.connect(tmp_path / "shop.sqlite3")) as db:
        db.executescript(shop_module.TABLES)
        db.execute(
            "INSERT INTO orders (page_key, amount_minor, currency, may_be_contacted,"
            " razorpay_order_id) VALUES (?, 49900, 'INR', 0, 'order_old')",
            ("o" * 32,),
        )
        db.commit()
    for _ in range(2):
        shop = shop_module.Shop(config(tmp_path, order_lifetime_minutes=1))
    assert shop.expire_old_orders(time.time() + 10**6) == 0
    assert "Cotton shirt" in page_of(shop, "o" * 32)


def test_the_buttons_work_and_need_the_page_of_the_order(
    listening: tuple[Any, httpx2.Client],
) -> None:
    shop, client = listening
    page = client.post("/orders", data={"product": "saree"}).headers["Location"]
    assert "Silk saree, INR 12,500.00" in client.get(page).text
    assert client.post("/orders", data={"product": "car"}).status_code == 400
    assert client.post(f"{page}/again", data={"gift_wrap": "yes"}).status_code == 303
    assert "INR 12,550.00" in client.get(page).text
    assert client.post(f"{page}/message", data={"text": "<b>hello</b>"}).status_code == 303
    assert client.post(f"{page}/cancel").headers["Location"] == page
    text = client.get(page).text
    assert "This order is cancelled" in text and "Cancel this order" not in text
    # A cancelled order cannot be brought back or changed.
    client.post(f"{page}/again")
    assert len(rows(shop, "replaced_orders")) == 1
    for action in ("cancel", "again", "message", "paid"):
        assert client.post(f"/orders/{'x' * 32}/{action}").status_code == 404


def test_its_entry_answers_as_the_contract_asks(shop: Any) -> None:
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0), type("Handler", (shop_module.Handler,), {"shop": shop})
    )
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    try:
        with httpx2.Client(
            base_url=f"http://127.0.0.1:{server.server_address[1]}", trust_env=False
        ) as web:
            assert "checkbox" in web.get("/").text and "checked" not in web.get("/").text
            page = web.post("/orders", data={"contact": "yes"}).headers["Location"]
            order = shop.order(page.rsplit("/", 1)[1])
            sent = message(order, 1)
            body = json.dumps(sent).encode()
            headers = dict(
                shop_messages.delivery_headers(
                    SECRET,
                    account_id=ACCOUNT,
                    event_id=UUID(sent["event_id"]),
                    sent_at=datetime.now(UTC),
                    body=body,
                )
            )
            path = "/reclaimrail/messages"
            assert web.post(path, content=body).status_code == 401
            assert web.post(path, content=body + b" ", headers=headers).status_code == 401
            assert web.post(path, content=b"x" * 70_000).status_code == 413
            answer = web.post(path, content=body, headers=headers)
            assert (answer.status_code, answer.json()) == (200, {"event_id": sent["event_id"]})
            assert "your order is paid" in web.get(page).text
            assert web.get("/orders/" + "x" * 32).status_code == 404
    finally:
        server.shutdown()
        server.server_close()
    (stored,) = rows(shop, "messages")
    assert stored["body_sha256"] == hashlib.sha256(body).hexdigest()


# --- Writing to the customer (T-162). ----------------------------------------------------------

PAY_PAGE = "https://pay.example"


class Clock:
    """Starts with the real time, because the stand-in for Razorpay uses that."""

    def __init__(self) -> None:
        self.now = float(int(time.time()))

    def __call__(self) -> float:
        return self.now


@dataclass
class Writing:
    """A shop with a test inbox, and a customer whose payment failed ten minutes ago."""

    shop: Any
    razorpay: Razorpay
    clock: Clock
    inbox: Path
    # Every hand-over that began. The folder alone would hide a second one.
    handed_over: list[str]
    reclaimrail: Listener

    def failed(self, *, may_be_contacted: bool = True) -> Any:
        order = self.shop.buy(may_be_contacted=may_be_contacted)
        self.razorpay.pay(order["razorpay_order_id"], "failed", age=600)
        return order

    def told(self, order: Any, sequence: int = 1, *, minutes: float = 60, **changes: Any) -> Any:
        """ReclaimRail says that the customer may pay."""
        end = datetime.fromtimestamp(self.clock.now + minutes * 60, UTC).isoformat()
        sent = intent(order, sequence) | {"pay_until": end} | changes
        self.hears(sent)
        return sent

    def hears(self, sent: dict[str, Any], *, signed_ago: float = 0) -> None:
        body = json.dumps(sent).encode()
        signed_at = datetime.fromtimestamp(self.clock.now - signed_ago, UTC)
        headers = shop_messages.delivery_headers(
            SECRET,
            account_id=ACCOUNT,
            event_id=UUID(sent["event_id"]),
            sent_at=signed_at,
            body=body,
        )
        self.shop.receive(headers, body, self.clock.now)

    def writes(self) -> int:
        """One round of the shop. How many letters lie in the inbox then."""
        self.shop.write_to_customers(self.clock)
        return len(self.files())

    def files(self) -> list[Path]:
        return sorted(self.inbox.iterdir())

    def states(self) -> list[tuple[str, str | None]]:
        return [(row["state"], row["reason"]) for row in rows(self.shop, "letters")]

    def outcomes(self) -> list[tuple[str, str | None]]:
        self.shop.send_reports(self.clock.now)
        return self.reclaimrail.outcomes()

    def starts_again(self) -> None:
        self.shop = shop_module.Shop(self.shop.config)


@pytest.fixture
def writing(
    tmp_path: Path, razorpay: Razorpay, listener: Listener, monkeypatch: pytest.MonkeyPatch
) -> Writing:
    handed_over: list[str] = []
    whole = shop_module.Shop._hand_over

    def noted(shop: Any, letter: Any, *more: Any) -> bool:
        left: bool = whole(shop, letter, *more)
        if left:
            handed_over.append(letter["file"])
        return left

    monkeypatch.setattr(shop_module.Shop, "_hand_over", noted)
    inbox = tmp_path / "inbox"
    shop = shop_module.Shop(
        config(
            tmp_path,
            reclaimrail_url=listener.address,
            webhook_secret=EVENTS,
            staff_password="p" * 16,
            test_inbox=inbox,
            pay_page_url=PAY_PAGE,
        )
    )
    clock = Clock()
    listener.clock = clock
    return Writing(shop, razorpay, clock, inbox, handed_over, listener)


@contextmanager
def web(shop: Any) -> Iterator[httpx2.Client]:
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0), type("Entry", (shop_module.Handler,), {"shop": shop})
    )
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    address = f"http://127.0.0.1:{server.server_address[1]}"
    with httpx2.Client(base_url=address, trust_env=False) as client:
        yield client
    server.shutdown()
    server.server_close()


def parts_of(file: Path) -> tuple[Any, str, str]:
    letter = email.message_from_bytes(file.read_bytes(), policy=email.policy.default)
    text, page = (letter.get_body((kind,)).get_content() for kind in ("plain", "html"))
    return letter, text, page


def test_without_a_test_inbox_nobody_is_written_to(shop: Any, razorpay: Razorpay) -> None:
    order = shop.buy(may_be_contacted=True)
    razorpay.pay(order["razorpay_order_id"], "failed", age=600)
    send(shop, intent(order, 1))
    shop.write_to_customers(lambda: float(NOW))
    assert rows(shop, "letters") == []
    assert "an e-mail" not in shop_module.product_page().decode()


def test_the_letter_says_what_is_certain_and_nothing_else(writing: Writing) -> None:
    order = writing.failed()
    created = writing.razorpay.orders[order["razorpay_order_id"]]
    assert created["notes"]["recovery_contact"] == "email", "the checkbox asks for an e-mail"
    end = datetime(2099, 1, 1, 18, 45, tzinfo=UTC)
    sent = writing.told(order, pay_until=end.isoformat())
    assert writing.files() == [], "ReclaimRail gets its answer first"
    assert writing.writes() == 1

    (file,) = writing.files()
    letter, text, page = parts_of(file)
    assert letter["Subject"] == "Your order A-1001 at Sample Shop: payment not confirmed yet"
    # Nobody can have an address that ends with ".invalid".
    assert {letter[name].addresses[0].domain for name in ("From", "To")} == {"sample-shop.invalid"}
    key = order["page_key"]
    links = [
        sent["pay_url"],
        *(f"http://127.0.0.1:8100/orders/{key}/{name}" for name in ("already-paid", "stop")),
    ]
    assert re.findall(r"https?://\S+", text) == links
    assert re.findall(r'(?:href|src)="([^"]*)"', page) == links
    for part in (text, page):
        for words in (
            "Sample Shop",
            "A-1001",
            "INR 499.00",
            "So far we see no confirmed payment for this order.",
            # 18:45 in UTC is the next day in India.
            "until 2 January 2099, 00:15 India time (UTC+05:30)",
            "do not pay again",
            "Test Mode",
        ):
            assert words in part
    (payment,) = writing.razorpay.payments.values()
    raw = file.read_text(encoding="utf-8")
    for secret in (
        *(order["razorpay_order_id"], payment["id"], payment["contact"], sent["event_id"]),
        *(payment["error_reason"], payment["error_description"], ACCOUNT, "ReclaimRail", "<img"),
    ):
        assert secret not in raw
    assert file.stat().st_mode & 0o077 == 0, "the address is a secret of the customer"


def test_one_message_gives_one_letter_whatever_is_repeated(writing: Writing) -> None:
    sent = writing.told(writing.failed())
    together = [threading.Thread(target=writing.writes) for _ in range(6)]
    for thread in together:
        thread.start()
    for thread in together:
        thread.join()
    assert writing.states() == [("sent", None)]
    writing.clock.now += 60
    writing.hears(sent)  # The answer of the shop was lost, and ReclaimRail repeats it.
    assert writing.writes() == 1
    writing.starts_again()
    # Silence brings no second letter: not before the end, not at the end and not after it.
    for later in (60, 3_600, 3_601, 90_000):
        writing.clock.now += later
        assert writing.writes() == 1
    assert writing.states() == [("sent", None)] and len(writing.handed_over) == 1
    assert len(writing.shop.order(rows(writing.shop, "orders")[0]["page_key"])["pay_url"]) > 43


@pytest.mark.parametrize("began", [False, True])
def test_an_unclear_letter_is_shown_to_the_staff_and_never_sent_again(
    writing: Writing, monkeypatch: pytest.MonkeyPatch, began: bool
) -> None:
    sent = writing.told(writing.failed())
    whole = writing.shop._hand_over

    def breaks(*letter: Any) -> None:
        if began:
            whole(*letter)
        raise OSError("the disk is gone")

    monkeypatch.setattr(writing.shop, "_hand_over", breaks)
    assert writing.writes() == int(began)
    writing.starts_again()
    assert writing.writes() == int(began)
    # Not even when ReclaimRail repeats its message.
    writing.clock.now += 60
    writing.hears(sent)
    assert writing.writes() == int(began) and len(writing.handed_over) == int(began)
    assert writing.states() == [("unclear", None)]
    assert writing.outcomes() == [], "the letter could still be on its way"
    writing.clock.now += 300
    for _ in range(3):
        assert writing.writes() == int(began)
        assert writing.outcomes() == [("unclear", None)], "said once, and never 'not written'"
    with web(writing.shop) as client:
        staff = client.get("/staff", auth=("asha", "p" * 16)).text
    assert "Letters that may have arrived or not" in staff and "not sent again" in staff


def result_of(order: Any, result: str, reason: str) -> dict[str, Any]:
    return message(order, 2, result=result, reason=reason, credit=None, payment_id=None)


@pytest.mark.parametrize(
    ("meanwhile", "why"),
    [
        (lambda w, o: w.razorpay.pay(o["razorpay_order_id"], "captured"), "paid"),
        (lambda w, o: w.razorpay.pay(o["razorpay_order_id"], "authorized"), "payment_unclear"),
        (lambda w, o: w.razorpay.pay(o["razorpay_order_id"], "created"), "payment_unclear"),
        (lambda w, o: w.razorpay.pay(o["razorpay_order_id"], "new word"), "payment_unclear"),
        (lambda w, o: w.razorpay.pay(o["razorpay_order_id"], "failed"), "new_try"),
        (lambda w, o: w.hears(message(o, 2)), "paid"),
        (lambda w, o: w.hears(result_of(o, "stopped", "customer_stopped")), "replaced"),
        (lambda w, o: w.hears(result_of(o, "stopped", "paid_without_us")), "payment_unclear"),
        (lambda w, o: w.hears(result_of(o, "needs_attention", "dispute")), "payment_unclear"),
        (lambda w, o: w.shop.end(o["page_key"]), "order_over"),
        (lambda w, o: w.shop.order_again(o["page_key"]), "replaced"),
        (lambda w, o: w.shop.order_again(o["page_key"], gift_wrap=True), "replaced"),
        (lambda w, o: w.shop.customer_presses(o["page_key"], "stop"), "customer_stopped"),
        (lambda w, o: w.shop.customer_presses(o["page_key"], "already-paid"), "customer_wrote"),
        (lambda w, o: w.shop.customer_writes(o["page_key"], "bas karo"), "customer_wrote"),
    ],
)
def test_what_happens_before_the_letter_leaves_stops_it(
    writing: Writing, meanwhile: Any, why: str
) -> None:
    order = writing.failed()
    writing.told(order)
    meanwhile(writing, order)
    assert writing.writes() == 0
    writing.starts_again()
    assert writing.writes() == 0
    assert writing.states() == [("not_sent", why)]
    assert writing.outcomes() == [("not_written", why)]


def test_a_stop_while_razorpay_is_asked_still_counts(
    writing: Writing, monkeypatch: pytest.MonkeyPatch
) -> None:
    order = writing.failed()
    writing.told(order)
    whole = writing.shop._payments_seen

    def meanwhile(asked: Any) -> Any:
        seen = whole(asked)
        writing.shop.customer_presses(order["page_key"], "stop")
        return seen

    monkeypatch.setattr(writing.shop, "_payments_seen", meanwhile)
    assert writing.writes() == 0
    assert writing.states() == [("not_sent", "customer_stopped")]


@pytest.mark.parametrize(
    ("minutes", "later", "why"), [(2, 120, "address_ended"), (60, 301, "too_old")]
)
def test_the_time_is_looked_at_again_after_razorpay_answered(
    writing: Writing, monkeypatch: pytest.MonkeyPatch, minutes: int, later: int, why: str
) -> None:
    writing.told(writing.failed(), minutes=minutes)
    whole = writing.shop._payments_seen

    def slowly(asked: Any) -> Any:
        writing.clock.now += later
        return whole(asked)

    monkeypatch.setattr(writing.shop, "_payments_seen", slowly)
    assert writing.writes() == 0 and writing.states() == [("not_sent", why)]


def test_a_failure_just_before_the_signature_may_be_unknown_there(writing: Writing) -> None:
    """ReclaimRail asks Razorpay first and signs some seconds later."""
    order = writing.failed()
    writing.razorpay.pay(order["razorpay_order_id"], "failed", age=3)
    writing.told(order)
    assert writing.writes() == 0 and writing.states() == [("not_sent", "new_try")]


def test_an_order_that_razorpay_calls_paid_gets_no_letter(writing: Writing) -> None:
    """Its list of payments can be behind. The failed one stands on the older order."""
    order = writing.shop.order_again(writing.failed()["page_key"])
    writing.told(order)
    writing.razorpay.orders[order["razorpay_order_id"]]["amount_paid"] = order["amount_minor"]
    assert writing.writes() == 0 and writing.states() == [("waiting", None)]


@pytest.mark.parametrize(("before_the_end", "letters"), [(1, 1), (0, 0), (-1, 0)])
def test_the_end_of_the_address_is_the_end_of_the_letter(
    writing: Writing, before_the_end: int, letters: int
) -> None:
    writing.told(writing.failed(), minutes=2)
    writing.clock.now += 120 - before_the_end
    assert writing.writes() == letters
    assert writing.states() == [("sent", None) if letters else ("not_sent", "address_ended")]


def test_an_old_check_is_the_end_of_the_letter(
    writing: Writing, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Hours, limits and approvals are known only to ReclaimRail, at the time it signed. The end
    is final: ReclaimRail is told of it, and may write about a newer address since."""
    sent = writing.told(writing.failed(), minutes=60)
    with monkeypatch.context() as silent:
        silent.setattr(shop_module, "RAZORPAY", "http://127.0.0.1:9")
        assert writing.writes() == 0
        assert writing.states() == [("waiting", None)], "nobody knows whether it is paid"
    writing.clock.now += 301
    assert writing.writes() == 0
    assert writing.states() == [("not_sent", "too_old")]
    assert writing.outcomes() == [("not_written", "too_old")]
    writing.hears(sent)
    assert writing.writes() == 0 and writing.states() == [("not_sent", "too_old")]
    assert writing.outcomes() == [("not_written", "too_old")]


def test_a_newer_check_lets_a_waiting_letter_wait_longer(
    writing: Writing, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent = writing.told(writing.failed())
    with monkeypatch.context() as silent:
        silent.setattr(shop_module, "RAZORPAY", "http://127.0.0.1:9")
        assert writing.writes() == 0
    writing.clock.now += 200
    writing.hears(sent)
    writing.clock.now += 200
    assert writing.writes() == 1


# --- The last question before a letter, and what became of it (AR-12, AR-14). ---


def test_each_letter_has_its_own_permission_and_is_reported_once(writing: Writing) -> None:
    first, second = (writing.told(writing.failed()) for _ in range(2))
    assert writing.writes() == 2
    asked = [
        PermissionQuestion.model_validate_json(body)
        for body in writing.reclaimrail.bodies(PERMISSION)
    ]
    assert [str(question.event_id) for question in asked] == [first["event_id"], second["event_id"]]
    assert len({question.question_id for question in asked}) == 2
    for _ in range(3):
        writing.writes()
        assert writing.outcomes() == [("written", None)] * 2
    assert len(writing.reclaimrail.bodies(PERMISSION)) == 2


NO_TIME = {"answer": "write", "valid_until": None}


@pytest.mark.parametrize(
    "answer",
    [
        {"answer": "ask_again", "reason": "message_unread", "valid_until": None},
        {"answer": "perhaps"},
        {"event_id": str(uuid4())},
        {"question_id": str(uuid4())},
        NO_TIME,
        {"valid_until": "2099-01-01T00:00:00+00:00"},
        {"valid_until": "2020-01-01T00:00:00+00:00"},
    ],
)
def test_without_a_clear_permission_nobody_is_written_to(
    writing: Writing, answer: dict[str, Any]
) -> None:
    writing.reclaimrail.permission = answer
    writing.told(writing.failed())
    for _ in range(2):
        assert writing.writes() == 0 and writing.states() == [("waiting", None)]
    # A later clear answer counts. Without one the time of the letter ends as always.
    writing.reclaimrail.permission = {}
    assert writing.writes() == 1


@pytest.mark.parametrize("why", ["another key", "an error", "nobody there"])
def test_a_silent_or_foreign_reclaimrail_permits_nothing(writing: Writing, why: str) -> None:
    writing.told(writing.failed())
    config = writing.shop.config
    if why == "another key":
        writing.reclaimrail.secret = "x" * 32
    elif why == "an error":
        writing.shop.config = replace(config, reclaimrail_url=config.reclaimrail_url + "/wrong")
    else:
        writing.shop.config = replace(config, reclaimrail_url="http://127.0.0.1:9")
    assert writing.writes() == 0 and writing.states() == [("waiting", None)]
    writing.clock.now += 301
    assert writing.writes() == 0 and writing.states() == [("not_sent", "too_old")]


def test_do_not_write_is_the_end_of_the_letter(writing: Writing) -> None:
    writing.reclaimrail.permission = {
        "answer": "do_not_write",
        "reason": "customer_stopped",
        "valid_until": None,
    }
    writing.told(writing.failed())
    assert writing.writes() == 0
    writing.reclaimrail.permission = {}
    assert writing.writes() == 0
    assert writing.states() == [("not_sent", "not_allowed")]
    assert writing.outcomes() == [("not_written", "not_allowed")]


def test_what_the_shop_knows_itself_needs_no_question(writing: Writing) -> None:
    order = writing.failed()
    writing.told(order)
    writing.razorpay.pay(order["razorpay_order_id"], "captured")
    assert writing.writes() == 0
    assert writing.reclaimrail.bodies(PERMISSION) == []


def test_a_stop_during_the_question_still_counts(writing: Writing) -> None:
    order = writing.failed()
    writing.told(order)
    writing.reclaimrail.before_it_answers = lambda: writing.shop.customer_presses(
        order["page_key"], "stop"
    )
    assert writing.writes() == 0
    assert writing.states() == [("not_sent", "customer_stopped")]


@pytest.mark.parametrize(("seconds", "letters"), [(20, 1), (21, 0)])
def test_the_end_of_a_permission_is_looked_at_when_the_folder_is_opened(
    writing: Writing, monkeypatch: pytest.MonkeyPatch, seconds: int, letters: int
) -> None:
    """It can be shorter than a minute: then the last minutes of the address or the end of the
    hours are near. Here the time passes while the letter is being written down."""
    answered = datetime.fromtimestamp(writing.clock.now, UTC)
    writing.reclaimrail.permission = {
        "answered_at": answered.isoformat(),
        "valid_until": (answered + timedelta(seconds=20)).isoformat(),
    }
    writing.told(writing.failed())
    whole = shop_module.letter_to_customer

    def slowly(*order: Any) -> Any:
        writing.clock.now += seconds
        return whole(*order)

    with monkeypatch.context() as slow:
        slow.setattr(shop_module, "letter_to_customer", slowly)
        assert writing.writes() == letters
    if letters:
        return
    assert writing.states() == [("waiting", None)] and writing.outcomes() == []
    # The old permission is worth nothing. A new question gets its own.
    writing.reclaimrail.permission = {}
    assert writing.writes() == 1
    assert len(writing.reclaimrail.bodies(PERMISSION)) == 2


def test_a_slow_clock_of_the_shop_makes_no_permission_longer(
    writing: Writing, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ReclaimRail's clock is two minutes ahead. The minute is counted from the question."""
    ahead = writing.clock
    writing.reclaimrail.clock = lambda: ahead.now + 120
    writing.told(writing.failed())
    whole = shop_module.letter_to_customer

    def slowly(*order: Any) -> Any:
        writing.clock.now += 61
        return whole(*order)

    monkeypatch.setattr(shop_module, "letter_to_customer", slowly)
    assert writing.writes() == 0 and writing.states() == [("waiting", None)]


def test_a_clock_that_is_set_back_makes_no_permission_longer(
    writing: Writing, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The minute is measured with a clock that nobody can set, too."""
    writing.told(writing.failed())
    whole, steady = shop_module.letter_to_customer, time.monotonic
    passed = 0.0
    monkeypatch.setattr(shop_module.time, "monotonic", lambda: steady() + passed)

    def slowly(*order: Any) -> Any:
        nonlocal passed
        passed += 61
        writing.clock.now -= 30
        return whole(*order)

    monkeypatch.setattr(shop_module, "letter_to_customer", slowly)
    assert writing.writes() == 0 and writing.states() == [("waiting", None)]


def test_without_a_question_there_is_no_letter_even_when_the_clock_stands(
    writing: Writing, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The word is repeated between the two looks, and the second look finds nothing any more."""
    order = writing.failed()
    sent = writing.told(order)
    writing.clock.now += 100
    writing.razorpay.pay(order["razorpay_order_id"], "failed", age=-60)
    weigh = shop_module.Shop._why_not_after_asking
    looks: list[Any] = []

    def looks_and_hears(*given: Any) -> Any:
        looks.append(weigh(*given))
        if len(looks) == 1:
            writing.hears(sent)
        return looks[-1]

    monkeypatch.setattr(shop_module.Shop, "_why_not_after_asking", staticmethod(looks_and_hears))
    assert writing.writes() == 0 and looks == ["new_try", None]
    assert writing.reclaimrail.bodies(PERMISSION) == []
    # The next round asks as it should.
    assert writing.writes() == 1 and len(writing.reclaimrail.bodies(PERMISSION)) == 1


@pytest.mark.parametrize(("change", "reason"), [("end", "order_over"), ("order_again", "replaced")])
def test_a_word_for_an_order_that_is_not_open_any_more_is_answered(
    writing: Writing, change: str, reason: str
) -> None:
    order = writing.failed()
    if change == "end":
        writing.shop.end(order["page_key"])
    else:
        writing.shop.order_again(order["page_key"], gift_wrap=True)
    writing.told(order)
    assert writing.writes() == 0 and writing.states() == [("not_sent", reason)]
    assert writing.outcomes() == [("not_written", reason)]
    assert writing.shop.order(order["page_key"])["pay_url"] is None


def test_a_lost_report_is_repeated_with_the_same_bytes_also_after_a_restart(
    writing: Writing,
) -> None:
    writing.told(writing.failed())
    assert writing.writes() == 1
    writing.reclaimrail.answers = [202] * len(rows(writing.shop, "reports")[:-1]) + [503]
    writing.outcomes()
    writing.starts_again()
    writing.clock.now += 60
    assert writing.outcomes() == [("written", None)] * 2
    first, again = writing.reclaimrail.bodies(OUTCOME)
    assert first == again
    writing.clock.now += 7_200
    assert len(writing.outcomes()) == 2, "confirmed, so it is not repeated"


def test_a_letter_that_ends_after_it_was_called_unclear_is_not_reported_again(
    writing: Writing, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A very slow computer. "Unclear" and "written" count alike, so there is no contradiction."""
    writing.told(writing.failed())
    whole = writing.shop._hand_over

    def slowly(*letter: Any) -> bool:
        left: bool = whole(*letter)
        writing.clock.now += 301
        writing.shop._tell_of_unclear_letters(writing.clock.now)
        return left

    monkeypatch.setattr(writing.shop, "_hand_over", slowly)
    assert writing.writes() == 1 and writing.states() == [("sent", None)]
    assert writing.outcomes() == [("unclear", None)]


def test_an_answer_without_the_failed_payment_is_no_answer(writing: Writing) -> None:
    order = writing.failed()
    writing.told(order)
    payments = dict(writing.razorpay.payments)
    writing.razorpay.payments.clear()
    assert writing.writes() == 0 and writing.states() == [("waiting", None)]
    writing.razorpay.payments.update(payments)
    assert writing.writes() == 1


def test_only_a_yes_for_an_e_mail_counts(writing: Writing) -> None:
    writing.told(writing.failed(may_be_contacted=False))
    before = writing.failed()
    with writing.shop._write() as db:  # Bought before there was an inbox.
        db.execute("UPDATE orders SET contact_channel = 'sms' WHERE id = ?", (before["id"],))
    writing.told(before)
    assert writing.writes() == 0
    assert writing.states() == [("not_sent", "no_permission")] * 2


@pytest.mark.parametrize(
    "changes",
    [
        {"pay_url": "https://pay.example.evil/r/" + "t" * 43},
        {"pay_url": "https://pay.example@evil.example/r/" + "t" * 43},
        {"pay_url": PAY_PAGE + "/r/" + "t" * 43 + "?to=evil"},
        {"pay_url": "http://pay.example/r/" + "t" * 43},
        {"pay_until": "2099-01-01T00:00:00"},
        {"pay_until": "soon"},
    ],
)
def test_an_address_elsewhere_or_without_a_certain_end_reaches_nobody(
    writing: Writing, changes: dict[str, str]
) -> None:
    order = writing.failed()
    writing.told(order, **changes)
    assert writing.writes() == 0 and writing.states() == [("not_sent", "wrong_address")]
    assert writing.outcomes() == [("not_written", "wrong_address")]
    assert writing.shop.order(order["page_key"])["pay_url"] is None


def test_a_message_for_another_shop_or_order_writes_nothing(writing: Writing) -> None:
    order = writing.failed()
    for changes in (
        {"purchase_number": "A-9999"},
        {"amount_minor": 1},
        {"currency": "USD"},
        {"order_id": "order_other"},
    ):
        writing.told(order, **changes)
    # Signed as it should be, but for another shop.
    sent = intent(order, 1)
    body = json.dumps(sent).encode()
    headers = shop_messages.delivery_headers(
        SECRET,
        account_id="acc_other",
        event_id=UUID(sent["event_id"]),
        sent_at=datetime.fromtimestamp(writing.clock.now, UTC),
        body=body,
    )
    with pytest.raises(shop_module.NotGenuine):
        writing.shop.receive(headers, body, writing.clock.now)
    assert writing.writes() == 0 and writing.states() == []


def test_opening_a_link_does_nothing_and_the_button_works_once(
    writing: Writing, listener: Listener
) -> None:
    order = writing.failed()
    writing.told(order)
    assert writing.writes() == 1
    path, page = "/merchant/customer-messages", f"/orders/{order['page_key']}"
    with web(writing.shop) as client:
        for name, asks, done, kind in (
            ("already-paid", "Have you already paid?", "we are checking it", "payment_made"),
            ("stop", "Stop messages about", "We will not write to you", "stop_contact"),
        ):
            heard = len(listener.bodies(path))
            for _ in range(3):
                assert asks in client.get(f"{page}/{name}").text
            assert len(listener.bodies(path)) == heard, "a preview presses nothing"
            for _ in range(2):
                answer = client.post(f"{page}/{name}")
                assert answer.headers["Location"] == f"{page}/{name}"
            assert done in client.get(f"{page}/{name}").text
            (passed_on,) = listener.bodies(path)[heard:]
            sent = IncomingCustomerMessage.model_validate_json(passed_on)
            assert sent.purchase_number == "A-1001"
            # The rules of ReclaimRail understand it without a person or an AI.
            reading = read_by_rules(sent.text)
            assert [claim.kind.value for claim in reading.claims] == [kind] and reading.complete
        assert client.get(f"/orders/{'x' * 32}/stop").status_code == 404
        assert client.post(f"/orders/{'x' * 32}/stop").status_code == 404
    assert rows(writing.shop, "fulfilments") == [], "a word is no payment"
    # Whatever comes afterwards, the shop itself writes no more about this order.
    writing.clock.now = time.time() + 60
    writing.told(order, 2)
    assert writing.writes() == 1
    assert writing.states() == [("sent", None), ("not_sent", "customer_stopped")]
    again = writing.shop.order_again(order["page_key"])
    assert "recovery_contact" not in writing.razorpay.orders[again["razorpay_order_id"]]["notes"]


def test_already_paid_is_checked_at_razorpay(writing: Writing) -> None:
    order = writing.failed()
    writing.told(order)
    assert writing.writes() == 1
    paid = writing.razorpay.pay(order["razorpay_order_id"], "captured")
    with web(writing.shop) as client:
        client.post(f"/orders/{order['page_key']}/already-paid")
        assert "is paid" in client.get(f"/orders/{order['page_key']}/already-paid").text
    assert [row["payment_id"] for row in rows(writing.shop, "fulfilments")] == [paid["id"]]


def test_already_paid_is_asked_until_razorpay_answers(
    writing: Writing, monkeypatch: pytest.MonkeyPatch
) -> None:
    order = writing.failed()
    key = order["page_key"]
    writing.told(order)
    assert writing.writes() == 1
    paid = writing.razorpay.pay(order["razorpay_order_id"], "captured")
    with monkeypatch.context() as silent:
        silent.setattr(shop_module, "RAZORPAY", "http://127.0.0.1:9")
        writing.shop.customer_presses(key, "already-paid")
        writing.shop.ask_about_waiting_payments()
        assert offers_payment(writing.shop, key) is False
        assert [row["id"] for row in writing.shop.staff_lists()["waiting"]] == [order["id"]]
    writing.starts_again()
    writing.shop.ask_about_waiting_payments(time.time() + 60)
    assert [row["payment_id"] for row in rows(writing.shop, "fulfilments")] == [paid["id"]]


def test_already_paid_without_a_payment_lets_the_customer_go_on(writing: Writing) -> None:
    order = writing.failed()
    writing.told(order)
    writing.shop.customer_presses(order["page_key"], "already-paid")
    assert offers_payment(writing.shop, order["page_key"]) is True
    assert rows(writing.shop, "fulfilments") == []


def test_already_paid_on_an_order_that_is_over_goes_to_a_person(writing: Writing) -> None:
    order = writing.failed()
    assert writing.shop.end(order["page_key"])
    writing.razorpay.pay(order["razorpay_order_id"], "captured")
    writing.shop.customer_presses(order["page_key"], "already-paid")
    writing.shop.ask_about_ended_orders()
    assert rows(writing.shop, "fulfilments") == []
    assert writing.shop.order(order["page_key"])["needs_person"] == "paid_and_cancelled"


def test_already_paid_moves_nothing_that_a_person_has(writing: Writing) -> None:
    """A dispute stays with the person, although Razorpay shows a payment."""
    order = writing.failed()
    writing.hears(result_of(order, "needs_attention", "dispute"))
    writing.razorpay.pay(order["razorpay_order_id"], "captured")
    writing.shop.customer_presses(order["page_key"], "already-paid")
    writing.shop.ask_about_waiting_payments(time.time() + 60)
    assert rows(writing.shop, "fulfilments") == []
    assert writing.shop.order(order["page_key"])["needs_person"] == "dispute"


def test_after_a_harmless_message_a_newer_check_may_lead_to_a_letter(writing: Writing) -> None:
    order = writing.failed()
    writing.shop.customer_writes(order["page_key"], "thank you")
    writing.told(order)
    assert writing.writes() == 0, "ReclaimRail may not have weighed it"
    # A person read it there, and everything was checked again.
    writing.clock.now += 120
    writing.told(order, 2)
    assert writing.writes() == 1


def test_the_staff_can_read_the_inbox_and_nobody_else(writing: Writing) -> None:
    writing.told(writing.failed())
    writing.told(writing.failed(may_be_contacted=False))
    assert writing.writes() == 1
    asha = ("asha", "p" * 16)
    with web(writing.shop) as client:
        assert client.get("/staff/inbox").status_code == 401
        assert client.get("/staff/inbox/1").status_code == 401
        listed = client.get("/staff/inbox", auth=asha).text
        assert "in the test inbox" in listed and "did not agree to an e-mail" in listed
        assert "Complete payment" in client.get("/staff/inbox/1", auth=asha).text
        for missing in (2, 99):
            assert client.get(f"/staff/inbox/{missing}", auth=asha).status_code == 404
        assert "an e-mail about this order" in client.get("/").text


def test_an_inbox_needs_the_page_for_payments_and_a_folder(tmp_path: Path) -> None:
    for changes in (
        {"pay_page_url": ""},
        {"pay_page_url": "http://pay.example"},
        {"pay_page_url": "https://user@pay.example"},
        {"own_url": "http://shop.example"},
    ):
        with pytest.raises(ValueError):
            config(tmp_path, **({"test_inbox": tmp_path, "pay_page_url": PAY_PAGE} | changes))
    taken = tmp_path / "file"
    taken.write_text("")
    with pytest.raises(ValueError, match="folder"):
        shop_module.Shop(config(tmp_path, test_inbox=taken, pay_page_url=PAY_PAGE))
