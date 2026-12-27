"""Razorpay's downtime notices in the published forms. Every answer here is made up by the test."""

import base64
import json
from datetime import UTC, datetime
from typing import Any

import httpx2
import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.domain.incidents.downtime import (
    DowntimeSeverity,
    DowntimeStatus,
    Instrument,
    Match,
    NoticeOrigin,
    match_payment,
)
from app.integrations.razorpay.downtimes import (
    DOWNTIME_EVENTS,
    DowntimeReadError,
    DowntimeUnreadableError,
    RazorpayDowntimeClient,
    create_downtime_client,
    rail_of_payment,
    read_downtime,
    read_downtime_event,
)
from app.integrations.razorpay.webhooks import RazorpayWebhookEnvelope, parse_webhook_envelope

NOW = datetime(2026, 12, 27, 9, tzinfo=UTC)
TEST_MODE = NoticeOrigin.PROVIDER_TEST_MODE


def entity(**changes: object) -> dict[str, Any]:
    """The sample of the published page about the entity."""
    return {
        "id": "down_F1cxDoHWD4fkQt",
        "entity": "payment.downtime",
        "method": "netbanking",
        "begin": 1591946222,
        "end": None,
        "status": "started",
        "scheduled": False,
        "severity": "high",
        "instrument": {"bank": "COSB"},
        "instrument_schema": ["bank"],
        "action": {"code": "display_warning_message", "display_message": "Please wait."},
        "created_at": 1591946223,
        "updated_at": 1591946297,
    } | changes


def event(name: str = "started", *, at: int = 1591946300, **changes: object) -> bytes:
    status = {"status": name} | changes
    return json.dumps(
        {
            "entity": "event",
            "account_id": "acc_invented",
            "event": f"payment.downtime.{name}",
            "contains": ["payment.downtime"],
            "payload": {"payment.downtime": {"entity": entity(**status)}},
            "created_at": at,
        }
    ).encode()


def heard(raw: bytes) -> Any:
    return read_downtime_event(parse_webhook_envelope(raw), received_at=NOW, origin=TEST_MODE)


def test_a_started_event_becomes_a_typed_record() -> None:
    found = heard(event())

    assert found.downtime_id == "down_F1cxDoHWD4fkQt"
    assert (found.status, found.severity) == (DowntimeStatus.STARTED, DowntimeSeverity.HIGH)
    assert (found.method, found.instrument) == ("netbanking", Instrument(bank="cosb"))
    assert found.begins_at == datetime.fromtimestamp(1591946222, UTC) and found.ends_at is None
    assert found.updated_at == datetime.fromtimestamp(1591946297, UTC)
    assert found.account_id == "acc_invented" and found.origin is TEST_MODE
    # It came years later. It confirms the outage for the moment when it was made.
    assert found.confirmed_at == datetime.fromtimestamp(1591946300, UTC)


def test_all_five_events_are_known_and_others_are_left_alone() -> None:
    assert len(DOWNTIME_EVENTS) == 5
    for name in ("scheduled", "started", "updated", "resolved", "cancelled"):
        assert heard(event(name)).status.value == name
    other = RazorpayWebhookEnvelope(
        entity="event", event="payment.failed", payload={}, created_at=1
    )
    assert read_downtime_event(other, received_at=NOW, origin=TEST_MODE) is None


def test_an_edited_plan_stays_planned_and_an_end_is_an_end() -> None:
    assert heard(event("updated", status="scheduled")).status is DowntimeStatus.SCHEDULED
    # The copy inside the event is a moment older than the event.
    assert heard(event("resolved", status="updated")).status is DowntimeStatus.RESOLVED


def test_a_resolved_event_without_an_end_ends_when_it_was_sent() -> None:
    """The published sample of Turbo UPI has no end."""
    found = heard(event("resolved", instrument={"flow": "in_app"}, method="upi"))
    assert found.ends_at == datetime.fromtimestamp(1591946300, UTC)
    assert heard(event("resolved", end=1591946290)).ends_at == datetime.fromtimestamp(
        1591946290, UTC
    )


@pytest.mark.parametrize(
    ("given", "expected", "unknown"),
    [
        ({"issuer": "SBIN", "type": "credit"}, Instrument(issuer="sbin", card_type="credit"), ()),
        (
            {"issuer": "SBIN", "card_type": "credit"},
            Instrument(issuer="sbin", card_type="credit"),
            (),
        ),
        (
            {"network": "MC", "type": "credit"},
            Instrument(network="mastercard", card_type="credit"),
            (),
        ),
        (
            {"vpa_handle": "@oksbi", "flow": "collect"},
            Instrument(vpa_handle="oksbi", flow="collect"),
            (),
        ),
        ({"psp": "bhim"}, Instrument(psp="bhim"), ()),
        ({"bank": "COSB", "vpa_handle": None, "psp": ""}, Instrument(bank="cosb"), ()),
        ({"bank": "COSB", "region": "south"}, Instrument(bank="cosb"), ("region",)),
        ({"bank": 7}, Instrument(), ("bank",)),
        ({"card_type": "debit", "type": "credit"}, Instrument(card_type="debit"), ("type",)),
        ({}, Instrument(), ()),
    ],
)
def test_every_published_spelling_of_an_instrument_is_read(
    given: dict[str, object], expected: Instrument, unknown: tuple[str, ...]
) -> None:
    found = read_downtime(entity(instrument=given), heard_at=NOW, origin=TEST_MODE)
    assert (found.instrument, found.unknown_fields) == (expected, unknown)


@pytest.mark.parametrize(
    "changes",
    [
        {"id": "pay_123"},
        {"id": "down_../../orders"},
        {"status": "on_fire"},
        {"severity": None},
        {"begin": "yesterday"},
        {"begin": True},
        {"begin": -1},
        {"end": 10**15},
        {"method": ""},
        {"instrument": ["COSB"]},
    ],
)
def test_an_unknown_form_is_refused_without_repeating_it(changes: dict[str, object]) -> None:
    with pytest.raises(DowntimeUnreadableError) as refused:
        read_downtime(entity(**changes), heard_at=NOW, origin=TEST_MODE)
    (name, value), *_ = changes.items()
    assert name in str(refused.value)
    assert not isinstance(value, str) or not value or value not in str(refused.value)


@pytest.mark.parametrize("payload", [{}, {"payment.downtime": []}, {"payment.downtime": {}}])
def test_an_event_without_a_downtime_is_refused(payload: dict[str, object]) -> None:
    envelope = RazorpayWebhookEnvelope(
        entity="event", event="payment.downtime.started", payload=payload, created_at=1
    )
    with pytest.raises(DowntimeUnreadableError):
        read_downtime_event(envelope, received_at=NOW, origin=TEST_MODE)


def test_of_a_upi_address_only_the_part_behind_the_at_is_read() -> None:
    found = rail_of_payment({"method": "upi", "vpa": "someone.private@OKSBI", "bank": None})
    assert found.instrument == Instrument(vpa_handle="oksbi")
    assert "private" not in repr(found)
    for broken in ("no-handle", "@", "name@", "@oksbi", 7, None):
        assert rail_of_payment({"method": "upi", "vpa": broken}).instrument == Instrument()
    nested = rail_of_payment({"method": "upi", "upi": {"vpa": "a@ybl", "flow": "collect"}})
    assert nested.instrument == Instrument(vpa_handle="ybl", flow="collect")


@pytest.mark.parametrize(
    ("in_the_notice", "in_the_payment"),
    [
        ("VISA", "Visa"),
        ("MC", "MasterCard"),
        ("AMEX", "American Express"),
        ("DICL", "Diners Club"),
        ("RUPAY", "RuPay"),
    ],
)
def test_a_card_network_is_the_same_in_both_spellings(
    in_the_notice: str, in_the_payment: str
) -> None:
    downtime = read_downtime(
        entity(method="card", instrument={"network": in_the_notice}), heard_at=NOW, origin=TEST_MODE
    )
    paid = rail_of_payment({"method": "card", "card": {"network": in_the_payment}})
    assert match_payment(downtime, paid)[0] is Match.SAME_INSTRUMENT


UNKNOWN_ID = "The id provided does not exist."


def client(answer: httpx2.Response | Exception, seen: list[str] | None = None) -> Any:
    def handler(request: httpx2.Request) -> httpx2.Response:
        assert request.method == "GET"
        if seen is not None:
            seen.append(str(request.url))
        credentials = request.headers["Authorization"].removeprefix("Basic ")
        assert base64.b64decode(credentials).decode() == "rzp_test_key:test-secret"
        if isinstance(answer, Exception):
            raise answer
        return answer

    return RazorpayDowntimeClient(
        key_id="rzp_test_key",
        key_secret="test-secret",
        origin=TEST_MODE,
        account_id="acc_1",
        base_url="https://api.razorpay.test",
        transport=httpx2.MockTransport(handler),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("wrapped", [False, True])
async def test_the_list_is_read_in_both_published_forms(wrapped: bool) -> None:
    body: dict[str, object] = {
        "entity": "collection",
        "count": 2,
        "items": [entity(vpa_handle=None), entity(id="down_2", status="on_fire")],
    }
    seen: list[str] = []
    answer = httpx2.Response(200, json={"payment_downtime": body} if wrapped else body)
    found = await client(answer, seen).fetch_active(now=NOW)

    assert [item.downtime_id for item in found.downtimes] == ["down_F1cxDoHWD4fkQt"]
    assert found.downtimes[0].confirmed_at == NOW
    assert found.unreadable == 1, "an entry that we cannot read is not nothing"
    assert seen == ["https://api.razorpay.test/v1/payments/downtimes"]


@pytest.mark.asyncio
async def test_one_downtime_is_read_and_an_unknown_id_is_an_answer() -> None:
    found = await client(httpx2.Response(200, json=entity())).fetch("down_F1cxDoHWD4fkQt", now=NOW)
    assert found is not None and found.origin is TEST_MODE

    unknown = {"error": {"code": "BAD_REQUEST_ERROR", "description": UNKNOWN_ID}}
    for code in (400, 404):
        answer = httpx2.Response(code, json=unknown)
        assert await client(answer).fetch("down_1", now=NOW) is None
    with pytest.raises(ValueError):
        await client(httpx2.Response(200)).fetch("../orders", now=NOW)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("answer", "kind"),
    [
        (httpx2.Response(429), "rate_limited"),
        (httpx2.Response(500), "server_error"),
        (httpx2.Response(401), "validation_rejected"),
        (httpx2.Response(302), "malformed_response"),
        (httpx2.Response(200, content=b"<html>"), "malformed_response"),
        (httpx2.Response(200, json=[]), "malformed_response"),
        (httpx2.Response(200, json={"items": None}), "malformed_response"),
        (httpx2.ReadTimeout("slow"), "read_timeout"),
        (httpx2.ConnectTimeout("slow"), "connection_timeout"),
        (httpx2.ConnectError("no network"), "dns_network"),
    ],
)
async def test_no_usable_answer_is_an_error_and_never_an_empty_list(
    answer: httpx2.Response | Exception, kind: str
) -> None:
    for call in ("fetch_active", "fetch"):
        with pytest.raises(DowntimeReadError) as failed:
            if call == "fetch":
                await client(answer).fetch("down_1", now=NOW)
            else:
                await client(answer).fetch_active(now=NOW)
        assert failed.value.kind.value == kind
        assert "test-secret" not in repr(failed.value)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "answer",
    [
        httpx2.Response(400),
        httpx2.Response(404, text="<html>Not found</html>"),
        httpx2.Response(400, json=["error"]),
        httpx2.Response(400, json={"error": {"description": "The method is not enabled"}}),
        httpx2.Response(401, json={"error": {"description": "The id provided does not exist."}}),
    ],
)
async def test_another_refusal_never_ends_a_downtime(answer: httpx2.Response) -> None:
    with pytest.raises(DowntimeReadError):
        await client(answer).fetch("down_1", now=NOW)


@pytest.mark.asyncio
async def test_a_refused_list_is_an_error_and_another_downtime_is_not_the_answer() -> None:
    with pytest.raises(DowntimeReadError):
        await client(httpx2.Response(400)).fetch_active(now=NOW)
    with pytest.raises(DowntimeReadError) as wrong:
        await client(httpx2.Response(200, json=entity())).fetch("down_other", now=NOW)
    assert wrong.value.kind.value == "malformed_response"


def test_only_a_test_mode_key_gives_a_client() -> None:
    def settings(key: str | None) -> Settings:
        return Settings(
            _env_file=None,
            razorpay_key_id=SecretStr(key) if key else None,
            razorpay_key_secret=SecretStr("test-secret"),
        )

    assert create_downtime_client(settings(None), account_id=None) is None
    assert create_downtime_client(settings("rzp_live_key"), account_id=None) is None
    assert create_downtime_client(settings("rzp_test_key"), account_id=None) is not None
    with pytest.raises(ValueError):
        RazorpayDowntimeClient(key_id=" ", key_secret="x", origin=TEST_MODE, account_id=None)
