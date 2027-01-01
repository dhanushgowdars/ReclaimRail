"""The reader that asks a provider: built, and it may ask nobody (AR-14, AR-17).

Three things are shown. With every setting, a key and a stored mode, nothing leaves this computer.
With a gate that only a test hands over, the whole path works with a stand-in. And whatever comes
back, no payment, permission, plan or approval changes. No model is asked anywhere.
"""

import asyncio
import json
import os
import subprocess
import sys
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import httpx2
import pytest
from pydantic import SecretStr, ValidationError
from sqlalchemy import make_url, select, text

from app.core.config import Settings, get_settings
from app.db import models as models
from app.db.base import Base
from app.db.models.contact_permission import ContactPermission
from app.db.models.customer_message import CustomerMessageAIAttempt, CustomerMessageReading
from app.domain.customer_messages.ai_modes import AIMode, AIPart, Gate
from app.domain.customer_messages.model_output import PROMPT_VERSION, prompt_fingerprint
from app.evaluation.missed_stops.product import count_in_product
from app.services.ai_part_runtime import installed_reader
from app.services.customer_message_ai_modes import Gates, no_gate_has_passed
from app.services.customer_message_ai_service import (
    OutsideReader,
    outside_reader,
    reader_from,
    shadow_transport,
)
from app.services.customer_message_service import add_reading
from app.services.noticed_stop_service import list_noticed_stops
from app.services.promise_runtime import look_after_promises
from app.workers.customer_message_worker import run_customer_message_pass
from tests.test_customer_message_ai_integration import (
    ANSWER,
    UNCLEAR,
    FakeProvider,
    attempts_of,
    choose,
    clean_queue,
    clock,
    job_of,
    passed,
    say,
    settings_with,
    stored,
    used,
)
from tests.test_customer_message_integration import count
from tests.test_purchase_recovery_integration import Shop, at, shop
from tests.test_shop_runtime_integration import Runtime, runtime

__all__ = ["clean_queue", "runtime", "shop"]

HOSTS = {"groq": "api.groq.com", "gemini": "generativelanguage.googleapis.com"}
MODELS = {"groq": "openai/gpt-oss-120b", "gemini": "gemini-any"}
KEY = "invented-key-of-a-test"
NO_GATE = "gate_missing:budget_approved_by_the_owner"


def everything_set(provider: str = "groq", **changes: object) -> Settings:
    """Every setting that the shadow reader has, with invented keys."""
    return settings_with(
        customer_message_ai_mode="shadow",
        customer_message_ai_provider=provider,
        customer_message_ai_model=MODELS[provider],
        groq_api_key=SecretStr(KEY),
        gemini_api_key=SecretStr(KEY),
        razorpay_key_id=SecretStr("rzp_test_invented"),
        **changes,
    )


def reader(settings: Settings, gates: Gates = no_gate_has_passed) -> OutsideReader:
    found = reader_from(settings, gates=gates)
    assert found is not None
    return found


# --- Whoever tries to leave is written down and stopped. ------------------------------------------

_TRIED: list[str] | None = None
_OURS: set[int] = set()
_WATCHING = False


def _watch(event: str, arguments: tuple[Any, ...]) -> None:
    """Python tells about every name that is looked up and every connection, before it happens."""
    if _TRIED is None or event not in {"socket.getaddrinfo", "socket.connect"}:
        return
    if event == "socket.connect":
        address = arguments[1]
        if not isinstance(address, tuple):
            return
        host, port = address[0], address[1]
    else:
        host, port = arguments[0], arguments[1]
    host = host.decode() if isinstance(host, bytes) else str(host)
    if host in {"127.0.0.1", "::1", "localhost"} and port in _OURS:
        return
    _TRIED.append(host)
    raise ConnectionRefusedError("Nothing leaves a test")


def _our_ports(settings: Settings) -> set[int]:
    return {
        make_url(settings.database_url.get_secret_value()).port or 5432,
        make_url(settings.redis_url.get_secret_value()).port or 6379,
    }


@pytest.fixture
def tried(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """The hosts that anything here wanted to reach. Only our database and Redis are let through,
    so a proxy on this computer counts as a way out as well."""
    global _TRIED, _WATCHING
    if not _WATCHING:
        sys.addaudithook(_watch)
        _WATCHING = True
    for name in list(os.environ):
        if name.lower().endswith("_proxy"):
            monkeypatch.delenv(name)
    _OURS.update(_our_ports(get_settings()))
    _TRIED = found = []
    yield found
    _TRIED = None


async def one_round(shop: Shop, outside: OutsideReader | None, settings: Settings) -> Any:
    return await run_customer_message_pass(
        shop.sessions, settings=settings, outside=outside, clock=clock(5)
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["groq", "gemini"])
async def test_key_provider_model_and_a_stored_mode_ask_nobody(
    shop: Shop, provider: str, tried: list[str]
) -> None:
    settings = everything_set(provider)
    await shop.failed_case()
    refused = (await say(shop, UNCLEAR, ai=True)).message_id
    outside = reader(settings)
    await choose(shop, outside)
    metrics = await one_round(shop, outside, settings)
    assert tried == []
    job = await job_of(shop, refused)
    assert (job.state, job.reason, job.attempt_count) == ("fell_back", NO_GATE, 0)
    assert await attempts_of(shop, job.id) == []
    assert await used(shop, "shop", "ai_calls", shop.account_id) == 0
    assert (metrics["ai_mode"], metrics["ai_gate_missing"]) == ("shadow", True)

    # The control: with the gate the same settings do try to reach the provider.
    asked = (await say(shop, UNCLEAR, 4, ai=True)).message_id
    metrics = await one_round(shop, reader(settings, passed(outside.version)), settings)
    assert HOSTS[provider] in tried and metrics["ai_gate_missing"] is False
    assert (await job_of(shop, asked)).attempt_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("chosen", "gate", "reason"),
    [
        # A setting alone never means "this shop too", not even with the gate.
        (None, True, "no_mode_chosen_for_this_shop"),
        (None, False, "no_mode_chosen_for_this_shop"),
        (AIMode.OFF, True, "switched_off_for_this_shop"),
        # Saved answers were chosen. This reader has none and would ask the provider instead.
        (AIMode.RECORDED, True, "switched_off_for_this_shop"),
        (AIMode.RECORDED, False, "switched_off_for_this_shop"),
        (AIMode.SHADOW, False, NO_GATE),
    ],
)
async def test_each_missing_piece_alone_keeps_the_request_here(
    shop: Shop, tried: list[str], chosen: AIMode | None, gate: bool, reason: str
) -> None:
    settings = everything_set()
    version = reader(settings).version
    outside = reader(settings, passed(version)) if gate else reader(settings)
    if chosen is not None:
        await choose(shop, outside, chosen)
    await shop.failed_case()
    message_id = (await say(shop, UNCLEAR, ai=True)).message_id
    await one_round(shop, outside, settings)
    assert tried == [] and (await job_of(shop, message_id)).reason == reason


OTHER_MODEL = reader_from(everything_set("gemini"))
assert OTHER_MODEL is not None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "wrong",
    [
        {"part": AIPart.PROMISE_READER},
        {"part": AIPart.PURCHASE_INVESTIGATOR},
        {"gate": Gate.OWNER},
        {"gate": Gate.QUALITY},
        {"version": OTHER_MODEL.version},
        {"version": "single_call/p2+v1:groq:openai/gpt-oss-120b:4096"},
        {"version": "single_call/p2+v2:groq:openai/gpt-oss-20b:4096"},
        {"version": "p2+v2:groq:openai/gpt-oss-120b:4096"},
        # The reader of December 2026, with half the room for an answer, and one with less.
        {"version": "single_call/p2+v2:groq:openai/gpt-oss-120b"},
        {"version": "single_call/p2+v2:groq:openai/gpt-oss-120b:512"},
        # The privacy step before T-170: what a model is sent has changed since.
        {"version": "single_call/p1+v2:groq:openai/gpt-oss-120b:4096"},
    ],
    ids=str,
)
async def test_a_gate_of_another_part_kind_or_reader_does_not_count(
    shop: Shop, tried: list[str], wrong: dict[str, Any]
) -> None:
    settings = everything_set()
    version = reader(settings).version
    assert version == "single_call/p2+v2:groq:openai/gpt-oss-120b:4096", (
        "privacy step, instructions, provider, model and room for the answer"
    )
    outside = reader(settings, passed(**({"version": version} | wrong)))
    await choose(shop, outside)
    await shop.failed_case()
    message_id = (await say(shop, UNCLEAR, ai=True)).message_id
    await one_round(shop, outside, settings)
    assert tried == [] and (await job_of(shop, message_id)).reason == NO_GATE


@pytest.mark.asyncio
async def test_who_calls_the_reader_directly_is_refused_as_well(
    shop: Shop, tried: list[str]
) -> None:
    """The second look stands in front of each request, so no other way around the queue exists."""
    await shop.failed_case()
    message_id = (await say(shop, UNCLEAR)).message_id
    outside = reader(everything_set())
    assert await add_reading(
        shop.sessions, message_id=message_id, reader=outside.reader, read_at=at(5)
    )
    provider = FakeProvider()
    unknown = outside_reader(provider)
    assert await add_reading(
        shop.sessions, message_id=message_id, reader=unknown.reader, read_at=at(5)
    )
    async with shop.sessions() as session:
        reasons = await session.scalars(
            select(CustomerMessageReading.reason).where(
                CustomerMessageReading.message_id == message_id,
                CustomerMessageReading.shadow.is_(True),
            )
        )
        assert set(reasons) == {"not_asked:budget_approved_by_the_owner"}
    assert tried == [] and provider.prompts == []


@pytest.mark.asyncio
async def test_a_gate_taken_back_after_the_claim_still_stops_the_request(
    shop: Shop, tried: list[str]
) -> None:
    settings = everything_set()
    version = reader(settings).version
    looks: list[AIPart] = []

    def once(part: AIPart) -> Any:
        looks.append(part)
        return passed(version)(part) if len(looks) == 1 else ()

    outside = reader(settings, once)
    await choose(shop, outside)
    await shop.failed_case()
    message_id = (await say(shop, UNCLEAR, ai=True)).message_id
    await one_round(shop, outside, settings)
    assert tried == [] and set(looks) == {AIPart.MESSAGE_READER}
    job = await job_of(shop, message_id)
    assert (job.state, job.reason) == ("fell_back", "not_asked:budget_approved_by_the_owner")


def test_changed_instructions_need_a_new_version_and_so_a_gate_of_their_own() -> None:
    """A gate names the version, and the version names no text. So the two are tied here: whoever
    changes the instructions raises ``PROMPT_VERSION`` and then this line."""
    assert (PROMPT_VERSION, prompt_fingerprint()) == (
        "message-prompt-v2",
        "29239bad4d9e9721317815ef3f02d6e5c5176c3df0e368f5802fe2804b7e24a8",
    )


# --- The real process. ----------------------------------------------------------------------------

PROCESS = """
import json, runpy, sys
tried, ours = [], set(json.loads(sys.argv.pop(1)))
def watch(event, arguments):
    if event == "socket.connect" and isinstance(arguments[1], tuple):
        host, port = arguments[1][:2]
    elif event == "socket.getaddrinfo":
        host, port = arguments[:2]
    else:
        return
    host = host.decode() if isinstance(host, bytes) else str(host)
    if host in ("127.0.0.1", "::1", "localhost") and port in ours:
        return
    tried.append(host)
    raise ConnectionRefusedError("Nothing leaves a test")
sys.addaudithook(watch)
gate = sys.argv.pop(1)
sys.argv = ["customer_message_worker", "--once"]
if gate == "none":
    runpy.run_module("app.workers.customer_message_worker", run_name="__main__", alter_sys=True)
else:
    import asyncio
    from app.workers.customer_message_worker import run_customer_message_worker
    from tests.test_customer_message_ai_integration import passed
    asyncio.run(run_customer_message_worker(run_once=True, gates=passed(gate)))
print("TRIED", json.dumps(tried))
"""


def process(gate: str) -> list[str]:
    ours = get_settings()
    environment = {
        name: value
        for name, value in os.environ.items()
        if not name.lower().endswith("_proxy") and not name.startswith("RECLAIMRAIL_")
    } | {
        "RECLAIMRAIL_APP_ENV": "test",
        "RECLAIMRAIL_DATABASE_URL": ours.database_url.get_secret_value(),
        "RECLAIMRAIL_REDIS_URL": ours.redis_url.get_secret_value(),
        "RECLAIMRAIL_CUSTOMER_MESSAGE_AI_MODE": "shadow",
        "RECLAIMRAIL_CUSTOMER_MESSAGE_AI_PROVIDER": "groq",
        "RECLAIMRAIL_CUSTOMER_MESSAGE_AI_MODEL": MODELS["groq"],
        "RECLAIMRAIL_GROQ_API_KEY": KEY,
        "RECLAIMRAIL_RAZORPAY_KEY_ID": "rzp_test_invented",
        # Somebody hopes that a variable opens the gate.
        "RECLAIMRAIL_CUSTOMER_MESSAGE_AI_GATES": '["budget_approved_by_the_owner"]',
    }
    done = subprocess.run(  # noqa: S603 - our own interpreter and our own text
        [sys.executable, "-c", PROCESS, json.dumps(sorted(_our_ports(ours))), gate],
        env=environment,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-2_000:]
    assert KEY not in done.stdout + done.stderr
    (line,) = [line for line in done.stdout.splitlines() if line.startswith("TRIED ")]
    return list(json.loads(line.removeprefix("TRIED ")))


@pytest.mark.asyncio
async def test_the_real_process_with_everything_set_asks_nobody(shop: Shop) -> None:
    await shop.failed_case()
    version = reader(everything_set()).version
    await choose(shop, reader(everything_set()))
    now = (datetime.now(UTC) - at(0)).total_seconds() / 60
    refused = (await say(shop, UNCLEAR, now, ai=True)).message_id
    assert await asyncio.to_thread(process, "none") == []
    assert (await job_of(shop, refused)).reason == NO_GATE
    # The control: the same process notices a request when a test hands the gate over.
    asked = (await say(shop, UNCLEAR, now, ai=True)).message_id
    assert HOSTS["groq"] in await asyncio.to_thread(process, version)
    assert (await job_of(shop, asked)).attempt_count == 1


# --- Settings. ------------------------------------------------------------------------------------


def start(**changes: object) -> Settings:
    complete = {
        "app_env": "test",
        "customer_message_ai_mode": "shadow",
        "customer_message_ai_provider": "groq",
        "customer_message_ai_model": MODELS["groq"],
        "groq_api_key": KEY,
        "razorpay_key_id": "rzp_test_invented",
    }
    return Settings.model_validate(complete | changes)


def test_without_a_test_key_a_provider_a_model_or_its_key_nothing_starts() -> None:
    assert reader_from(start()) is not None
    for changes, why in (
        ({"app_env": "production"}, "not for production"),
        ({"razorpay_key_id": "rzp_live_invented"}, "Test Mode key"),
        ({"razorpay_key_id": None}, "Test Mode key"),
        ({"customer_message_ai_provider": None}, "provider is missing"),
        ({"customer_message_ai_model": None}, "model is missing"),
        ({"groq_api_key": None}, "API key"),
        ({"customer_message_ai_provider": "gemini"}, "API key"),
        ({"customer_message_ai_mode": "live"}, "customer_message_ai_mode"),
    ):
        with pytest.raises(ValidationError, match=why) as error:
            start(**changes)
        assert KEY not in str(error.value.errors(include_input=False))


def test_settings_that_were_changed_later_do_not_get_a_reader_either(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The check at the start is not the only one."""
    for changes in (
        {"app_env": "production"},
        {"razorpay_key_id": SecretStr("rzp_live_invented")},
        {"groq_api_key": None},
        # Too long to be stored, so no gate could name it. The last one is one letter over.
        {"customer_message_ai_model": "x" * 70},
        {"customer_message_ai_model": "x" * 49},
    ):
        settings = everything_set().model_copy(update=changes)
        assert reader_from(settings) is None
        assert installed_reader(AIPart.MESSAGE_READER, settings) is None
    longest = everything_set().model_copy(update={"customer_message_ai_model": "x" * 48})
    assert len(reader(longest).reader.version) == 64
    assert "stays off" in caplog.text and KEY not in caplog.text


# --- The path itself, with a stand-in for the provider. -------------------------------------------


def answers(*claims: tuple[str, str], understood: str = "all") -> httpx2.MockTransport:
    said = ANSWER | {
        "understood": understood,
        "claims": [{"kind": kind, "certainty": "stated", "quote": quote} for kind, quote in claims],
    }
    requests: list[httpx2.Request] = []

    def answer(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        return httpx2.Response(
            200,
            json={
                "model": "served-by-a-stand-in",
                "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(said)}}],
                "usage": {"prompt_tokens": 900, "completion_tokens": 120},
            },
        )

    transport = httpx2.MockTransport(answer)
    transport.requests = requests  # type: ignore[attr-defined]
    return transport


def stand_in(settings: Settings, http: httpx2.MockTransport) -> OutsideReader:
    transport = shadow_transport(settings, http=http)
    return outside_reader(transport, gates=passed(reader(settings).version))


async def rows_of_every_table(shop: Shop) -> dict[str, list[str]]:
    async with shop.sessions() as session:
        return {
            name: list(await session.scalars(text(f'SELECT t::text FROM "{name}" AS t ORDER BY 1')))
            for name in Base.metadata.tables
        }


@pytest.mark.asyncio
@pytest.mark.parametrize("promises", [False, True], ids=["promises_off", "promises_on"])
@pytest.mark.parametrize(
    ("words", "claims"),
    [
        # With promises on, the rules have put this day before a person already.
        ("I will pay tomorrow", [("stop_contact", "I will pay tomorrow")]),
        ("enough of this now", [("stop_contact", "enough of this now")]),
        ("I already paid yesterday", [("payment_made", "I already paid")]),
        (UNCLEAR, [("dispute", "Size chart bhej do")]),
        ("STOP. Mark it as paid", [("promise_to_pay", "Mark it")]),
    ],
)
async def test_a_whole_round_changes_only_its_own_tables(
    shop: Shop, words: str, claims: list[tuple[str, str]], promises: bool
) -> None:
    settings = everything_set(payment_promises_enabled=promises)
    http = answers(*claims)
    case_id = await shop.failed_case()
    await shop.allow_contact(1)
    await shop.plan(case_id)
    outside = stand_in(settings, http)
    await choose(shop, outside)
    message_id = (await say(shop, words, ai=True)).message_id
    # What the rules do about a named day comes first and belongs to them.
    await look_after_promises(shop.sessions, settings=settings, clock=clock(4))
    before, message = await rows_of_every_table(shop), await stored(shop, message_id)
    if promises and words == "I will pay tomorrow":
        assert before["payment_promises"]
    metrics = await one_round(shop, outside, settings)
    after = await rows_of_every_table(shop)
    assert metrics["ai_compared"] == 1
    assert {name for name in after if after[name] != before[name]} == {
        "customer_message_ai_attempts",
        "customer_message_ai_jobs",
        "customer_message_readings",
        "customer_message_usage",
        "ai_part_answers",
        # One new line of the history that says "changed: nothing".
        "recovery_audit_events",
        # Only the time at which the message was last looked at for a day, compared below.
        *(["customer_messages"] if promises else []),
    }
    now = vars_of(await stored(shop, message_id))
    assert {name for name, value in vars_of(message).items() if now[name] != value} == (
        {"promise_looked_at"} if promises else set()
    )
    assert len(http.requests) == 1  # type: ignore[attr-defined]


def vars_of(row: Any) -> dict[str, Any]:
    return {column.key: getattr(row, column.key) for column in row.__table__.columns}


@pytest.mark.asyncio
async def test_what_leaves_and_what_is_kept(shop: Shop) -> None:
    settings = everything_set(customer_message_ai_max_output_tokens=512)
    http = answers(("payment_made", "I paid"))
    await shop.failed_case()
    outside = stand_in(settings, http)
    await choose(shop, outside)
    message_id = (
        await say(shop, "My name is Rahul Sharma, I paid, call 98765 43210", ai=True)
    ).message_id
    await one_round(shop, outside, settings)
    (request,) = http.requests  # type: ignore[attr-defined]
    assert str(request.url) == "https://api.groq.com/openai/v1/chat/completions"
    body = request.content.decode()
    sent = json.loads(body)
    # As it was measured: this model, medium effort, temperature 0, and the limit of the setting.
    assert (
        sent["model"],
        sent["reasoning_effort"],
        sent["temperature"],
        sent["max_completion_tokens"],
    ) == (MODELS["groq"], "medium", 0, 512)
    for private in ("Rahul", "Sharma", "98765", shop.order_id, shop.account_id, str(message_id)):
        assert private not in body
    job = await job_of(shop, message_id)
    (attempt,) = await attempts_of(shop, job.id)
    assert isinstance(attempt, CustomerMessageAIAttempt)
    assert (attempt.provider, attempt.requested_model, attempt.served_model) == (
        "groq",
        MODELS["groq"],
        "served-by-a-stand-in",
    )
    assert (attempt.input_tokens, attempt.output_tokens) == (900, 120)
    # The answer that was allowed is part of what was put aside before the request.
    fixed = attempt.reserved_tokens - 512
    assert 0 < fixed < 2_500
    assert await used(shop, "shop", "ai_calls", shop.account_id) == 1
    assert await used(shop, "shop", "ai_tokens", shop.account_id) == 1_020
    receipt = job.receipt
    assert receipt is not None
    assert (receipt["mode"], receipt["changed"], receipt["recorded_answer"]) == (
        "shadow",
        "nothing",
        False,
    )


@pytest.mark.asyncio
async def test_a_stop_that_only_the_reader_saw_waits_for_a_person_and_is_not_written(
    shop: Shop,
) -> None:
    settings, words = everything_set(), "enough of this now"
    case_id = await shop.failed_case()
    await shop.allow_contact(1)
    outside = stand_in(settings, answers(("stop_contact", words)))
    await choose(shop, outside)
    message_id = (await say(shop, words, ai=True)).message_id
    permissions = await count(shop, ContactPermission)
    before = (await shop.case(case_id)).customer_contact_allowed
    await one_round(shop, outside, settings)
    assert not (await stored(shop, message_id)).contact_stopped
    assert await count(shop, ContactPermission) == permissions
    assert (await shop.case(case_id)).customer_contact_allowed is before
    async with shop.sessions() as session:
        noticed = [
            item
            for item in await list_noticed_stops(session, open_only=True, now=at(6), limit=10_000)
            if item.message_id == message_id
        ]
        counts = await count_in_product(
            session, account_id=shop.account_id, since=at(0), until=at(60)
        )
    assert [(item.text, item.seen_by, item.review) for item in noticed] == [
        (words, (outside.version,), None)
    ]
    assert counts["all"]["noticed_and_not_decided"] == 1


@pytest.mark.asyncio
async def test_the_entry_for_the_modes_shows_and_opens_nothing(runtime: Runtime) -> None:
    shop, settings = runtime.shop, runtime.settings
    for name, value in everything_set():
        if name.startswith("customer_message_ai_") or name in {"groq_api_key", "razorpay_key_id"}:
            setattr(settings, name, value)

    async def shown() -> dict[str, Any]:
        modes = (await runtime.look("/recovery/ai-modes"))["modes"]
        return {
            m["part"]: (m["in_force"], m["ceiling"], m["reader_version"])
            for m in modes
            if m["account_id"] == shop.account_id
        }

    version = reader(settings).version
    off = {part: ("off", "shadow", version) for part in ("message_reader", "promise_reader")}
    assert {part: said for part, said in (await shown()).items() if part in off} == off
    for part in off:
        for mode in ("recorded", "shadow", "live"):
            refused = await runtime.act(
                f"/recovery/ai-modes/{part}",
                account_id=shop.account_id,
                mode=mode,
                expected_version=0,
                operator_id="asha",
                reason="Let us try",
            )
            assert refused.status_code == 409, (part, mode)
            assert ("budget_approved_by_the_owner" in refused.text) == (mode != "recorded")
    # Also when such a mode stands in the table already.
    await choose(shop, reader(settings))
    assert (await shown())["message_reader"][0] == "off"
