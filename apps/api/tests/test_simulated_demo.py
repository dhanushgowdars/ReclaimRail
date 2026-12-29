"""The parts of the demo that stand outside the product. The whole demo runs in its own CI job."""

import json
import sys
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx2
import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from demo import door, local, play  # noqa: E402
from demo.razorpay import PersistentRazorpay  # noqa: E402

SECRET = "demo-not-a-secret-webhook"  # noqa: S105


class Product(BaseHTTPRequestHandler):
    """Takes the notices of the stand-in, and answers as a page behind the door."""

    heard: list[tuple[str, bytes]] = []
    answer = 202

    def log_message(self, format: str, *args: object) -> None:
        pass

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.heard.append((self.headers.get("X-Razorpay-Signature", ""), body))
        self.send_response(self.answer)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Set-Cookie", "one=1")
        self.send_header("Set-Cookie", "two=2")
        self.send_header("X-Host", self.headers["Host"])
        self.send_header("Content-Type", "text/html" if self.path == "/page" else "text/plain")
        self.send_header("Content-Length", "4")
        self.end_headers()
        self.wfile.write(b"page")


@pytest.fixture
def product(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    monkeypatch.setattr(Product, "heard", [])
    server = ThreadingHTTPServer(("127.0.0.1", 0), Product)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


def stand_in(folder: Path, product: str = "127.0.0.1:9") -> PersistentRazorpay:
    return PersistentRazorpay(
        folder / "razorpay.json", webhook=f"http://{product}/", account_id="acc_demo", secret=SECRET
    )


LINK = {"amount": 349900, "currency": "INR", "reference_id": "case-1", "expire_by": 9}


def test_the_simulated_razorpay_remembers_everything_after_a_restart(
    tmp_path: Path, product: str
) -> None:
    before = stand_in(tmp_path, product)
    order = before.answer(
        "POST", "/v1/orders", {"amount": 49900, "currency": "INR", "receipt": "A-1"}
    )[1]
    how = {"order_id": order["id"], "status": "failed", "age": 600, "tell": 2}
    paid = before.answer("POST", "/simulate/payments", how | {"reason": {"error_reason": "x"}})[1]
    link = before.answer("POST", "/v1/payment_links", LINK)[1]

    after = stand_in(tmp_path)
    assert after.orders == before.orders and after.payments == before.payments
    assert after.answer("GET", f"/v1/payment_links/{link['id']}", {}) == (200, link)
    assert after.asked == ["POST /v1/orders", "POST /v1/payment_links"]
    # The same notice twice, signed, and the order is not younger than its payment.
    assert len(Product.heard) == 2 and Product.heard[0] == Product.heard[1]
    told = json.loads(Product.heard[0][1])["payload"]["payment"]["entity"]
    assert (told["id"], told["error_reason"]) == (paid["id"], "x")
    assert after.orders[order["id"]]["created_at"] < paid["created_at"]


def test_a_payment_link_can_be_found_and_ends_only_once(tmp_path: Path) -> None:
    razorpay = stand_in(tmp_path)
    link = razorpay.answer("POST", "/v1/payment_links", LINK)[1]
    path = f"/v1/payment_links/{link['id']}"
    assert razorpay.answer("POST", "/v1/payment_links", LINK)[0] == 400
    found = razorpay.answer("GET", "/v1/payment_links", {"reference_id": "case-1"})[1]
    assert found == {"payment_links": [link]}
    assert razorpay.answer("GET", "/v1/payment_links", {"reference_id": "other"})[1] == {
        "payment_links": []
    }
    assert razorpay.answer("POST", f"{path}/notify_by/sms", {}) == (200, {"success": True})
    assert razorpay.answer("POST", f"{path}/cancel", {})[1]["status"] == "cancelled"
    assert razorpay.answer("POST", f"{path}/cancel", {})[0] == 400
    assert razorpay.answer("GET", "/v1/payment_links/unknown", {})[0] == 404


def test_the_door_passes_on_to_one_place_and_labels_every_page(product: str) -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), door.door(product))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    address = f"http://127.0.0.1:{server.server_port}"
    try:
        found = httpx2.get(f"{address}/cases?x=1", trust_env=False)
        assert (found.status_code, found.text) == (200, "page")
        assert found.headers.get_list("set-cookie") == ["one=1", "two=2"]
        # The product must see the address that the browser used, or it refuses the form.
        assert found.headers["x-host"] == address.removeprefix("http://")
        policy = found.headers["content-security-policy"]
        assert "http" not in policy and policy.startswith("default-src 'self'")
        page = httpx2.get(f"{address}/page", trust_env=False).content
        assert page == b"page" + door.LABEL and b"SIMULATED" in door.LABEL
        sent = httpx2.post(address, content=b"abc", trust_env=False)
        assert sent.status_code == 202 and Product.heard == [("", b"abc")]
        large = httpx2.post(address, content=b"x" * (door.LARGEST + 1), trust_env=False)
        assert large.status_code == 413
    finally:
        server.shutdown()
        server.server_close()


def demo(**changed: Any) -> play.Demo:
    given = local.play_environment() | changed
    return play.Demo.from_environment(given)


def test_no_printed_line_carries_a_secret_and_each_says_simulated(
    capsys: pytest.CaptureFixture[str],
) -> None:
    found = demo()
    given = local.values("api.env") | local.values("shop.env")
    for name in ("RECLAIMRAIL_RAZORPAY_KEY_SECRET", "SAMPLE_SHOP_SHARED_SECRET"):
        with pytest.raises(play.NotAsTold):
            found.say(f"look: {given[name]}")
        assert given[name] not in repr(found)
    found.say("fine")
    assert capsys.readouterr().out == "SIMULATED | fine\n"


@pytest.mark.parametrize("wrong", [play.NotAsTold("no credit"), OSError(), KeyError("x")])
def test_a_story_that_ends_otherwise_ends_the_command_with_1(
    wrong: Exception, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for name, value in local.play_environment().items():
        monkeypatch.setenv(name, value)

    def fails(*_: Any, **__: Any) -> None:
        raise wrong

    monkeypatch.setattr(play, "wait_for", fails)
    assert play.main() == 1
    heard = capsys.readouterr()
    assert "NOT AS TOLD" in heard.err and "ended as told" not in heard.out


def test_a_wrong_answer_is_noticed(monkeypatch: pytest.MonkeyPatch) -> None:
    found = demo()
    with pytest.raises(play.NotAsTold):
        found.checked(False, "one credit")
    body = json.dumps({"type": "purchase.result"})
    headers = {
        "X-ReclaimRail-Account": "acc_demo",
        "X-ReclaimRail-Event": "e",
        "X-ReclaimRail-Timestamp": "1",
        "X-ReclaimRail-Signature": "0" * 64,
    }
    assert not found.genuine({"headers": headers, "body": body})

    customer = play.Customer(found, "key")
    story = play.Recovered(customer, "case")
    shown = {"number": "A-1", "order": {"amount_minor": 49900}}
    monkeypatch.setattr(play.Customer, "shown", property(lambda _: shown))
    for credits in ([], [{"amount_minor": 49900}] * 2, [{"amount_minor": 1}]):
        monkeypatch.setattr(
            play.Demo,
            "ledger",
            lambda _, entry, __, found=credits: found if entry == "recovered" else [],
        )
        with pytest.raises(play.NotAsTold):
            play.one_credit(found, story)


def test_the_demo_without_containers_takes_nothing_from_this_computer(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("RECLAIMRAIL_RAZORPAY_KEY_ID", "rzp_test_of_the_owner")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example:8080")
    database = "postgresql+asyncpg://me:word@127.0.0.1:5432/mine"
    wanted = local.commands(database, "redis://127.0.0.1:6379/15", tmp_path)
    assert {"razorpay", "shop", "api", "webhook", "workers", "door"} <= set(wanted)
    for _, environment in wanted.values():
        assert environment["HTTPS_PROXY"] == local.CLOSED
        assert "of_the_owner" not in str(environment)
        address = environment.get("RECLAIMRAIL_DATABASE_URL", f"/{local.DATABASE}")
        assert address.endswith(f"/{local.DATABASE}")
    assert set(wanted) <= set(local.LOGS), "a reset would leave a log behind"
    hosts = json.loads(wanted["workers"][1]["SIMULATED_HOSTS"])
    assert all(str(place).startswith("127.0.0.1:") for place in hosts.values())


@pytest.mark.parametrize("ours", [True, False])
def test_a_reset_touches_nothing_without_the_mark_of_the_demo(
    ours: bool, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    asked: list[str] = []

    class FakeRedis:
        @classmethod
        def from_url(cls, _: str) -> "FakeRedis":
            return cls()

        def exists(self, _: str) -> bool:
            return ours

        def flushdb(self) -> None:
            asked.append("FLUSHDB")

        def close(self) -> None:
            pass

    async def database(_: str, *statements: str) -> list[Any]:
        asked.extend(line for line in statements if not line.startswith("SELECT"))
        return [local.MARK if ours else ""]

    monkeypatch.setattr("redis.Redis", FakeRedis)
    monkeypatch.setattr(local, "_database", database)
    for name in ("razorpay.json", "of_somebody_else.txt"):
        (tmp_path / name).write_text("x", encoding="utf-8")
    local.reset("postgresql+asyncpg://me@127.0.0.1/mine", "redis://127.0.0.1/15", tmp_path)
    drop = f'DROP DATABASE "{local.DATABASE}" WITH (FORCE)'
    assert asked == ([drop, "FLUSHDB"] if ours else [])
    assert [path.name for path in tmp_path.iterdir()] == ["of_somebody_else.txt"]
    if not ours:
        with pytest.raises(SystemExit):
            local.prepare("postgresql+asyncpg://me@127.0.0.1/mine", "redis://127.0.0.1/15")
