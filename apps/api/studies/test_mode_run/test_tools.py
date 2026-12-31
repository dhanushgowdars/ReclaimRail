"""The tools of the Test Mode run, with invented payloads. Nothing here is a copy of a real one."""

import asyncio
import json
import os
import re
import shutil
import sys
import threading
from collections.abc import Iterator
from contextlib import closing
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
from studies.test_mode_run import answers, capture, look, own_files, preflight, redaction, verify
from studies.test_mode_run.store import FOLDER, SIMULATED, TEST_MODE, Store, kind_of
from tests.simulated_razorpay import signed

sys.path.insert(0, str(own_files.ROOT))

from demo.razorpay import PersistentRazorpay  # noqa: E402

from tests.test_purchase_recovery_integration import AMOUNT, Shop, shop  # noqa: E402

__all__ = ["shop"]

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


FAILED_AT = 1_798_711_536  # 31 December 2026, 10:05:36 UTC


def refund(number: int = 1, **changed: Any) -> dict[str, Any]:
    return {
        "id": f"rfnd_Invented{number:06}",
        "entity": "refund",
        "payment_id": "pay_Invented000001",
        "amount": 2_468,
        "currency": "INR",
        "notes": [],
        "receipt": None,
        "acquirer_data": {"rrn": "123456789012"},
        "created_at": FAILED_AT - 60,
        "status": "processed",
        "speed_requested": "normal",
        "speed_processed": "normal",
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


# As Razorpay's documentation shows it: "#" and the number of the link without "plink_".
NAMED = "#Invented000001"


def test_a_payment_names_its_link_by_label_and_nothing_of_the_text_is_kept(tmp_path: Path) -> None:
    kept = Store(tmp_path, TEST_MODE)
    copy = redaction.entity(payment(description=NAMED), kept.label)
    assert copy["description"] == "#L1"
    assert kept.known()["L1"] == "plink_Invented000001"
    # Later the link itself comes, and has the same label.
    assert kept.label(link()["id"]) == "L1"
    assert redaction.entity(payment(description="#QflcnnZqCekuvL"), kept.label)["description"] == (
        "#L2"
    )
    # Only of a payment, and only where somebody can give a label.
    assert redaction.entity(link(description=NAMED), kept.label)["description"] == redaction.REMOVED
    assert redaction.entity(payment(description=NAMED))["description"] == redaction.REMOVED
    assert set(kept.known()) == {"L1", "L2"}


@pytest.mark.parametrize(
    "description",
    [
        *("someone@example.com", "#someone@example", "+919812345678", "#+919812345678"),
        # Fourteen digits, small letters or capital letters are no number of Razorpay.
        *("#00919812345678", "#inventedperson", "#INVENTEDPERSON", "#invented000001"),
        *("Invented Person", "#Invented Person", "#Invented_Perso", "#Invented-Perso"),
        *("#QflcnnZqCekuv", "#QflcnnZqCekuvLL", "QflcnnZqCekuvL", "##QflcnnZqCekuvL"),
        *("#QflcnnZqCekuvL\n", "\n#QflcnnZqCekuvL", "#Qflcnn\nZqCekuv", " #QflcnnZqCekuvL"),
        *("#QflcnnZqCekuvL ", "Shirt #QflcnnZqCekuvL", "#QflcnnZqCekuvL for Invented Person"),
        *("#QflcnnZqCekuvL #QflcnnZqCekuvM", "#QflcnnZqCekuvL,9812345678"),
        # Letters and digits of other alphabets, and a letter that only looks like a Latin one.
        *(
            "#Qflcnn\u0416qCekuvL",
            "#QflcnnZqCekuv\u0661",
            "#QflcnnZqCekuv\u0430",
            "#\uff31flcnnZqCekuvL",
        ),
        *(["#QflcnnZqCekuvL"], {"#QflcnnZqCekuvL": 1}, 14),
    ],
)
def test_any_other_description_stays_hidden_and_gets_no_label(
    tmp_path: Path, description: Any
) -> None:
    kept = Store(tmp_path, TEST_MODE)
    copy = redaction.entity(payment(description=description), kept.label)
    assert copy["description"] == redaction.REMOVED
    assert kept.known() == {}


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


def test_the_door_knows_the_link_from_the_text_of_the_payment(tmp_path: Path) -> None:
    kept = Store(tmp_path / "kept", TEST_MODE)
    nobody = {capture.PRODUCT: capture.Way("product", "127.0.0.1:9", PRODUCT_SECRET)}
    door = capture.Door(kept, nobody, ACCOUNT)
    paid = payment(description=NAMED, amount_refunded=0)
    headers, body = signed("payment", "captured", paid, ACCOUNT, PRODUCT_SECRET)
    assert "its text names link L1" in door.take(capture.PRODUCT, headers, body)[1]
    headers, body = signed("payment_link", "paid", link(), ACCOUNT, PRODUCT_SECRET, payment=paid)
    door.take(capture.PRODUCT, headers, body)
    first, second = kept.lines()
    assert first["redacted_copy"]["payload"]["payment"]["description"] == "#L1"
    assert second["labels"]["payment_link"] == "L1"
    assert NAMED[1:] not in kept.evidence.read_text("utf-8")
    said = "\n".join(answers.answers(kept.lines()))
    assert "payment, event: description filled in 1 of 1: #L1" in said
    assert "payment, event: description names this link (L1) in 1 of 1" in said
    assert "payment, answer: description names this link NOT SEEN" in said


# --- The questions ---


class Answering(httpx2.AsyncClient):
    replies: dict[str, tuple[int, Any]] = {}
    asked: list[str] = []
    headers_of_razorpay: dict[str, str] = {}

    def __init__(self, **options: Any) -> None:
        def answer(request: httpx2.Request) -> httpx2.Response:
            assert request.method == "GET"
            self.asked.append(request.url.path)
            status, body = self.replies[request.url.path]
            return httpx2.Response(status, json=body, headers=self.headers_of_razorpay)

        super().__init__(**options, transport=httpx2.MockTransport(answer))


@pytest.fixture
def asking(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Store, Any]:
    monkeypatch.setattr(Answering, "asked", [])
    monkeypatch.setattr(Answering, "replies", {})
    monkeypatch.setattr(Answering, "headers_of_razorpay", {})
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


def test_a_look_at_a_payment_keeps_total_list_and_times(asking: tuple[Store, Any]) -> None:
    kept, settings = asking
    kept.label("pay_Invented000001")
    Answering.headers_of_razorpay = {"Date": "Thu, 31 Dec 2026 10:05:36 GMT"}
    Answering.replies = {
        "/v1/payments/pay_Invented000001": (
            200,
            payment(amount_refunded=2_468, description=NAMED),
        ),
        "/v1/payments/pay_Invented000001/refunds": (
            200,
            {"entity": "collection", "count": 1, "items": [refund(status="pending")]},
        ),
    }
    said = look.ask(kept, settings, "P1", "later")
    assert "returned in all Rs 24.68" in said[0] and "pending Rs 24.68" in said[1]
    answered = [line for line in kept.lines() if line["what"] == "answer"]
    assert [line["path"].rpartition("/")[2] for line in answered] == ["...", "refunds", "..."]
    assert {line["look"] for line in answered} == {1}
    assert answered[0]["redacted_copy"]["description"] == "#L1"
    assert {line["moment"] for line in answered} == {"later"}
    assert {line["their_time"] for line in answered} == {"2026-12-31T10:05:36+00:00"}
    assert answered[1]["redacted_copy"]["items"] == [
        {
            "id": "rfnd_***000001",
            "entity": "refund",
            "payment_id": "pay_***000001",
            "amount": 2_468,
            "currency": "INR",
            "status": "pending",
            "speed_requested": "normal",
            "speed_processed": "normal",
            "created_at": FAILED_AT - 60,
            "notes": [],
            "other fields, not copied": ["acquirer_data"],
        }
    ]
    assert kept.known()["R1"] == "rfnd_Invented000001"
    read = "\n".join(answers.answers(kept.lines()))
    assert read.count("10:05:36 UTC  answer, later: Rs 24.68, holds rfnd_***000001") == 2
    assert not any(leak in kept.evidence.read_text() for leak in LEAKS)
    # The next look is another one. A time that cannot be read is no time.
    Answering.headers_of_razorpay = {"Date": "soon"}
    look.ask(kept, settings, "P1", None)
    assert (kept.lines()[-1]["look"], kept.lines()[-1]["their_time"]) == (4, None)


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
    about = {"id": "rfnd_Invented0001", "payment_id": "pay_Invented000001", "amount": 2_468}
    event(
        kept,
        "refund.created",
        payment=payment(amount_refunded=1_000),
        refund=about | {"status": "pending"},
    )
    said = "\n".join(answers.answers(kept.lines()))
    assert "or one that nobody named: Rs 10.00" in said
    assert "the total after a failed refund: NOT SEEN" in said
    event(
        kept,
        "refund.failed",
        payment=payment(amount_refunded=last),
        refund=about | {"status": "failed"},
    )
    assert expected in "\n".join(answers.answers(kept.lines()))


def told(kept: Store, kind: str, second: int, total: int, about: dict[str, Any]) -> None:
    """An event about a refund, this many seconds after the failure."""
    raw = {
        "event": f"refund.{kind}",
        "created_at": FAILED_AT + second,
        "payload": {
            "payment": {"entity": payment(amount_refunded=total)},
            "refund": {"entity": about},
        },
    }
    kept.add("event", to="product", redacted_copy=redaction.event(raw))


def looked(
    kept: Store,
    number: int,
    second: int,
    moment: str,
    totals: tuple[int, int],
    *listed: dict[str, Any],
) -> None:
    """The three answers of one look."""
    for body in (
        payment(amount_refunded=totals[0]),
        {"items": list(listed)},
        payment(amount_refunded=totals[1]),
    ):
        answered(kept, number, moment, body, asked=second, came=second, their=int(second))


def answered(
    kept: Store,
    number: int | None,
    moment: str,
    body: dict[str, Any],
    *,
    asked: float,
    came: float,
    their: int | None,
    label: str = "P1",
) -> None:
    """One question and its answer. ``their``: the second that Razorpay named, if it named one.
    ``number``: None as in an older version of the tool."""

    def at(second: float) -> str:
        return datetime.fromtimestamp(FAILED_AT + second, UTC).isoformat()

    about = {"label": label, "moment": moment} | ({} if number is None else {"look": number})
    kept.add("question", at=at(asked), **about)
    kept.add(
        "answer",
        at=at(came),
        status=200,
        their_time=None if their is None else at(their),
        redacted_copy=redaction.answer(body),
        **about,
    )


def said_about(kept: Store, *verified: dict[str, Any]) -> str:
    return "\n".join(answers.answers(kept.lines(), list(verified)))


def test_two_refunds_side_by_side_are_told_apart_in_every_total(tmp_path: Path) -> None:
    kept = Store(tmp_path, TEST_MODE)
    small = refund(1, amount=19_900, status="pending", created_at=FAILED_AT)
    large = refund(2, amount=30_000, status="pending", created_at=FAILED_AT + 4)
    told(kept, "created", 0, 19_900, small)
    looked(kept, 1, 5, "during", (19_900, 19_900), small, large)
    # It comes late. Its own time puts it in its place.
    told(kept, "created", 4, 19_900, large)
    told(kept, "processed", 9, 49_900, small | {"status": "processed"})
    told(kept, "processed", 12, 49_900, large | {"status": "processed"})
    said = said_about(kept)
    one, other = "rfnd_***000001", "rfnd_***000002"
    assert f"refund {one} of Rs 199.00, made 10:05:36: seen as pending, processed" in said
    assert f"10:05:40 UTC  event refund.created: Rs 199.00, holds {one}\n" in said
    assert f"10:05:48 UTC  event refund.processed: Rs 499.00, holds {one} and {other}" in said
    assert f"{one} and {other} open side by side: yes" in said
    assert "a total with only one of these two, after both were made: seen 3 times" in said
    assert "or one that nobody named: none in what was seen" in said
    assert said.index("10:05:40 UTC") < said.index("10:05:41 UTC") < said.index("10:05:45 UTC")
    assert "NOT SEEN: no failed refund" in said


def test_a_total_from_the_second_of_the_other_refund_proves_nothing(tmp_path: Path) -> None:
    kept = Store(tmp_path, TEST_MODE)
    told(kept, "created", 0, 19_900, refund(1, amount=19_900, created_at=FAILED_AT))
    told(kept, "created", 0, 49_900, refund(2, amount=30_000, created_at=FAILED_AT))
    said = said_about(kept)
    assert "after both were made: NOT SEEN. Of 1 more it cannot be said: too close in time" in said


@pytest.mark.parametrize(
    ("ended", "expected"),
    [(3, "NOT SEEN, one had ended before"), (4, "cannot be said"), (5, "yes")],
)
def test_two_refunds_were_side_by_side_only_if_the_times_say_so(
    tmp_path: Path, ended: int, expected: str
) -> None:
    kept = Store(tmp_path, TEST_MODE)
    told(kept, "processed", ended, 19_900, refund(1, amount=19_900, created_at=FAILED_AT))
    told(kept, "processed", 9, 49_900, refund(2, amount=30_000, created_at=FAILED_AT + 4))
    assert f"open side by side: {expected}" in said_about(kept)


def test_equal_refunds_are_not_told_apart(tmp_path: Path) -> None:
    kept = Store(tmp_path, TEST_MODE)
    told(kept, "failed", 0, 2_468, refund(1, status="failed"))
    told(kept, "processed", 2, 2_468, refund(2))
    looked(kept, 1, 5, "after", (2_468, 2_468), refund(1, status="failed"), refund(2))
    said = said_about(kept)
    assert "it can be explained with and without the refund that failed" in said
    assert "whether list and total agree cannot be said: more than one mix" in said
    assert "NOT SEEN in 2 answers. That does not say that it never happens" in said
    assert "What 2 of them hold cannot be said" in said


@pytest.mark.parametrize(
    ("totals", "state", "expected"),
    [
        ((0, 0), "failed", "list and total agree"),
        ((2_468, 2_468), "failed", "DO NOT AGREE: rfnd_***000001 failed and is in it"),
        ((0, 0), "processed", "DO NOT AGREE: rfnd_***000001 is processed and is not in it"),
        ((0, 0), "pending", "agree; rfnd_***000001 (pending) is not in it"),
        ((2_468, 2_468), "pending", "agree; rfnd_***000001 (pending) is in it"),
        ((2_468, 0), "failed", "cannot be said: the total changed to Rs 0.00 while we asked"),
        ((1_000, 1_000), "failed", "DO NOT AGREE: no mix of whole refunds makes this total"),
    ],
)
def test_list_and_total_are_compared_and_doubt_is_said(
    tmp_path: Path, totals: tuple[int, int], state: str, expected: str
) -> None:
    kept = Store(tmp_path, TEST_MODE)
    told(kept, "failed", 0, 0, refund(status="failed"))
    looked(kept, 1, 40, "after", totals, refund(status=state))
    line = next(line for line in said_about(kept).splitlines() if "look 'after'" in line)
    assert "0:40 after the failure" in line and line.endswith(expected), line


def own_question(second: float, total: int) -> dict[str, Any]:
    at = datetime.fromtimestamp(FAILED_AT + second, UTC)
    return {
        "heard_at": at.isoformat(timespec="milliseconds"),
        "asked_by_us": True,
        "redacted_copy": {"payload": {"payment": {"amount_refunded": total}}},
    }


def verified(*words: dict[str, Any]) -> dict[str, Any]:
    return {
        "at": "2026-12-31T10:20:00+00:00",
        "kind": TEST_MODE,
        "purchases": [
            {
                "verdict": "cannot_be_checked",
                "findings": ["newest_answer_may_be_old"],
                "refunds": [{"id": "pay_***000001", "words": list(words)}],
            }
        ],
    }


def test_what_was_asked_around_a_failure_is_shown_with_its_times(tmp_path: Path) -> None:
    kept = Store(tmp_path, TEST_MODE)
    told(kept, "created", -60, 2_468, refund(status="pending"))
    looked(kept, 1, -70, "before", (0, 0))
    looked(kept, 2, -50, "during", (2_468, 2_468), refund(status="pending"))
    told(kept, "failed", 0, 0, refund(status="failed"))
    # Razorpay names whole seconds. In the same one nobody knows which was first.
    looked(kept, 3, 0, "after", (2_468, 2_468), refund(status="pending"))
    looked(kept, 4, 3, "after", (0, 0), refund(status="failed"))
    said = said_about(kept)
    assert "failed at 10:05:36 UTC, says the event" in said
    assert "look 'before', 1:10 before the failure: total Rs 0.00, list: empty" in said
    assert "look 'after', 0:00 from the failure, which was first cannot be said" in said
    assert "0:03 after the failure: total Rs 0.00, list: rfnd_***000001 failed" in said
    assert "(T-174): NOT SEEN in 2 answers" in said
    assert "Whether 2 more were asked for after it cannot be said" in said
    assert "5 minutes after the failure (T-173): NOT SEEN" in said
    assert "ReclaimRail's own questions: NOT SEEN, run 'verify' first" in said

    looked(kept, 5, 361, "later", (0, 0), refund(status="failed"))
    said = said_about(kept, verified(own_question(0.4, 2_468), own_question(20, 2_468)))
    assert "(T-173): yes, the last total was Rs 0.00" in said
    assert "question began, 0:00 from the failure, which was first cannot be said" in said
    assert "question began, 0:20 after the failure: total Rs 24.68, holds rfnd_***000001" in said
    assert "(T-174): 1 of 5, the last one at least 20 s after it" in said
    assert "10:20:00 UTC  verify: cannot_be_checked (newest_answer_may_be_old)" in said


def test_without_the_time_of_a_failure_or_of_razorpay_no_order_is_claimed(tmp_path: Path) -> None:
    kept = Store(tmp_path / "one", TEST_MODE)
    looked(kept, 1, 5, "after", (0, 0), refund(status="failed"))
    assert "when it failed: NOT SEEN, no event refund.failed" in said_about(kept)

    kept = Store(tmp_path / "two", TEST_MODE)
    told(kept, "failed", 0, 0, refund(status="failed"))
    said = said_about(kept, verified(own_question(60, 2_468)))
    assert "of this computer and of Razorpay: NOT SEEN" in said
    assert "1:00 from the failure, which was first cannot be said: total Rs 24.68" in said
    assert "(T-174): NOT SEEN in 0 answers" in said


def test_open_side_by_side_is_only_said_if_an_end_or_a_list_shows_it(tmp_path: Path) -> None:
    kept = Store(tmp_path, TEST_MODE)
    small = refund(1, amount=19_900, status="pending", created_at=FAILED_AT)
    large = refund(2, amount=30_000, status="pending", created_at=FAILED_AT + 3 * 3600)
    told(kept, "created", 0, 19_900, small)
    told(kept, "created", 3 * 3600, 49_900, large)
    # The end of the first may have been hours before, and its event was lost.
    assert "open side by side: cannot be said" in said_about(kept)
    looked(kept, 1, 3 * 3600 + 5, "during", (49_900, 49_900), small, large)
    assert "open side by side: yes" in said_about(kept)
    # An event says the opposite of the list.
    told(kept, "processed", 60, 19_900, small | {"status": "processed"})
    assert "open side by side: cannot be said" in said_about(kept)


def test_a_total_that_was_read_a_moment_late_is_no_part_of_a_refund(tmp_path: Path) -> None:
    kept = Store(tmp_path, TEST_MODE)
    one = refund(1, amount=19_900, created_at=FAILED_AT)
    told(kept, "created", 0, 49_900, one)
    told(kept, "created", 4, 49_900, refund(2, amount=30_000, created_at=FAILED_AT + 4))
    said = said_about(kept)
    assert "or one that nobody named: none in what was seen" in said
    assert (
        "10:05:36 UTC  event refund.created: Rs 499.00, holds rfnd_***000001 and rfnd_***000002 "
        "(made shortly after)" in said
    )
    # A minute is more than a moment.
    kept = Store(tmp_path / "later", TEST_MODE)
    told(kept, "created", 0, 49_900, one)
    told(kept, "created", 60, 49_900, refund(2, amount=30_000, created_at=FAILED_AT + 60))
    said = said_about(kept)
    assert "what it holds cannot be said: only a refund that was made later would fit" in said
    assert "or one that nobody named: none in what was seen" in said


@pytest.mark.parametrize(
    ("asked", "expected"),
    [
        (-0.5, "(T-174): NOT SEEN in 0 answers"),
        # The failure is a whole second, so half a second is not certainly after it.
        (0.5, "(T-174): NOT SEEN in 0 answers"),
        (1.0, "(T-174): 1 of 1, the last one at least 1 s after it"),
    ],
)
def test_only_a_question_that_left_after_the_failure_shows_an_old_answer(
    tmp_path: Path, asked: float, expected: str
) -> None:
    kept = Store(tmp_path, TEST_MODE)
    told(kept, "failed", 0, 0, refund(status="failed"))
    body = payment(amount_refunded=2_468)
    answered(kept, 1, "after", body, asked=asked, came=2.0, their=2)
    said = said_about(kept)
    assert expected in said
    assert ("Whether 1 more were asked for after it cannot be said" in said) is (asked < 1)
    assert ("which was first cannot be said: total Rs 24.68" in said) is (asked < 1)


def test_a_total_that_changes_within_a_look_is_told_with_its_end(tmp_path: Path) -> None:
    kept = Store(tmp_path, TEST_MODE)
    told(kept, "failed", 0, 2_468, refund(status="failed"))
    looked(kept, 1, 400, "later", (2_468, 0), refund(status="failed"))
    said = said_about(kept)
    assert "(T-173): yes, the last total was Rs 0.00. It changed while we asked" in said
    assert "after the failure: total Rs 24.68, then Rs 0.00, list" in said
    assert "(T-174): 1 of 2, the last one at least 400 s after it" in said


def test_every_verify_counts_and_each_stored_answer_once(tmp_path: Path) -> None:
    kept = Store(tmp_path, TEST_MODE)
    told(kept, "failed", 0, 0, refund(status="failed"))
    # So that the clocks can be compared.
    looked(kept, 1, 3, "after", (0, 0), refund(status="failed"))
    first = verified(own_question(20, 2_468), own_question(40, 0))
    second = verified(own_question(40, 0))
    # The same payment also stands in another purchase.
    second["purchases"] *= 2
    said = said_about(kept, first, second)
    assert said.count("ReclaimRail's own question began") == 2
    assert "(T-174): 1 of 4, the last one at least 20 s after it" in said


def test_without_the_time_of_razorpay_a_look_is_not_put_beside_a_refund(tmp_path: Path) -> None:
    """The clock of this computer is a minute ahead: the look came 30 seconds before R2."""
    small = refund(1, amount=19_900, created_at=FAILED_AT)
    large = refund(2, amount=30_000, created_at=FAILED_AT + 100)
    body = payment(amount_refunded=19_900)
    kept = Store(tmp_path, TEST_MODE)
    told(kept, "created", 0, 19_900, small)
    told(kept, "created", 100, 49_900, large)
    answered(kept, 1, "during", body, asked=130, came=130.2, their=None)
    said = said_about(kept)
    assert "after both were made: NOT SEEN. Of 1 more it cannot be said" in said
    assert "10:07:46 UTC (clock of this computer)  answer, during: Rs 199.00" in said
    # Another look shows how far the clocks are apart. Then it was before.
    answered(kept, 4, "during", body, asked=80, came=80.2, their=20)
    assert "after both were made: NOT SEEN\n" in said_about(kept)


def test_answers_that_do_not_name_their_look_are_not_mixed(tmp_path: Path) -> None:
    kept = Store(tmp_path, TEST_MODE)
    told(kept, "failed", 0, 0, refund(status="failed"))
    other = {"id": "pay_Invented000002", "amount_refunded": 5_000}
    for number, label, body in (
        (None, "P1", payment(amount_refunded=0)),
        (None, "P2", payment(**other)),
        # Two windows at the same moment give both looks one number.
        (7, "P1", payment(amount_refunded=0)),
        (7, "P2", payment(**other)),
        (7, "P1", {"items": [refund(status="failed")]}),
        (7, "P1", payment(amount_refunded=0)),
    ):
        answered(kept, number, "after", body, asked=9, came=9, their=9, label=label)
    said = said_about(kept)
    assert said.count("look 'after'") == 1
    assert "total Rs 0.00, list: rfnd_***000001 failed. list and total agree" in said
    assert "Rs 50.00" not in said
    assert "2 answers do not name their look, so their lists and totals cannot be compared" in said


def test_a_total_from_before_a_failure_that_only_an_answer_shows_is_not_the_last_word(
    tmp_path: Path,
) -> None:
    kept = Store(tmp_path, TEST_MODE)
    looked(kept, 1, 5, "during", (2_468, 2_468), refund(status="pending"))
    failed = refund(status="failed")
    answered(kept, 4, "after", failed, asked=60, came=60, their=60, label="R1")
    said = said_about(kept)
    assert "still contains" not in said
    assert "failed refund: NOT SEEN, no total is certainly from after it" in said
    answered(kept, 5, "after", payment(amount_refunded=2_468), asked=60.1, came=60.2, their=60)
    assert "the last total, Rs 24.68, still contains the refund that failed" in said_about(kept)


def test_two_totals_close_in_time_have_no_last_one(tmp_path: Path) -> None:
    kept = Store(tmp_path, TEST_MODE)
    told(kept, "failed", 0, 0, refund(status="failed"))
    looked(kept, 1, 3, "after", (2_468, 2_468), refund(status="failed"))
    assert "which total after a failed refund is the last cannot be said" in said_about(kept)
    looked(kept, 4, 60, "after", (0, 0), refund(status="failed"))
    assert "the last total, Rs 0.00, can be explained without" in said_about(kept)


@pytest.mark.parametrize("said", [None, "", "soon", "Fri, 31 Dec 9999 23:59:59 -1400"])
def test_a_time_that_cannot_be_read_is_no_time(said: str | None) -> None:
    assert look.their_time(said) is None


def test_a_name_from_a_text_is_never_asked_for(asking: tuple[Store, Any]) -> None:
    kept, settings = asking
    # It has the form of a number of Razorpay, and a person may have written it.
    gift = payment(description="#JohnSmithGift1")
    assert redaction.entity(gift, kept.label_of_text)["description"] == "#L1"
    with pytest.raises(look.NotAsked, match="only in the text of a payment"):
        look.ask(kept, settings, "L1", None)
    assert Answering.asked == [] and kept.lines() == []
    # Once Razorpay itself shows the link, it is one.
    assert kept.label("plink_JohnSmithGift1") == "L1"
    assert kept.label_of_text("plink_JohnSmithGift1") == "L1"
    assert (len(kept.known()), kept.only_in_a_text()) == (1, set())
    Answering.replies = {"/v1/payment_links/plink_JohnSmithGift1": (200, link())}
    look.ask(kept, settings, "L1", None)
    assert len(Answering.asked) == 1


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
        ("shop", "TEST_INBOX", "", "a test inbox"),
        ("shop", "PAY_PAGE_URL", "http://127.0.0.1:3001", "the page for payments of the product"),
        ("api", "ORIGINAL_ORDER_MINIMUM_MINUTES_LEFT", "20", "MINUTES_LEFT must be 15"),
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


@pytest.mark.usefixtures("no_databases")
def test_a_shop_with_letters_or_orders_of_an_earlier_run_is_not_ready(owner: Path) -> None:
    folder = (owner / own_files.SHOP).parent
    for old in (folder / own_files.INBOX / "A-1001-0.eml", folder / "test-mode-run.sqlite3"):
        old.parent.mkdir(parents=True, exist_ok=True)
        old.touch()
        said, ready = checked(owner)
        assert not ready and said.count("WRONG") == 1, said
        old.unlink()
    assert checked(owner)[1]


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


def test_the_rehearsal_finds_the_databases_of_this_computer(owner: Path) -> None:
    from studies.test_mode_run.rehearsal import own_databases

    put(owner, ".env", "POSTGRES_PASSWORD", "a@b/c")
    database, redis = own_databases(owner)
    assert database == "postgresql+asyncpg://reclaimrail:a%40b%2Fc@127.0.0.1:5432/postgres"
    assert redis == "redis://127.0.0.1:6379/14"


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


# --- Do ledger, receipts and shop agree? ---


def purchase(**changed: Any) -> dict[str, Any]:
    receipt = {
        "kind": "recovered",
        "stage": "closed",
        "sha256": "a" * 64,
        "integrity": "valid",
        "newest": True,
        "the_shop_holds_this_hash": True,
    }
    return {
        "purchase": "A-1001",
        "verdict": "matches",
        "findings": [],
        "paid_minor": 49_900,
        "returned_minor": 0,
        "credited_minor": 49_900,
        "ledger": {"recovered": [49_900]},
        "case": {"is": "recovered", "because": None},
        "receipts": [receipt | changed.pop("receipt", {})],
        "shop_receipt_sha256": "a" * 64,
        "deliveries": 1,
        "letters": [{"state": "sent", "at": 100}],
        "customer_wrote": [],
    } | changed


STOPPED = {
    "at": 90,
    "contact_stopped": True,
    "payment_checked_again": False,
    "waits_for_a_person": False,
}


@pytest.mark.parametrize(
    ("changed", "named"),
    [
        ({}, None),
        ({"returned_minor": 49_900, "ledger": {}}, None),
        ({"verdict": "cannot_be_checked", "findings": ["newest_answer_may_be_old"]}, None),
        ({"customer_wrote": [STOPPED | {"at": 110}]}, None),
        ({"receipt": {"newest": False, "integrity": "modified_or_inconsistent"}}, None),
        ({"verdict": "difference", "findings": ["credit_missing"]}, "credit_missing"),
        ({"ledger": {"recovered": [49_900, 49_900]}}, "more than once"),
        ({"ledger": {}}, "another amount"),
        # A second payment was given back, not the one that came through us.
        ({"paid_minor": 99_800, "returned_minor": 49_900}, None),
        ({"returned_minor": 2_468}, "another amount"),
        ({"receipt": {"integrity": "modified_or_inconsistent"}}, "was changed"),
        ({"receipt": {"the_shop_holds_this_hash": False}}, "that is not here"),
        ({"letters": [{"state": "sent", "at": 1}, {"state": "unclear", "at": 2}]}, "more than one"),
        ({"customer_wrote": [STOPPED]}, "after the customer's stop"),
        ({"paid_minor": 0, "credited_minor": 0, "ledger": {}}, "without a payment"),
    ],
)
def test_what_must_never_be_is_named(changed: dict[str, Any], named: str | None) -> None:
    found = verify.problems(purchase(**changed))
    assert (found == []) if named is None else any(named in each for each in found), found


def test_requests_are_counted_by_kind_and_without_names(tmp_path: Path) -> None:
    log = tmp_path / "worker.err.log"
    ask = '2026-12-31 05:19:56,091 INFO httpx2 HTTP Request: {} https://{}/v1/{} "HTTP/1.1 {} X"\n'
    log.write_text(
        ask.format("GET", "api.razorpay.com", "orders/order_Invented000001/payments", 200)
        + ask.format("GET", "api.razorpay.com", "orders/order_Invented000002/payments", 429)
        + ask.format("GET", "api.razorpay.com", "payment_links?reference_id=rr_1", 200)
        + ask.format("POST", "127.0.0.1:8100", "messages", 200)
        + "a line of something else\n",
        encoding="utf-8",
    )
    assert verify.requests([log]) == (
        {"GET orders/.../payments": 2, "GET payment_links": 1},
        1,
    )


@pytest.mark.skipif("RECLAIMRAIL_DATABASE_URL" not in os.environ, reason="needs PostgreSQL")
def test_the_result_is_kept_beside_the_evidence_and_nothing_else_changes(
    owner: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The whole command. The shop has one order, and ReclaimRail has not heard of it."""
    put(owner, own_files.API, "RECLAIMRAIL_DATABASE_URL", os.environ["RECLAIMRAIL_DATABASE_URL"])
    shop = preflight._sample_shop()
    names = dotenv_values(owner / own_files.SHOP, interpolate=False)
    place = (owner / own_files.SHOP).parent / str(names["SAMPLE_SHOP_DATABASE"])
    config = shop.Config.from_environment(
        {name: value or "" for name, value in names.items()}
        | {
            "SAMPLE_SHOP_DATABASE": str(place),
            "SAMPLE_SHOP_TEST_INBOX": str(owner / "letters"),
        }
    )
    with closing(shop.Shop(config)._connect()) as db, db:
        db.execute(
            "INSERT INTO orders (page_key, amount_minor, currency, may_be_contacted)"
            " VALUES ('k', 49900, 'INR', 1)"
        )
        db.execute("INSERT INTO fulfilments VALUES (1, 'paid', 'pay_Invented000001', 5)")
    before = place.read_bytes()
    assert verify.of_shop(place) == {"A-1001": {"deliveries": 1, "letters": [], "receipt": None}}
    assert place.read_bytes() == before
    assert verify.of_shop(owner / "nothing.sqlite3") == {}

    monkeypatch.setenv("SIMULATED_HOSTS", "{}")
    monkeypatch.setenv("SIMULATED_RUN_ROOT", str(owner))
    monkeypatch.setattr(sys, "argv", ["studies.test_mode_run", "verify"])
    assert tools.main() == 0
    assert "No problem in 0 purchases" in capsys.readouterr().out
    (kept,) = (owner / FOLDER).glob("verify-*.json")
    assert json.loads(kept.read_text("utf-8"))["kind"] == SIMULATED


@pytest.mark.asyncio
@pytest.mark.skipif("RECLAIMRAIL_DATABASE_URL" not in os.environ, reason="needs PostgreSQL")
async def test_the_answers_to_the_products_own_questions_are_kept(
    shop: Shop, tmp_path: Path
) -> None:
    """The clean-up of the run deletes the database, and nothing else holds these answers."""
    # Not above: it starts the application, and on the owner's computer `prepare` has already made
    # its settings, still without the keys.
    from tests.test_reconciliation_integration import on_the_link_and_the_refund_failed

    await on_the_link_and_the_refund_failed(shop)
    settings = preflight.FromTheFile(
        _env_file=None,
        database_url=os.environ["RECLAIMRAIL_DATABASE_URL"],
        razorpay_account_id=shop.account_id,
    )
    name = shop.payment_id("link")
    (row,) = [
        each for each in await verify.of_product(settings, {"P1": name}, {}) if each["refunds"]
    ]
    assert row["findings"] == ["newest_answer_may_be_old"]
    (about,) = row["refunds"]
    assert (about["payment"], about["id"]) == ("P1", redaction.short(name))
    assert about["stored"] == {
        "returned_minor": 0,
        "started_minor": 0,
        "unclear_minor": 0,
        "unclear_reason": None,
        "newest_total_minor": 0,
    }
    words = [
        (
            each["asked_by_us"],
            each["redacted_copy"]["event"],
            each["redacted_copy"]["payload"]["payment"].get("amount_refunded"),
        )
        for each in about["words"]
    ]
    assert words[-3:] == [
        (False, "refund.processed", AMOUNT),
        (False, "refund.failed", 0),
        (True, "payment.captured", 0),
    ]
    assert all(each["state"] == "processed" for each in about["words"])
    # The invented name has not the form of a real one, so it is hidden in every word.
    assert name not in json.dumps(about["words"]) and shop.account_id not in json.dumps(row)

    row["problems"] = verify.problems(row)
    kept = Store(tmp_path, TEST_MODE)
    result = {"at": "2026-12-31T10:20:00+00:00", "kind": TEST_MODE, "purchases": [row]}
    (tmp_path / "verify-20261231T102000Z.json").write_text(json.dumps(result), encoding="utf-8")
    assert verify.kept_results(kept) == [result]
    said = "\n".join(
        verify.lines_of(result | {"requests_to_razorpay_in_the_logs": {}, "too_many_requests": 0})
    )
    assert "payment P1: stored as returned Rs 0.00" in said
    assert "1 new answers to our own questions" in said


def test_a_database_elsewhere_is_not_looked_at(owner: Path, tmp_path: Path) -> None:
    put(owner, own_files.API, "RECLAIMRAIL_DATABASE_URL", "postgresql+asyncpg://a:b@db.example/c")
    settings = preflight.FromTheFile(_env_file=owner / own_files.API)
    with pytest.raises(look.NotAsked, match="not on this computer"):
        asyncio.run(verify.verify(Store(tmp_path / "kept", TEST_MODE), settings, owner))


def test_the_runbook_names_only_commands_that_exist() -> None:
    runbook = (own_files.ROOT / "docs/product/TEST-MODE-RUN.md").read_text(encoding="utf-8")
    named = re.findall(r"^\s*uv run python -m studies\.test_mode_run (.+)$", runbook, re.MULTILINE)
    assert {line.split()[0] for line in named} == {
        *("prepare", "check", "door", "reopen", "look", "verify", "answers", "restore"),
    }
    for line in named:
        tools.parse(line.split())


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
