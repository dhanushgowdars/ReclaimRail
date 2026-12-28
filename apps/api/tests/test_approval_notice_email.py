"""The e-mail transport of notices, against a stand-in server on this computer (AR-16, T-39).

No e-mail leaves. The stand-in answers what the test says, or breaks the line.
"""

import asyncio
import json
import re
import threading
from collections.abc import Iterator
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.integrations.resend.approval_notices import CERTAINLY_REFUSED, EmailNoticeTransport
from app.services.approval_notice_service import (
    PAUSES,
    Delivered,
    NoticeMessage,
    NoticeState,
    SimulatedTransport,
)
from app.services.shop_side_jobs import notice_transport
from tests.test_approval_notices import Desk, a_question
from tests.test_runtime_startup_integration import free_port

KEY, TO = "re_stand_in_key", "asha@shop.example"
TAKEN = (200, b'{"id": "email_1"}')
# The answer is lost after the e-mail was taken.
LOST = (0, b"")
SLOW = (-1, b"")


class MailServer:
    def __init__(self) -> None:
        self.answers: list[tuple[int, bytes]] = []
        self.heard: list[tuple[str, dict[str, str], dict[str, Any]]] = []
        self.sent: dict[str, dict[str, Any]] = {}
        self.let_go = threading.Event()
        mail = self

        class Entry(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                pass

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                mail.heard.append((self.path, dict(self.headers.items()), body))
                status, answer = mail.answers.pop(0) if mail.answers else TAKEN
                if status in {200, 0}:
                    mail.sent.setdefault(self.headers["Idempotency-Key"], body)
                if status == -1:
                    mail.let_go.wait(5)
                if status <= 0:
                    self.connection.close()
                    return
                self.send_response(status)
                if 300 <= status < 400:
                    self.send_header("Location", "/other")
                self.send_header("Content-Length", str(len(answer)))
                self.end_headers()
                self.wfile.write(answer)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Entry)
        self.address = f"http://127.0.0.1:{self.server.server_address[1]}"


@pytest.fixture
def mail(monkeypatch: pytest.MonkeyPatch) -> Iterator[MailServer]:
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    found = MailServer()
    threading.Thread(target=found.server.serve_forever, daemon=True).start()
    yield found
    found.let_go.set()
    found.server.shutdown()
    found.server.server_close()


def transport(address: str, **changes: Any) -> EmailNoticeTransport:
    values = {
        "api_key": KEY,
        "server": address,
        "sender": "ReclaimRail <notices@shop.example>",
        "recipient": TO,
        "timeout_seconds": 2.0,
    }
    return EmailNoticeTransport(**(values | changes))


MESSAGE = NoticeMessage(uuid4(), "One approval waits", "https://ops.example/approvals#secret")


@pytest.mark.asyncio
async def test_one_plain_text_to_the_one_address(mail: MailServer) -> None:
    assert await transport(mail.address).send(MESSAGE) is Delivered.ACCEPTED
    ((path, headers, body),) = mail.heard
    assert path == "/emails" and headers["Authorization"] == f"Bearer {KEY}"
    assert headers["Idempotency-Key"] == f"approval-notice/{MESSAGE.notice_id}"
    # Nothing beside this. No HTML, no copy to anybody, no tag.
    assert body == {
        "from": "ReclaimRail <notices@shop.example>",
        "to": [TO],
        "subject": MESSAGE.subject,
        "text": MESSAGE.text,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        *(((status, b"{}"), Delivered.REFUSED) for status in sorted(CERTAINLY_REFUSED)),
        # It speaks of an earlier e-mail with the same key.
        ((409, b"{}"), Delivered.UNCLEAR),
        ((408, b"{}"), Delivered.UNCLEAR),
        ((500, b"{}"), Delivered.UNCLEAR),
        ((503, b"{}"), Delivered.UNCLEAR),
        # Nobody follows it: the key and the link would go to somebody else.
        ((307, b""), Delivered.UNCLEAR),
        ((200, b"<html>"), Delivered.UNCLEAR),
        ((200, b'{"id": null}'), Delivered.UNCLEAR),
        ((200, b"[]"), Delivered.UNCLEAR),
        ((200, b"x" * 70_000), Delivered.UNCLEAR),
        (LOST, Delivered.UNCLEAR),
        (SLOW, Delivered.UNCLEAR),
    ],
)
async def test_every_answer_is_read_carefully(
    mail: MailServer, answer: tuple[int, bytes], expected: Delivered
) -> None:
    mail.answers = [answer]
    seconds = 0.3 if answer is SLOW else 2.0
    assert await transport(mail.address, timeout_seconds=seconds).send(MESSAGE) is expected
    assert len(mail.heard) == 1


@pytest.mark.asyncio
async def test_without_a_connection_nothing_left() -> None:
    nobody = transport(f"http://127.0.0.1:{free_port()}")
    assert await nobody.send(MESSAGE) is Delivered.REFUSED


@pytest.mark.parametrize(
    "changes",
    [
        {"api_key": ""},
        {"api_key": "two words"},
        {"server": "http://mail.example"},
        {"server": "https://user@mail.example"},
        {"server": ""},
        {"sender": "nobody"},
        {"sender": "A <a@shop.example>, B <b@shop.example>"},
        {"recipient": ""},
        {"recipient": "a@shop.example,b@shop.example"},
        {"recipient": "a@shop.example\nBcc: b@shop.example"},
        {"recipient": "a@shop.example "},
        {"recipient": "Asha <a@shop.example>"},
        {"timeout_seconds": 0},
        {"timeout_seconds": 61},
    ],
)
def test_it_is_made_only_for_exactly_one_address(changes: dict[str, Any]) -> None:
    with pytest.raises(ValueError) as problem:
        transport("https://mail.example", **changes)
    text = str(problem.value)
    assert KEY not in text and "shop.example" not in text and "two words" not in text


def test_no_key_and_no_address_stand_in_a_log() -> None:
    assert repr(transport("https://mail.example")) == "EmailNoticeTransport()"


def desk_with(server: str, **changes: Any) -> Desk:
    return Desk(a_question(), transport=transport(server, **changes))  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_a_clear_no_is_tried_again_with_the_same_key_and_words(mail: MailServer) -> None:
    desk, mail.answers = desk_with(mail.address), [(429, b"{}"), (422, b"{}")]
    await desk.prepare()
    for pause in PAUSES[:2]:
        assert await desk.send() == {NoticeState.WAITING: 1}
        assert await desk.send() == {}, "not before the pause is over"
        desk.now += pause
    assert await desk.send() == {NoticeState.SENT: 1}
    desk.now += timedelta(hours=1)
    assert await desk.send() == {}
    assert len(mail.heard) == 3 and len(mail.sent) == 1
    assert len({(h["Idempotency-Key"], json.dumps(b)) for _, h, b in mail.heard}) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", [LOST, (500, b"{}"), (409, b"{}")])
async def test_a_lost_answer_is_unclear_for_good(
    mail: MailServer, answer: tuple[int, bytes]
) -> None:
    desk, mail.answers = desk_with(mail.address), [answer]
    await desk.prepare()
    assert await desk.send() == {NoticeState.UNCLEAR: 1}
    for _ in range(3):
        desk.now += timedelta(hours=1)
        await desk.prepare()
        assert await desk.send() == {}
    assert len(mail.heard) == 1


@pytest.mark.asyncio
async def test_two_workers_send_one_email(mail: MailServer) -> None:
    desk = desk_with(mail.address)
    await desk.prepare()
    await asyncio.gather(*(desk.send() for _ in range(5)))
    assert len(mail.heard) == 1


@pytest.mark.asyncio
async def test_the_email_tells_no_id_and_no_contact(mail: MailServer) -> None:
    desk = desk_with(mail.address)
    await desk.prepare()
    await desk.send()
    assert desk.question is not None
    ((_, _, body),) = mail.heard
    written = body["subject"] + body["text"]
    assert str(desk.question.approval_id) not in written and "@" not in written
    # The secret part of the link stands behind "#", and only there.
    ((_, secret),) = re.findall(r"(https://ops\.example/approvals)#(\S+)", written)
    assert written.count(secret) == 1


def test_only_the_setting_makes_the_transport_and_it_is_off() -> None:
    """Changed in A5: before, nothing that runs could make it. Now one place can, if told to."""
    app = Path(__file__).parents[1] / "app"
    using = [
        path.name
        for path in app.rglob("*.py")
        if "EmailNoticeTransport" in path.read_text("utf-8") and path.name != "approval_notices.py"
    ]
    assert using == ["shop_side_jobs.py"]
    assert isinstance(notice_transport(Settings(_env_file=None)), SimulatedTransport)  # type: ignore[call-arg]
    chosen = Settings(
        _env_file=None,  # type: ignore[call-arg]
        approval_notice_transport="email",
        approval_notice_email_key=SecretStr(KEY),
        approval_notice_email_server="https://mail.example",
        approval_notice_email_from="notices@shop.example",
        approval_notice_email_to=TO,
    )
    # Without the switch of the notices nothing is made or sent, whatever the transport is.
    assert not chosen.approval_notices_enabled and chosen.approval_notice_problems() == []
    assert isinstance(notice_transport(chosen), EmailNoticeTransport)
    assert KEY not in repr(chosen) and KEY not in str(chosen.model_dump())
