"""The sample shop does what the contract asks of every shop (sections 26, 27 and 36).

Our own message code signs what it receives here. The shop itself shares no code with us.
"""

import ast
import hashlib
import importlib.util
import json
import socket
import sqlite3
import sys
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import pairwise
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx2
import pytest

from app.api.routes.customer_messages import message_signature
from app.domain.recovery import shop_messages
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
    threading.Thread(target=server.serve_forever, daemon=True).start()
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
    threading.Thread(target=server.serve_forever, daemon=True).start()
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
        listener = self

        class Entry(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                pass

            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers["Content-Length"]))
                listener.heard.append((self.path, dict(self.headers.items()), body))
                self.send_response(listener.answers.pop(0) if listener.answers else 202)
                self.send_header("Content-Length", "0")
                self.end_headers()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Entry)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.address = f"http://127.0.0.1:{self.server.server_address[1]}"

    def bodies(self, path: str) -> list[bytes]:
        return [body for heard, _, body in self.heard if heard == path]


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
    threading.Thread(target=server.serve_forever, daemon=True).start()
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
