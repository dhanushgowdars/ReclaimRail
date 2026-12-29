"""The tools of the Test Mode run, with invented payloads. Nothing here is a copy of a real one."""

import asyncio
import json
import os
import shutil
import sys
import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx2
import pytest
from dotenv import dotenv_values, set_key
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.integrations.razorpay.webhooks import verify_webhook_signature
from studies.test_mode_run import __main__ as tools
from studies.test_mode_run import answers, capture, look, own_files, preflight, redaction
from studies.test_mode_run.store import FOLDER, SIMULATED, TEST_MODE, Store, kind_of
from tests.simulated_razorpay import signed

sys.path.insert(0, str(own_files.ROOT))

from demo.razorpay import PersistentRazorpay  # noqa: E402

ACCOUNT = "acc_Invented0001"
KEY, KEY_SECRET = "rzp_test_Invented000001", "invented-key-secret-1"
PRODUCT_SECRET, SHOP_SECRET = "invented-product-secret", "invented-shop-secret"
NOON = datetime(2026, 12, 29, 6, 30, tzinfo=UTC)  # 12:00 in India
# Whatever of these is found in a copy is a leak.
PERSONAL = {
    "email": "invented.person@example.com",
    "contact": "+919812345678",
    "vpa": "invented.person@upi",
    "card": {"last4": "4242", "name": "Invented Person"},
    "bank": "HDFC",
    "acquirer_data": {"rrn": "123456789012"},
    "customer": {"name": "Invented Person", "contact": "+919812345678"},
    "error_description": "Dear Invented Person, call +919812345678",
}
LEAKS = ("example.com", "9812345678", "@upi", "4242", "Invented Person", "HDFC", "123456789012")


def payment(number: int = 1, **changed: Any) -> dict[str, Any]:
    return {
        "id": f"pay_Invented{number:06}",
        "entity": "payment",
        "amount": 349_900,
        "currency": "INR",
        "status": "captured",
        "order_id": "order_InventedLink1",
        "invoice_id": None,
        "description": "#plink_Invented000001",
        "notes": [],
        "amount_refunded": 0,
        "created_at": 1_798_000_000,
        **PERSONAL,
    } | changed


def link(**changed: Any) -> dict[str, Any]:
    return {
        "id": "plink_Invented000001",
        "entity": "payment_link",
        "amount": 349_900,
        "status": "paid",
        "order_id": "order_InventedLink1",
        "reference_id": "rr_" + "a" * 32,
        "description": "ReclaimRail recovery for payment pay_Invented000009",
        "notes": {"recovery_action_id": "0" * 8 + "-0000-4000-8000-" + "0" * 12},
        "short_url": "https://rzp.io/i/invented",
        "customer": PERSONAL["customer"],
        "payments": [{"payment_id": "pay_Invented000001", "status": "captured"}],
    } | changed


# --- The redacted copy ---


def test_a_copy_keeps_what_the_questions_need_and_nothing_personal() -> None:
    noted = payment(
        notes={"purchase_id": "A-1001", "recovery_contact": "sms,email", "to": "Invented Person"}
    )
    copy = redaction.event(
        {"event": "payment.captured", "payload": {"payment": {"entity": noted}, "x": PERSONAL}}
    )["payload"]["payment"]
    assert not any(leak in json.dumps(copy) for leak in LEAKS)
    assert (copy["order_id"], copy["amount_refunded"]) == ("order_***dLink1", 0)
    assert "invoice_id" in copy and copy["invoice_id"] is None
    assert copy["description"] == "#plink_***000001"
    assert copy["notes"]["purchase_id"] == "A-1001"
    assert copy["notes"]["other notes, not copied"] == 1
    assert "email" in copy["other fields, not copied"]

    answered = redaction.answer(link())
    assert answered["reference_id"] == "rr_" + "a" * 32
    assert answered["payments"][0]["payment_id"] == "pay_***000001"
    assert not any(leak in json.dumps(answered) for leak in LEAKS)


@pytest.mark.parametrize("field", sorted(redaction.WORDS | redaction.IDS | {"description"}))
def test_a_known_field_with_personal_content_is_not_copied(field: str) -> None:
    for personal in ("Invented Person", "+919812345678", "9812345678", "someone@example.com"):
        assert redaction.entity({field: personal})[field] == redaction.REMOVED
    assert redaction.entity({"notes": {"purchase_id": "9812345678"}})["notes"] == {
        "purchase_id": redaction.REMOVED
    }


def test_a_reason_that_looks_like_a_name_stays_readable() -> None:
    assert redaction.entity({"error_reason": "payment_cancelled"}) == {
        "error_reason": "payment_cancelled",
        "other fields, not copied": [],
    }


# --- The door ---


class Behind(BaseHTTPRequestHandler):
    heard: list[tuple[str, bytes, dict[str, str]]] = []

    def log_message(self, format: str, *args: object) -> None:
        pass

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers["Content-Length"]))
        headers = {name.lower(): value for name, value in self.headers.items()}
        self.heard.append((self.path, body, headers))
        self.send_response(202)
        self.send_header("Content-Length", "0")
        self.end_headers()


@pytest.fixture
def opened(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[Store, int]]:
    monkeypatch.setattr(Behind, "heard", [])
    behind = ThreadingHTTPServer(("127.0.0.1", 0), Behind)
    at = f"127.0.0.1:{behind.server_port}"
    kept = Store(tmp_path / "kept", TEST_MODE)
    ways = {
        capture.PRODUCT: capture.Way("product", at, PRODUCT_SECRET),
        capture.SHOP: capture.Way("shop", "127.0.0.1:9", SHOP_SECRET),
    }
    door = capture.serve(capture.Door(kept, ways, ACCOUNT), port=0)
    for each in (behind, door):
        threading.Thread(target=each.serve_forever, daemon=True).start()
    yield kept, door.server_port
    for each in (behind, door):
        each.shutdown()
        each.server_close()


def post(port: int, path: str, body: bytes, headers: dict[str, str]) -> int:
    connection = HTTPConnection("127.0.0.1", port, timeout=10)
    connection.request("POST", path, body=body, headers=headers)
    return connection.getresponse().status


def test_the_door_passes_the_original_on_and_keeps_only_a_copy(opened: tuple[Store, int]) -> None:
    kept, port = opened
    headers, body = signed("payment", "captured", payment(), ACCOUNT, PRODUCT_SECRET)
    # A tunnel may change the capitals of a header's name.
    small = {name.lower(): value for name, value in headers.items()}
    assert post(port, capture.PRODUCT, body, small) == 202
    ((path, heard, passed),) = Behind.heard
    assert (path, heard) == (capture.PRODUCT, body)
    signature = passed["x-razorpay-signature"]
    assert verify_webhook_signature(heard, signature, PRODUCT_SECRET)

    (line,) = kept.lines()
    assert line["original"]["signature"].startswith("right, checked over the exact bytes")
    assert line["original"]["answer"] == 202 and line["original"]["account_is_ours"]
    assert line["labels"] == {"payment": "P1", "order": "O1"}
    # The copy is another text. Nobody can take it for the signed original.
    copy = json.dumps(line["redacted_copy"]).encode()
    assert not verify_webhook_signature(copy, signature, PRODUCT_SECRET)
    written = b"".join(each.read_bytes() for each in kept.folder.iterdir())
    assert signature.encode() not in written and PRODUCT_SECRET.encode() not in written
    assert not any(leak.encode() in written for leak in LEAKS)
    assert b"pay_Invented000001" not in kept.evidence.read_bytes()


def test_the_door_refuses_what_is_not_signed_for_this_way(opened: tuple[Store, int]) -> None:
    kept, port = opened
    headers, body = signed("payment", "captured", payment(), ACCOUNT, SHOP_SECRET)
    assert post(port, capture.PRODUCT, body, headers) == 401
    assert post(port, capture.PRODUCT, body, {}) == 401
    assert post(port, "/docs", body, headers) == 404
    assert Behind.heard == []
    assert [line["what"] for line in kept.lines()] == ["refused", "refused"]
    # The shop has not been started: Razorpay hears 502 and sends the event again later.
    assert post(port, capture.SHOP, body, headers) == 502
    assert kept.lines()[-1]["original"]["answer"] == 502


# --- The questions ---


class Answering(httpx2.AsyncClient):
    replies: dict[str, tuple[int, Any]] = {}
    asked: list[str] = []

    def __init__(self, **options: Any) -> None:
        def answer(request: httpx2.Request) -> httpx2.Response:
            assert request.method == "GET"
            self.asked.append(request.url.path)
            status, body = self.replies[request.url.path]
            return httpx2.Response(status, json=body)

        super().__init__(**options, transport=httpx2.MockTransport(answer))


@pytest.fixture
def asking(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Store, Any]:
    monkeypatch.setattr(Answering, "asked", [])
    monkeypatch.setattr(Answering, "replies", {})
    monkeypatch.setattr(look.httpx2, "AsyncClient", Answering)
    monkeypatch.delenv("SIMULATED_HOSTS", raising=False)
    settings = preflight.FromTheFile(_env_file=None, razorpay_key_id=KEY, razorpay_key_secret="s")
    kept = Store(tmp_path, kind_of(settings))
    assert kept.kind == TEST_MODE
    return kept, settings


def test_a_question_about_a_link_names_its_payment(asking: tuple[Store, Any]) -> None:
    kept, settings = asking
    kept.label("plink_Invented000001")
    Answering.replies = {"/v1/payment_links/plink_Invented000001": (200, link())}
    assert "paid, Rs 3,499.00" in look.ask(kept, settings, "L1", None)[0]
    assert set(kept.known()) == {"L1", "O1", "P1"}
    assert [line["what"] for line in kept.lines()] == ["question", "answer"]
    assert not any(leak in kept.evidence.read_text() for leak in (*LEAKS, KEY))


def test_after_too_many_requests_nothing_is_asked_for_a_while(asking: tuple[Store, Any]) -> None:
    kept, settings = asking
    kept.label("pay_Invented000001")
    Answering.replies = {"/v1/payments/pay_Invented000001": (429, {})}
    look.ask(kept, settings, "P1", "before")
    # Of the two questions the second was not asked any more.
    assert len(Answering.asked) == 1
    with pytest.raises(look.NotAsked, match="too many requests"):
        look.ask(kept, settings, "P1", "before")
    assert len(Answering.asked) == 1
    look.may_ask(kept, 2, datetime.now(UTC) + timedelta(minutes=11))


def test_there_is_a_limit_and_an_unknown_or_live_name_is_not_asked(
    asking: tuple[Store, Any],
) -> None:
    kept, settings = asking
    with pytest.raises(look.NotAsked, match="not known"):
        look.ask(kept, settings, "P7", None)
    kept.label("pay_Invented000001")
    live = settings.model_copy(update={"razorpay_key_id": None})
    with pytest.raises(look.NotAsked, match="no Test Mode key"):
        look.ask(kept, live, "P1", None)
    for _ in range(look.MAX_QUESTIONS - 1):
        kept.add("question")
    with pytest.raises(look.NotAsked, match="limit"):
        look.ask(kept, settings, "P1", None)
    assert Answering.asked == []


# --- What the evidence answers ---


def event(kept: Store, name: str, **entities: Any) -> None:
    raw = {"event": name, "payload": {kind: {"entity": each} for kind, each in entities.items()}}
    kept.add("event", to="product", redacted_copy=redaction.event(raw))


def test_the_fields_of_a_link_payment_are_named_apart(tmp_path: Path) -> None:
    kept = Store(tmp_path, TEST_MODE)
    event(kept, "payment.captured", payment=payment())
    # Beside the link the same payment may carry more. It must not be mixed into the line above.
    event(
        kept,
        "payment_link.paid",
        payment=payment(invoice_id="inv_Invented0001"),
        payment_link=link(),
    )
    said = "\n".join(answers.answers(kept.lines()))
    assert "RAZORPAY TEST MODE |     payment, event: order_id filled in 1 of 1" in said
    assert "payment, event: invoice_id empty (1 looked at)" in said
    assert "payment, event: description filled in 1 of 1: #plink_***000001" in said
    assert "payment, event: notes.recovery_action_id empty" in said
    assert "payment, answer: order_id NOT SEEN" in said
    assert "its order, event: notes.recovery_action_id NOT SEEN" in said
    assert f"link, event: reference_id filled in 1 of 1: rr_{'a' * 32}" in said


@pytest.mark.parametrize(
    ("last", "expected"),
    [(0, "can be explained without"), (2_468, "still contains")],
)
def test_a_failed_refund_shows_whether_the_total_goes_back(
    tmp_path: Path, last: int, expected: str
) -> None:
    kept = Store(tmp_path, TEST_MODE)
    refund = {"id": "rfnd_Invented0001", "payment_id": "pay_Invented000001", "amount": 2_468}
    event(
        kept,
        "refund.created",
        payment=payment(amount_refunded=1_000),
        refund=refund | {"status": "pending"},
    )
    said = "\n".join(answers.answers(kept.lines()))
    assert "or one that nobody named: Rs 10.00" in said
    assert "the total after a failed refund: NOT SEEN" in said
    event(
        kept,
        "refund.failed",
        payment=payment(amount_refunded=last),
        refund=refund | {"status": "failed"},
    )
    assert expected in "\n".join(answers.answers(kept.lines()))


def test_nothing_seen_is_not_a_no_and_kinds_are_never_mixed(tmp_path: Path) -> None:
    kept = Store(tmp_path, TEST_MODE)
    assert answers.answers(kept.lines()) == ["There is no evidence yet"]
    event(kept, "payment.captured", payment=payment())
    said = "\n".join(answers.answers(kept.lines()))
    assert "NOT SEEN: no paid link" in said and "NOT SEEN: no refund" in said
    event(Store(tmp_path, SIMULATED), "payment.captured", payment=payment())
    assert answers.answers(kept.lines())[0].startswith("STOP")


# --- The files and the check ---


@pytest.fixture
def owner(tmp_path: Path) -> Path:
    """A folder as the owner has it after `prepare` and after typing in the keys."""
    for example in (".env.example", *own_files.EXAMPLES.values()):
        (tmp_path / example).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(own_files.ROOT / example, tmp_path / example)
    own_files.prepare(ACCOUNT, tmp_path)
    for name, start in ((own_files.API, "RECLAIMRAIL"), (own_files.SHOP, "SAMPLE_SHOP")):
        put(tmp_path, name, f"{start}_RAZORPAY_KEY_ID", KEY)
        put(tmp_path, name, f"{start}_RAZORPAY_KEY_SECRET", KEY_SECRET)
    return tmp_path


def put(root: Path, name: str, key: str, value: str) -> None:
    set_key(root / name, key, value, quote_mode="never")


@pytest.fixture
def no_databases(monkeypatch: pytest.MonkeyPatch) -> None:
    async def empty(settings: Any) -> preflight.Found:
        return preflight.Found("ok", "the database is empty")

    monkeypatch.setattr(preflight, "check_database", empty)
    monkeypatch.setattr(
        preflight, "check_redis", lambda settings, known: preflight.Found("ok", "Redis is empty")
    )


def checked(root: Path, now: datetime = NOON, **changed: Any) -> tuple[str, bool]:
    given: dict[str, Any] = {"public_address": "https://some-words.trycloudflare.com", "window": {}}
    lines, ready = preflight.report(preflight.check(root, now=now, **given | changed))
    said = "\n".join(lines)
    for name in (own_files.API, own_files.WEB, own_files.SHOP):
        for key, value in dotenv_values(root / name, interpolate=False).items():
            if key.endswith(("SECRET", "TOKEN", "KEY", "KEY_ID", "PASSWORD", "CODE", "_URL")):
                own = value and value not in {"http://127.0.0.1:8001", "http://127.0.0.1:3000"}
                assert not own or value not in said, f"{key} was printed"
    return said, ready


@pytest.mark.usefixtures("no_databases")
def test_the_prepared_files_with_the_keys_are_ready(owner: Path) -> None:
    said, ready = checked(owner)
    assert ready, said
    assert "WRONG" not in said and "LOOK" not in said


@pytest.mark.usefixtures("no_databases")
@pytest.mark.parametrize(
    ("name", "key", "value", "named"),
    [
        ("api", "RAZORPAY_KEY_ID", "", "KEY_ID is missing"),
        ("api", "RAZORPAY_KEY_ID", "rzp_live_Invented000001", "LIVE key"),
        ("api", "RAZORPAY_KEY_ID", "rzp_test_with space", "not a Test Mode key"),
        ("api", "RAZORPAY_KEY_SECRET", KEY, "or is a key ID"),
        ("api", "RAZORPAY_WEBHOOK_SECRET", "", "WEBHOOK_SECRET is missing"),
        ("api", "RAZORPAY_ACCOUNT_ID", "Invented0001", "ACCOUNT_ID must be acc_"),
        ("api", "RECOVERY_APPROVAL_TTL_SECONDS", "900", "TTL_SECONDS must be 86400"),
        ("api", "RECOVERY_REMINDER_ENABLED", "true", "REMINDER_ENABLED must be false"),
        ("api", "ORIGINAL_ORDER_RECOVERY_ENABLED", "false", "RECOVERY_ENABLED must be true"),
        ("api", "ORIGINAL_ORDER_LINK_FALLBACK_ENABLED", "true", "FALLBACK_ENABLED must be false"),
        ("api", "ORIGINAL_ORDER_ADDRESS_KEY", "", "ADDRESS_KEY is missing"),
        ("api", "CONTACT_FINGERPRINT_KEY", "", "FINGERPRINT_KEY is missing"),
        ("api", "GROQ_API_KEY", "gsk_invented", "GROQ_API_KEY must be empty"),
        ("api", "RESEND_API_KEY", "re_invented", "RESEND_API_KEY must be empty"),
        ("api", "MERCHANT_MESSAGE_KEYS", "{}", "paying on the original order"),
        ("api", "CONTACT_HOURS_START", "77", "CONTACT_HOURS"),
        ("shop", "RAZORPAY_ACCOUNT_ID", "acc_Another00001", "the same account"),
        ("shop", "RAZORPAY_KEY_SECRET", "another-key-secret", "the same key secret"),
        ("shop", "SHARED_SECRET", "a" * 40, "the same secret between shop and product"),
    ],
)
def test_each_problem_is_named_by_its_setting(
    owner: Path, name: str, key: str, value: str, named: str
) -> None:
    file, start = {
        "api": (own_files.API, "RECLAIMRAIL"),
        "shop": (own_files.SHOP, "SAMPLE_SHOP"),
    }[name]
    put(owner, file, f"{start}_{key}", value)
    said, ready = checked(owner)
    assert not ready
    assert any(line.startswith("WRONG") and named in line for line in said.splitlines()), said


@pytest.mark.usefixtures("no_databases")
def test_the_check_looks_at_the_window_the_hours_and_the_public_address(owner: Path) -> None:
    said, ready = checked(owner, window={"RECLAIMRAIL_APP_ENV": "x", "PATH": "y"})
    assert not ready and "RECLAIMRAIL_APP_ENV is set in this window" in said
    said, ready = checked(owner, now=NOON + timedelta(hours=12))
    assert ready and "LOOK  now is outside the contact hours" in said
    for wrong in (
        None,
        "http://some-words.trycloudflare.com",
        "https://127.0.0.1",
        "https://localhost",
        "https://10.0.0.4",
        "https://shop.example/webhooks/razorpay",
    ):
        assert not checked(owner, public_address=wrong)[1], wrong


def test_the_check_looks_into_no_database_elsewhere(owner: Path) -> None:
    put(owner, own_files.API, "RECLAIMRAIL_DATABASE_URL", "postgresql+asyncpg://a:b@db.example/c")
    put(owner, own_files.API, "RECLAIMRAIL_REDIS_URL", "redis://cache.example:6379/0")
    said, ready = checked(owner)
    assert not ready and said.count("is not on this computer. Not looked at") == 2


@pytest.mark.skipif("RECLAIMRAIL_DATABASE_URL" not in os.environ, reason="needs PostgreSQL")
def test_an_empty_table_is_empty_and_a_row_is_not() -> None:
    address = os.environ["RECLAIMRAIL_DATABASE_URL"]
    settings = preflight.FromTheFile(_env_file=None, database_url=address)

    async def play() -> list[str]:
        engine = create_async_engine(address)
        before = await preflight.check_database(settings)
        try:
            async with engine.begin() as connection:
                await connection.execute(text('CREATE TABLE "Run ""check" (id int)'))
            empty = await preflight.check_database(settings)
            async with engine.begin() as connection:
                await connection.execute(text('INSERT INTO "Run ""check" VALUES (1)'))
            full = await preflight.check_database(settings)
        finally:
            async with engine.begin() as connection:
                await connection.execute(text('DROP TABLE IF EXISTS "Run ""check"'))
            await engine.dispose()
        assert empty == before
        return [full.state, full.what]

    state, what = asyncio.run(play())
    assert state == "WRONG" and "not empty" in what


def test_the_owners_own_files_come_back(tmp_path: Path, owner: Path) -> None:
    with pytest.raises(own_files.NotDone, match="already made for a run"):
        own_files.prepare(ACCOUNT, owner)
    own_files.restore(owner)
    old = owner / own_files.API
    old.write_text("RECLAIMRAIL_APP_ENV=mine\n", encoding="utf-8")
    said = "\n".join(own_files.prepare(ACCOUNT, owner))
    made = dotenv_values(old, interpolate=False)
    assert not made["RECLAIMRAIL_RAZORPAY_KEY_ID"] and not made["RECLAIMRAIL_RAZORPAY_KEY_SECRET"]
    assert str(made["RECLAIMRAIL_RAZORPAY_WEBHOOK_SECRET"]) not in said
    own_files.restore(owner)
    assert old.read_text(encoding="utf-8") == "RECLAIMRAIL_APP_ENV=mine\n"
    assert not (owner / own_files.SHOP).exists()

    with pytest.raises(own_files.NotDone, match="your own account ID"):
        own_files.prepare("acc_YOURMERCHANTID", owner)
    Store(owner / FOLDER, TEST_MODE).add("event")
    with pytest.raises(own_files.NotDone, match="earlier run"):
        own_files.prepare(ACCOUNT, owner)


def test_before_the_keys_are_typed_in_the_tools_say_so_in_one_line(
    owner: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    put(owner, own_files.API, "RECLAIMRAIL_RAZORPAY_KEY_ID", "")
    monkeypatch.setenv("SIMULATED_HOSTS", "{}")
    monkeypatch.setenv("SIMULATED_RUN_ROOT", str(owner))
    monkeypatch.setattr(sys, "argv", ["studies.test_mode_run", "answers"])
    assert tools.main() == 2
    said = capsys.readouterr()
    assert said.out == "" and said.err.count("\n") == 1 and "Run 'check'" in said.err


# --- The stand-in, as far as only the rehearsal needs it ---


def test_the_stand_in_pays_a_link_and_gives_money_back(
    opened: tuple[Store, int], tmp_path: Path
) -> None:
    kept, port = opened
    razorpay = PersistentRazorpay(
        tmp_path / "razorpay.json",
        webhook=f"http://127.0.0.1:{port}{capture.PRODUCT}",
        account_id=ACCOUNT,
        secret=PRODUCT_SECRET,
    )
    asked = {"amount": 349_900, "currency": "INR", "reference_id": "rr_" + "b" * 32}
    _, made = razorpay.answer("POST", "/v1/payment_links", asked)
    status, paid = razorpay.answer("POST", "/simulate/links/pay", {"link_id": made["id"]})
    assert status == 200
    assert razorpay.answer("POST", "/simulate/links/pay", {"link_id": made["id"]})[0] == 400
    about = {"payment_id": paid["id"], "amount": 2_468}
    _, refund = razorpay.answer("POST", "/simulate/refunds", about | {"status": "created"})
    assert razorpay.payments[paid["id"]]["amount_refunded"] == 2_468
    razorpay.answer(
        "POST", "/simulate/refunds", about | {"status": "failed", "refund_id": refund["id"]}
    )
    assert razorpay.payments[paid["id"]]["amount_refunded"] == 0
    assert [line["redacted_copy"]["event"] for line in kept.lines()] == [
        "payment.captured",
        "payment_link.paid",
        "refund.created",
        "refund.failed",
    ]
