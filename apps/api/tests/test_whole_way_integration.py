"""From a failed payment to the shop's receipt, through the processes that really run (M3-13).

A shop of its own, the webhook entry, every worker and the API run as separate processes, as the
start script starts them. Only Razorpay is a stand-in on this computer: no real call, no real money.
"""

import asyncio
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx2
import pytest
from redis import Redis
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import get_settings
from tests.simulated_razorpay import KEY_ID, KEY_SECRET, Razorpay, signature_of
from tests.test_migration_upgrade_integration import Copy, copy
from tests.test_runtime_startup_integration import Processes, free_port, running

__all__ = ["copy"]

SHOP_FILE = Path(__file__).resolve().parents[3] / "apps/sample-shop/shop.py"
ACCOUNT, SHARED, WEBHOOK_SECRET = "acc_sample", "k" * 40, "simulated-webhook-secret"
REVIEWER = {"X-ReclaimRail-Reviewer-Token": "reviewer-secret"}
# A wrong PIN is a certain failure, so no wait of a day follows. It happened ten minutes ago.
EARLIER = 600


def wait_for(what: str, look: Callable[[], Any], seconds: float = 60) -> Any:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if found := look():
            return found
        time.sleep(0.3)
    raise AssertionError(f"waited {seconds} seconds for: {what}")


@dataclass
class Gate:
    """The way to the shop. It can keep back the shop's answer, as a broken line would."""

    shop_port: int
    keep_back: str | None = None
    kept: threading.Event = field(default_factory=threading.Event)
    let_go: threading.Event = field(default_factory=threading.Event)
    seen: list[dict[str, Any]] = field(default_factory=list)

    def serve(self) -> ThreadingHTTPServer:
        gate = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                pass

            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers["Content-Length"]))
                message = json.loads(body)
                gate.seen.append(message)
                answer = httpx2.post(
                    f"http://127.0.0.1:{gate.shop_port}{self.path}",
                    headers=dict(self.headers.items()),
                    content=body,
                    trust_env=False,
                )
                if message["type"] == gate.keep_back:
                    gate.keep_back = None
                    gate.kept.set()
                    gate.let_go.wait(30)
                    return
                self.send_response(answer.status_code)
                self.send_header("Content-Length", str(len(answer.content)))
                self.end_headers()
                self.wfile.write(answer.content)

        return ThreadingHTTPServer(("127.0.0.1", 0), Handler)


@dataclass
class Everything:
    processes: Processes
    razorpay: Razorpay
    gate: Gate
    shop: httpx2.Client
    shop_database: Path

    def url(self, name: str) -> str:
        return f"http://127.0.0.1:{self.processes.ports[name]}"

    def notify(self, sent: tuple[dict[str, str], bytes]) -> int:
        headers, body = sent
        return httpx2.post(
            f"{self.url('webhook')}/webhooks/razorpay",
            headers=headers,
            content=body,
            trust_env=False,
        ).status_code

    def ask(self, path: str, **parameters: Any) -> Any:
        answer = httpx2.get(
            f"{self.url('api')}{path}", headers=REVIEWER, params=parameters, trust_env=False
        )
        assert answer.status_code == 200, (path, answer.text)
        return answer.json()

    def page(self, action: str, **sent: str) -> httpx2.Response:
        return httpx2.post(
            f"{self.url('api')}/pay-addresses/{action}", json=sent, trust_env=False, timeout=20
        )

    def shop_rows(self, table: str) -> list[dict[str, Any]]:
        with closing(sqlite3.connect(self.shop_database, timeout=10)) as db:
            db.row_factory = sqlite3.Row
            return [dict(row) for row in db.execute(f"SELECT * FROM {table}")]  # noqa: S608

    def amounts(self) -> dict[str, list[int]]:
        return {
            entry: [
                item["amount_minor"]
                for item in self.ask("/recovery/dashboard/ledger", entry=entry)["items"]
            ]
            for entry in ("recovered", "at_risk")
        }


@pytest.fixture
def everything(copy: Copy, tmp_path: Path) -> Iterator[Everything]:
    with whole_product(copy, tmp_path) as found:
        yield found


@contextmanager
def whole_product(
    copy: Copy, tmp_path: Path, *, hosts: dict[str, int] | None = None, **changes: str
) -> Iterator[Everything]:
    """``hosts``: more stand-ins on this computer, by the name that the product asks."""
    configured = get_settings().redis_url
    if configured is None:
        pytest.skip("Redis URL is not configured")
    redis_url = make_url(configured.get_secret_value())
    redis_url = redis_url.set(database=str(int(redis_url.database or 0) + 8))
    redis_address = redis_url.render_as_string(hide_password=False)
    copy.alembic("upgrade", "head")

    razorpay, gate = Razorpay(), Gate(free_port())
    servers = [razorpay.serve(), gate.serve()]
    for server in servers:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    ports = [server.server_address[1] for server in servers]
    settings = {
        "APP_ENV": "test",
        "DATABASE_URL": copy.url,
        "REDIS_URL": redis_address,
        "REVIEWER_ACCESS_TOKEN": "reviewer-secret",
        "RAZORPAY_ACCOUNT_ID": ACCOUNT,
        "RAZORPAY_KEY_ID": KEY_ID,
        "RAZORPAY_KEY_SECRET": KEY_SECRET,
        "RAZORPAY_WEBHOOK_SECRET": WEBHOOK_SECRET,
        "GROQ_API_KEY": "",
        "GEMINI_API_KEY": "",
        "MERCHANT_MESSAGE_KEYS": json.dumps({ACCOUNT: SHARED}),
        "CONTACT_FINGERPRINT_KEY": "f" * 40,
        # This test runs at every hour of the day.
        "CONTACT_HOURS_START": "0",
        "CONTACT_HOURS_END": "24",
        "ORIGINAL_ORDER_RECOVERY_ENABLED": "true",
        "ORIGINAL_ORDER_ADDRESS_KEY": "a" * 40,
        "ORIGINAL_ORDER_PAGE_URL": "https://pay.example",
        "ORIGINAL_ORDER_SHOP_ACCOUNT_ID": ACCOUNT,
        "ORIGINAL_ORDER_SHOP_NAME": "Sample Shop",
        "ORIGINAL_ORDER_SHOP_URL": "https://shop.example/reclaimrail/messages",
        # Only faster, nothing is left out.
        "RECOVERY_ACTION_POLL_INTERVAL_SECONDS": "0.3",
        "OUTBOX_POLL_INTERVAL_SECONDS": "0.3",
        "RECOVERY_GENERAL_INTAKE_SETTLE_SECONDS": "5",
        **changes,
    }
    environment = os.environ | {f"RECLAIMRAIL_{name}": value for name, value in settings.items()}
    environment |= {
        "SIMULATED_HOSTS": json.dumps(
            {"api.razorpay.com": ports[0], "shop.example": ports[1], **(hosts or {})}
        ),
        # What does not go through the stand-in ends at a closed port.
        "HTTP_PROXY": "http://127.0.0.1:9",
        "HTTPS_PROXY": "http://127.0.0.1:9",
        "NO_PROXY": "127.0.0.1,localhost",
    }
    redis = Redis.from_url(redis_address)
    redis.flushdb()
    shop_database = tmp_path / "shop.sqlite3"
    try:
        with running(environment, tmp_path, ("tests.start_simulated",)) as processes:
            processes.environment = {
                "PATH": os.environ["PATH"],
                "NO_PROXY": "127.0.0.1",
                "SAMPLE_SHOP_DATABASE": str(shop_database),
                "SAMPLE_SHOP_RAZORPAY_ACCOUNT_ID": ACCOUNT,
                "SAMPLE_SHOP_RAZORPAY_KEY_ID": KEY_ID,
                "SAMPLE_SHOP_RAZORPAY_KEY_SECRET": KEY_SECRET,
                "SAMPLE_SHOP_SHARED_SECRET": SHARED,
                "SAMPLE_SHOP_RECLAIMRAIL_URL": f"http://127.0.0.1:{processes.ports['webhook']}",
                "SAMPLE_SHOP_PORT": str(gate.shop_port),
            }
            # The shop has no setting for another Razorpay either, so its start is changed here.
            start = (
                f"import sys; sys.path.insert(0, {str(SHOP_FILE.parent)!r}); import os, shop; "
                f"shop.RAZORPAY = 'http://127.0.0.1:{ports[0]}'; "
                "shop.serve(shop.Config.from_environment(os.environ))"
            )
            processes.run("shop", "-I", "-c", start)
            processes.environment = environment
            with httpx2.Client(
                base_url=f"http://127.0.0.1:{gate.shop_port}", trust_env=False
            ) as shop:
                found = Everything(processes, razorpay, gate, shop, shop_database)

                def up() -> bool:
                    try:
                        workers = found.ask("/health/workers")
                        return (
                            shop.get("/health").status_code == 200
                            and workers["healthy_count"] == len(workers["workers"])
                            and httpx2.get(
                                f"{found.url('webhook')}/health/live", trust_env=False
                            ).status_code
                            < 500
                        )
                    except httpx2.TransportError:
                        return False

                wait_for("every process", up)
                yield found
    finally:
        gate.let_go.set()
        for server in servers:
            server.shutdown()
            server.server_close()
        redis.flushdb()
        redis.close()


async def plant(url: str, *statements: str) -> None:
    """A fault of the ledger, written past the guards of the database. The events stay."""
    engine = create_async_engine(url)
    async with engine.begin() as connection:
        await connection.execute(text("SET LOCAL session_replication_role = replica"))
        for statement in statements:
            assert (await connection.execute(text(statement))).rowcount >= 1
    await engine.dispose()


def checked_by_hand(world: Everything) -> tuple[int, dict[str, Any]]:
    """The command of the operator, as a process of its own."""
    done = subprocess.run(
        [sys.executable, "-m", "app.reconciliation", "--account", ACCOUNT, "--all"],
        cwd=Path(__file__).resolve().parents[1],
        env=world.processes.environment,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    return done.returncode, json.loads(done.stdout)


def test_a_failed_payment_comes_back_and_the_shop_delivers_once(
    everything: Everything, copy: Copy
) -> None:
    world, razorpay = everything, everything.razorpay

    # A customer buys, agrees to a message, and the payment fails. Razorpay tells us twice.
    bought = world.shop.post("/orders", data={"contact": "yes"})
    assert bought.status_code == 303
    order_page = bought.headers["Location"]
    ((order_id, order),) = razorpay.orders.items()
    order["created_at"] -= EARLIER
    assert world.shop_rows("orders")[0]["reported"] == 1
    failed = razorpay.pay(order_id, "failed", age=EARLIER)
    notice = razorpay.notice(failed, "failed", ACCOUNT, WEBHOOK_SECRET, age=EARLIER)
    assert {world.notify(notice), world.notify(notice)} <= {200, 202}

    # The workers find the case, make an address, and the shop gets it.
    page = wait_for(
        "the address in the shop",
        lambda: "Complete payment" in (text := world.shop.get(order_page).text) and text,
    )
    pay_url = world.shop_rows("orders")[0]["pay_url"]
    assert pay_url in page and pay_url.startswith("https://pay.example/r/")
    token = pay_url.rsplit("/", 1)[1]
    assert world.amounts() == {"recovered": [], "at_risk": [order["amount"]]}

    # The customer opens it and pays on the same order. "Captured" arrives before "authorized".
    opened = world.page("open", token=token).json()
    assert (opened["answer"], opened["checkout"]["order_id"]) == ("open", order_id)
    assert world.shop_rows("fulfilments") == [], "opening is not paying"
    world.gate.keep_back = "purchase.result"
    paid = razorpay.pay(order_id, "captured")
    late = [
        razorpay.notice(paid, "captured", ACCOUNT, WEBHOOK_SECRET),
        razorpay.notice(paid, "authorized", ACCOUNT, WEBHOOK_SECRET),
        notice,
    ]
    forged = world.page(
        "report", token=token, razorpay_payment_id=paid["id"], razorpay_signature="0" * 64
    )
    assert forged.status_code == 400
    reported = world.page(
        "report",
        token=token,
        razorpay_payment_id=paid["id"],
        razorpay_signature=signature_of(order_id, paid["id"]),
    ).json()
    assert reported["answer"] in {"being_confirmed", "already_paid"}
    assert world.shop_rows("fulfilments") == [], "the browser's word is no proof"
    for each in late:
        assert world.notify(each) in {200, 202}

    # The shop gets the result and delivers. Then the worker dies before it hears the answer.
    assert world.gate.kept.wait(60), "the result never reached the shop"
    world.processes.kill("recovery-message")
    world.gate.let_go.set()
    world.processes.start("recovery-message")
    (delivered,) = world.shop_rows("fulfilments")
    assert (delivered["because"], delivered["payment_id"]) == ("reported_by_address", paid["id"])
    assert "your order is paid" in world.shop.get(order_page).text
    for each in late:
        assert world.notify(each) in {200, 202}

    # Its hold of one minute runs out, and the next worker sends the same message again.
    def repeated() -> list[dict[str, Any]]:
        rows = world.shop_rows("messages")
        return [row for row in rows if row["receipt_sha256"] and row["times_received"] == 2]

    (result,) = wait_for("the repeated result", repeated, 90)
    assert world.shop_rows("fulfilments") == [delivered]
    assert len({message["event_id"] for message in world.gate.seen}) == 2

    # Money once in the ledger, and the receipt is the one whose hash the shop keeps.
    assert wait_for("the ledger", lambda: world.amounts()["recovered"]) == [order["amount"]]
    assert world.amounts()["at_risk"] == []
    case_id = world.ask("/recovery/dashboard/cases")["items"][0]["recovery_case_id"]
    receipts = world.ask("/recovery/dashboard/receipts", recovery_case_id=case_id)["receipts"]
    (newest,) = [item for item in receipts if item["superseded_at"] is None]
    assert newest["document_sha256"] == result["receipt_sha256"]
    checked = world.ask(
        f"/recovery/dashboard/receipts/{newest['id']}/verification",
        expected_sha256=result["receipt_sha256"],
    )
    assert checked["integrity"] == "valid" and checked["compared_with_outside_hash"]

    # The raw events alone lead to the same money (F-27). The API and the command agree.
    (money,) = world.ask("/recovery/money-check", account_id=ACCOUNT)["checks"]
    assert (money["verdict"], money["findings"]) == ("matches", [])
    calculated = money["calculated_from_events"]
    assert (calculated["paid_minor"], calculated["returned_minor"]) == (order["amount"], 0)
    assert calculated["credited_minor"] == order["amount"]
    assert checked_by_hand(world) == (
        0,
        {
            "purchases": {"matches": 1, "difference": 0, "cannot_be_checked": 0},
            "limit": world.ask("/recovery/money-check", account_id=ACCOUNT)["limit"],
            "checks": [money],
        },
    )
    assert world.ask("/recovery/stops")["stops"] == []

    # A second payment could not begin, and no secret stands in a log.
    assert world.page("open", token=token).json()["answer"] == "already_paid"
    assert not any("payment_links" in question for question in razorpay.asked)
    for log in world.processes.logs.iterdir():
        if log.is_file() and log.suffix == "":
            text = log.read_text(errors="replace")
            assert token not in text and KEY_SECRET not in text and SHARED not in text, log.name

    # A fault of the ledger: one rupee too little. The events came long enough ago. The running
    # worker finds it and tells it. It pauses nobody and corrects nothing.
    asyncio.run(
        plant(
            copy.url,
            "UPDATE recovery_outcomes SET gross_recovered_minor = gross_recovered_minor - 100",
            "UPDATE webhook_events SET first_received_at = first_received_at - interval '1 hour'",
        )
    )

    def counted(name: str) -> int:
        (worker,) = [
            worker
            for worker in world.ask("/health/workers")["workers"]
            if worker["name"] == "recovery_compensation"
        ]
        return int(worker["metrics"].get(name) or 0)

    wait_for("the planted fault in the heartbeat", lambda: counted("money_differences") == 1, 90)
    assert world.ask("/recovery/stops")["stops"] == []
    assert counted("impossible_states") == 0
    logs = [log for log in world.processes.logs.iterdir() if log.is_file()]
    assert any(
        "Money difference for a person to look at" in line and "credit_amount_differs" in line
        for log in logs
        for line in log.read_text(errors="replace").splitlines()
    )
    code, by_hand = checked_by_hand(world)
    assert (code, by_hand["purchases"]["difference"]) == (1, 1)
    assert [item["code"] for item in by_hand["checks"][0]["findings"]] == ["credit_amount_differs"]
    assert world.amounts()["recovered"] == [order["amount"] - 100], "nothing was corrected"

    # An impossible state still pauses the shop, in the same worker, and hides no difference.
    asyncio.run(
        plant(
            copy.url,
            "UPDATE purchases SET status = 'unpaid', paid_at = NULL, paid_source = NULL, "
            "paid_provider_payment_id = NULL, paid_recovery_case_id = NULL",
        )
    )
    (stop,) = wait_for(
        "the pause after an impossible state", lambda: world.ask("/recovery/stops")["stops"], 90
    )
    assert (stop["account_id"], stop["activated_by"]) == (ACCOUNT, "invariant-monitor")
    assert "recovered_case_on_unpaid_purchase" in stop["reason"] and "money" not in stop["reason"]
    code, by_hand = checked_by_hand(world)
    assert (code, by_hand["purchases"]["difference"]) == (1, 1)
    assert counted("money_differences") == 1, "still told while the shop is paused"
