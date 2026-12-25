"""The proof tool itself, with a stand-in for Razorpay. No answer here comes from Razorpay."""

import json
from pathlib import Path
from typing import Any

import httpx2
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.core.config import Settings
from app.integrations.razorpay.orders import RazorpayOrderProvider, RazorpayOrderProviderError
from studies.same_order_proof.__main__ import create, key_state, read, require_provider
from studies.same_order_proof.page import build_app
from studies.same_order_proof.proof import (
    MAX_ORDERS,
    Answer,
    Log,
    ProofStop,
    judge,
    mask,
    masked_payments,
)

ORDER = "order_ABCDEFGH123456"


def settings(key: str | None, secret: str | None = "hidden-secret") -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        razorpay_key_id=SecretStr(key) if key is not None else None,
        razorpay_key_secret=SecretStr(secret) if secret is not None else None,
    )


def payment(
    name: str, status: str, method: str = "card", captured: bool | None = None
) -> dict[str, Any]:
    return {
        "id": f"pay_{name * 8}",
        "order_id": ORDER,
        "status": status,
        "captured": status == "captured" if captured is None else captured,
        "amount": 10_000,
        "currency": "INR",
        "method": method,
        "created_at": 1,
        "email": "person@example.com",
        "contact": "+919999999999",
        "vpa": "person@bank",
        "card": {"last4": "1111"},
    }


class StandIn:
    def __init__(self) -> None:
        self.requests: list[httpx2.Request] = []
        self.status = "created"
        self.payments: list[dict[str, Any]] = []
        self.answer = 200

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        if self.answer != 200:
            return httpx2.Response(self.answer)
        if request.url.path.endswith("/payments"):
            return httpx2.Response(200, json={"items": self.payments})
        return httpx2.Response(
            200,
            json={
                "id": ORDER,
                "amount": 10_000,
                "amount_paid": 0,
                "amount_due": 10_000,
                "currency": "INR",
                "receipt": "r",
                "status": self.status,
                "attempts": len(self.payments),
                "created_at": 1,
            },
        )

    def provider(self) -> RazorpayOrderProvider:
        return RazorpayOrderProvider(
            key_id="rzp_test_x", key_secret="s", transport=httpx2.MockTransport(self)
        )


@pytest.fixture
def log(tmp_path: Path) -> Log:
    return Log(tmp_path / "evidence", tmp_path / "local")


@pytest.mark.parametrize(
    ("key", "secret", "state"),
    [
        (None, "s", "key ID missing"),
        ("rzp_test_x", None, "key secret missing"),
        ("rzp_live_x", "s", "NOT a Test Mode key"),
    ],
)
def test_without_test_mode_keys_nothing_is_called(
    key: str | None, secret: str | None, state: str
) -> None:
    assert key_state(settings(key, secret)) == state
    with pytest.raises(ProofStop, match=state):
        require_provider(settings(key, secret))


def test_the_state_of_the_keys_never_shows_them() -> None:
    assert key_state(settings("rzp_test_visible", "hidden-secret")) == "Test Mode"


@pytest.mark.asyncio
async def test_the_sixth_order_is_refused_before_any_call(log: Log) -> None:
    razorpay = StandIn()
    for number in range(MAX_ORDERS):
        await create(log, razorpay.provider(), f"o{number}", held=False)
    with pytest.raises(ProofStop, match="limit of 5"):
        await create(log, razorpay.provider(), "o6", held=False)
    assert len(razorpay.requests) == MAX_ORDERS


@pytest.mark.asyncio
async def test_a_lost_answer_still_uses_the_budget(log: Log) -> None:
    razorpay = StandIn()
    razorpay.answer = 503
    with pytest.raises(RazorpayOrderProviderError):
        await create(log, razorpay.provider(), "a", held=False)
    assert [event["kind"] for event in log.events()] == ["creation_requested"]


@pytest.mark.asyncio
async def test_manual_capture_is_asked_for_one_order_only(log: Log) -> None:
    razorpay = StandIn()
    await create(log, razorpay.provider(), "a", held=False)
    await create(log, razorpay.provider(), "b", held=True)
    first, second = (json.loads(request.content) for request in razorpay.requests)
    assert "payment" not in first
    assert second["payment"]["capture"] == "manual"


@pytest.mark.asyncio
async def test_two_captured_payments_stop_the_proof(log: Log) -> None:
    razorpay = StandIn()
    await create(log, razorpay.provider(), "a", held=False)
    razorpay.status = "paid"
    razorpay.payments = [payment("a", "captured"), payment("b", "captured")]
    with pytest.raises(ProofStop, match="two captured"):
        await read(log, razorpay.provider(), "a")
    with pytest.raises(ProofStop, match="was stopped"):
        await create(log, razorpay.provider(), "b", held=False)
    assert judge(log.events()).result == "stop"


@pytest.mark.asyncio
async def test_saved_evidence_holds_no_full_id_and_no_personal_data(
    log: Log, tmp_path: Path
) -> None:
    razorpay = StandIn()
    await create(log, razorpay.provider(), "a", held=False)
    razorpay.payments = [payment("a", "failed")]
    await read(log, razorpay.provider(), "a")
    saved = (tmp_path / "evidence" / "events.jsonl").read_text("utf-8")
    for private in (ORDER, "pay_aaaaaaaa", "person", "9999", "1111", "rzp_test"):
        assert private not in saved
    assert "order_***123456" in saved


def test_fields_nobody_named_are_dropped() -> None:
    assert set(masked_payments({"items": [payment("a", "failed")]})[0]) == {
        "id",
        "order_id",
        "status",
        "captured",
        "amount",
        "currency",
        "method",
        "created_at",
    }
    assert mask("pay_abcdefgh") == "pay_***cdefgh"


def test_the_page_saves_only_the_events_it_knows(log: Log) -> None:
    log.remember_order("a", ORDER)
    client = TestClient(build_app(log, "rzp_test_x"), base_url="http://127.0.0.1")
    assert ORDER in client.get("/").text
    event = {"label": "a", "session": "0a1b2c3d", "event": "opened"}
    assert client.post("/event", json=event).status_code == 204
    assert client.post("/event", json=event | {"email": "a@b.c"}).status_code == 422
    assert client.post("/event", json=event | {"label": "zz"}).status_code == 404
    assert client.get("/", headers={"Host": "evil.example"}).status_code == 400
    assert [item["event"] for item in log.events()] == ["opened"]


async def play(log: Log, *, reopen: bool, same_session: bool = False) -> None:
    razorpay = StandIn()
    await create(log, razorpay.provider(), "a", held=False)
    failed, paid = payment("a", "failed", "upi"), payment("b", "captured", "card")
    log.add("browser", label="a", session="s1", event="failed", payment=failed["id"])
    razorpay.status, razorpay.payments = "attempted", [failed]
    await read(log, razorpay.provider(), "a")
    session = "s1" if same_session else "s2"
    log.add("browser", label="a", session=session, event="success", payment=paid["id"])
    razorpay.status, razorpay.payments = "paid", [failed, paid]
    await read(log, razorpay.provider(), "a")
    if reopen:
        log.add("browser", label="a", session="s2", event="opened")
        await read(log, razorpay.provider(), "a")


@pytest.mark.asyncio
async def test_the_whole_way_gives_yes_and_leaves_the_rest_open(log: Log) -> None:
    await play(log, reopen=True)
    verdict = judge(log.events())
    assert verdict.result == "works_in_test_mode"
    assert verdict.answers["the customer could switch the method"] is Answer.YES
    assert verdict.answers["an authorised payment stayed uncaptured"] is Answer.NOT_OBSERVED
    assert verdict.answers["a payment link has its own order"] is Answer.NOT_OBSERVED


@pytest.mark.asyncio
async def test_what_nobody_tried_is_never_a_yes(log: Log) -> None:
    assert judge([]).result == "incomplete"
    await play(log, reopen=False, same_session=True)
    verdict = judge(log.events())
    assert verdict.result == "incomplete"
    assert verdict.answers["a paid order took no second payment"] is Answer.NOT_OBSERVED
    assert verdict.answers["the payment came from another browser session"] is Answer.NOT_OBSERVED
