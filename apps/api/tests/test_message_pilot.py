"""The gate of a real run, with invented answers. No request leaves this file."""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx2
import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.evaluation.messages import live, pilot
from app.evaluation.messages.gate import GateClosedError, RequestGate
from app.evaluation.messages.live import LivePlan
from app.evaluation.messages.runner import Source, read_log, rules_approach, run
from app.evaluation.messages.scoring import language_holds
from app.evaluation.messages.stand_ins import stand_in_approaches

FREE = {
    "x-ratelimit-limit-requests": "100",
    "x-ratelimit-remaining-requests": "90",
    "x-ratelimit-limit-tokens": "8000",
}
SETTINGS = Settings(groq_api_key=SecretStr("gsk_verysecret"))
Answer = Callable[[httpx2.Request], httpx2.Response]


class Time:
    def __init__(self) -> None:
        self.now = 0.0

    async def sleep(self, seconds: float) -> None:
        self.now += seconds


def gate(folder: Path, answer: Answer, **changes: Any) -> tuple[RequestGate, Time]:
    async def send(request: httpx2.Request) -> httpx2.Response:
        return answer(request)

    time = Time()
    options: dict[str, Any] = {
        "most_requests": 80,
        "most_tokens": 100_000,
        "requests_per_minute": 8,
        "tokens_per_minute": 7_200,
        "names": {},
        "send": send,
        "sleep": time.sleep,
        "clock": lambda: time.now,
        **changes,
    }
    return RequestGate(folder / "responses.jsonl", **options), time


def post(body: dict[str, object] | None = None) -> httpx2.Request:
    return httpx2.Request(
        "POST",
        "https://provider.test/chat/completions",
        json=body or {"max_completion_tokens": 100},
        headers={"Authorization": "Bearer gsk_verysecret"},
    )


def fine(tokens: int = 100, **headers: str) -> httpx2.Response:
    return httpx2.Response(
        200, json={"usage": {"total_tokens": tokens}}, headers={**FREE, **headers}
    )


@pytest.mark.asyncio
async def test_the_number_of_requests_holds_across_restarts(tmp_path: Path) -> None:
    def broken(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("no")

    first, _ = gate(tmp_path, broken, most_requests=2)
    with pytest.raises(httpx2.ConnectError):
        await first.handle_async_request(post())
    second, _ = gate(tmp_path, lambda request: fine(), most_requests=2)
    assert second.requests == 1  # The failed one counts.
    await second.handle_async_request(post())
    third, _ = gate(tmp_path, lambda request: fine(), most_requests=2)
    with pytest.raises(GateClosedError):
        await third.handle_async_request(post())
    log = (tmp_path / "responses.jsonl").read_text("utf-8")
    assert log.count('"event": "request"') == 2 and "gsk" not in log


@pytest.mark.asyncio
async def test_the_token_limit_holds_for_the_last_request_too(tmp_path: Path) -> None:
    here, _ = gate(tmp_path, lambda request: fine(700), most_tokens=1_000)
    await here.handle_async_request(post())
    with pytest.raises(GateClosedError):  # 700 used, and this one could need 400.
        await here.handle_async_request(post({"max_completion_tokens": 400}))
    assert (here.requests, here.tokens) == (1, 700)

    def broken(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("no")

    lost, _ = gate(tmp_path / "lost", broken)
    with pytest.raises(httpx2.ConnectError):
        await lost.handle_async_request(post())
    again, _ = gate(tmp_path / "lost", broken)
    assert again.tokens == lost.tokens > 100


@pytest.mark.asyncio
async def test_requests_and_tokens_are_spread_over_time(tmp_path: Path) -> None:
    here, time = gate(tmp_path, lambda request: fine(5_000))
    for _ in range(2):
        await here.handle_async_request(post({"max_completion_tokens": 3_000}))
    # 5,000 used and 3,000 wanted do not fit into one minute.
    assert time.now >= 60 and here.waited == time.now
    cheap, time = gate(tmp_path / "cheap", lambda request: fine(10))
    for _ in range(3):
        await cheap.handle_async_request(post())
    assert time.now == 15.0


@pytest.mark.asyncio
async def test_a_short_wait_is_respected_once_and_a_long_one_ends_the_run(tmp_path: Path) -> None:
    answers = [httpx2.Response(429, headers={"retry-after": "12"}, json={}), fine()]
    here, time = gate(tmp_path, lambda request: answers.pop(0))
    assert (await here.handle_async_request(post())).status_code == 200
    assert here.requests == 2 and time.now >= 13

    used_up = httpx2.Response(
        429,
        headers={"retry-after": "9m1.5s"},
        json={"error": {"message": "Rate limit in organization `org_01secret`"}},
    )
    here, _ = gate(tmp_path / "long", lambda request: used_up)
    assert (await here.handle_async_request(post())).status_code == 429
    assert here.requests == 1 and here.closed is not None
    with pytest.raises(GateClosedError):
        await here.handle_async_request(post())
    assert "01secret" not in (tmp_path / "long" / "responses.jsonl").read_text("utf-8")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "headers"),
    [(401, FREE), (200, {**FREE, "x-ratelimit-limit-tokens": "250000"})],
)
async def test_a_refused_key_or_a_paid_plan_ends_the_run(
    tmp_path: Path, status: int, headers: dict[str, str]
) -> None:
    here, _ = gate(tmp_path, lambda request: httpx2.Response(status, headers=headers, json={}))
    await here.handle_async_request(post())
    with pytest.raises(GateClosedError):
        await here.handle_async_request(post())


def provider(request: httpx2.Request) -> httpx2.Response:
    """Understands nothing, in the form each reader expects."""
    if request.method == "GET":
        return httpx2.Response(200, json={"data": [{"id": "openai/gpt-oss-120b"}]})
    body = json.loads(request.content)
    reading: dict[str, object] = {
        "understood": "nothing",
        "languages": ["en"],
        "claims": [],
        "unread": [],
    }
    if "tools" in body:
        reading["conclusions"] = []
    answer = json.dumps(reading)
    message: dict[str, object] = {"content": answer}
    if "tools" in body:
        call = {"name": "report_reading", "arguments": answer}
        message = {
            "content": None,
            "tool_calls": [{"id": "c1", "type": "function", "function": call}],
        }
    if "messages" in body and body["messages"][-1]["content"] != "ping":
        assert (body["temperature"], body["reasoning_effort"]) == (0, "medium")
        assert body["max_completion_tokens"] == 2048
    return httpx2.Response(
        200,
        headers=FREE,
        json={
            "model": "served",
            "choices": [{"finish_reason": "stop", "message": message}],
            "usage": {"prompt_tokens": 90, "completion_tokens": 10, "total_tokens": 100},
        },
    )


@pytest.mark.asyncio
async def test_a_whole_run_with_an_invented_provider(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    saved = Path(__file__).parents[1] / "benchmarks/message-pilots/pilot-1/plan.json"
    plan = LivePlan.model_validate_json(saved.read_text("utf-8"))
    monkeypatch.setattr(live, "APPROVED_PLAN", plan.fingerprint())
    time = Time()

    async def send(request: httpx2.Request) -> httpx2.Response:
        return provider(request)

    here = pilot.gate_for(plan, tmp_path, send=send, sleep=time.sleep, clock=lambda: time.now)
    assert (await pilot.check(plan, SETTINGS, here))["x-ratelimit-limit-requests"] == "100"
    assert await pilot.play(plan, tmp_path, SETTINGS, here, 5) == "finished"
    assert here.requests == 2 + 10
    half: Any = await pilot.report(plan, tmp_path)
    assert half["attempted"] == {"single_call": 5, "step_by_step": 5}
    assert half["not_attempted"] == sorted(plan.example_ids[5:])

    # Too few tokens left: the next message is not started, and nothing is saved as failed.
    low = pilot.gate_for(
        plan, tmp_path, most_tokens=2_000, send=send, sleep=time.sleep, clock=lambda: time.now
    )
    assert "allowed tokens" in await pilot.play(plan, tmp_path, SETTINGS, low, 10)
    assert len(read_log(tmp_path / "results.jsonl")[1]) == 10

    assert await pilot.play(plan, tmp_path, SETTINGS, here, 10) == "finished"
    assert here.requests == 2 + 20
    _, results = read_log(tmp_path / "results.jsonl")
    assert all(item.abstained and item.failure is None for item in results)
    assert {item.source for item in results} == {Source.LIVE_MODEL}
    whole: Any = await pilot.report(plan, tmp_path)
    assert whole["over_the_network"]["requests"] == 22
    assert whole["over_the_network"]["requests_by_reader"]["step_by_step"] == 10
    assert whole["language_holds"]["single_call"]["settled_correctly"] == []
    text = (tmp_path / "responses.jsonl").read_text("utf-8")
    assert "gsk" not in text and "Bearer" not in text
    for name in plan.example_ids:
        assert text.count(f'"example_id": "{name}"') == 2


@pytest.mark.asyncio
async def test_language_pauses_are_counted_apart_from_real_ones(tmp_path: Path) -> None:
    known = pilot.load_development()
    results = await run(
        known, (rules_approach(), *stand_in_approaches()[:1]), log=tmp_path / "log.jsonl"
    )
    report: Any = language_holds(known.examples, results)
    only = set(report["only_not_understood"])
    assert only.isdisjoint(report["with_a_reason_that_stays"])
    assert only.isdisjoint(report["contact_already_ended"])
    assert only <= set(report["pauses_by_rules"]) and len(report["pauses_by_rules"]) == 206
    # The stand-in repeats the rules, so it settles nothing.
    assert set(report["single_call"]["a_person_is_still_asked"]) == only


@pytest.mark.asyncio
async def test_the_saved_pilot_rebuilds_and_kept_its_limits() -> None:
    folder = Path(__file__).parents[1] / "benchmarks/message-pilots/pilot-1"
    plan = LivePlan.model_validate_json((folder / "plan.json").read_text("utf-8"))
    header, results = read_log(folder / "results.jsonl")
    assert header["configuration"] == plan.fingerprint()
    assert header["dataset_sha256"] == pilot.load_development().sha256
    rebuilt = json.loads(json.dumps(await pilot.report(plan, folder)))
    assert rebuilt == json.loads((folder / "report.json").read_text("utf-8"))
    assert rebuilt["over_the_network"]["requests"] == 22 <= plan.max_calls
    assert rebuilt["attempted"] == {"single_call": 10, "step_by_step": 10}
    text = (folder / "responses.jsonl").read_text("utf-8")
    assert not any(secret in text for secret in ("gsk_", "Bearer", "org_0"))


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["hl-051", "en-022"])
async def test_the_two_refused_answers_took_an_id_from_our_records(name: str) -> None:
    """Why both readers failed twice: the customer never wrote this ID."""
    folder = Path(__file__).parents[1] / "benchmarks/message-pilots/pilot-1"
    lines = (folder / "responses.jsonl").read_text("utf-8").splitlines()
    entries = [json.loads(line) for line in lines]
    numbers = {e["number"] for e in entries if e.get("example_id") == name}
    example = next(e for e in pilot.load_development().examples if e.id == name)
    answers = [e["body"] for e in entries if e["event"] == "answer" and e["number"] in numbers]
    assert len(answers) == 2
    for body in answers:
        assert "pay_Known" in json.dumps(body["choices"][0]["message"])
    assert "pay_Known" not in example.text
