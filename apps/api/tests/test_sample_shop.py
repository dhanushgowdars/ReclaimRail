"""The sample shop does what the contract asks of every shop (sections 26, 27 and 36).

Our own message code signs what it receives here. The shop itself shares no code with us.
"""

import ast
import hashlib
import importlib.util
import json
import socket
import sys
import threading
from collections.abc import Iterator
from datetime import UTC, datetime
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx2
import pytest

from app.domain.recovery import shop_messages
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
