"""What a comparison may ask, use and spend, and how it ends and goes on. Every provider here is
invented: nobody is asked."""

import asyncio
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx2
import pytest
from pydantic import SecretStr, ValidationError

from app.core.config import Settings
from app.domain.customer_messages.ai_modes import (
    AIMode,
    AIPart,
    Gate,
    GatePass,
    missing_gates,
)
from app.evaluation.messages import compare, compare_limits, compare_run, live
from app.evaluation.messages.compare_limits import CountedConnection, RunInUseError, only_one
from app.evaluation.messages.compare_plan import (
    DRAFT,
    ComparisonPlan,
    careful_input_tokens,
    estimate,
    missing_before_a_run,
    sent_text,
)
from app.evaluation.messages.compare_run import play, reader_for, rehearse, report
from app.evaluation.messages.dataset import load_development, load_second
from app.evaluation.messages.invented_providers import asked_text, invented_provider, says
from app.evaluation.messages.live import LiveCallsLockedError
from app.evaluation.messages.runner import OtherRunError, saved_lines
from app.integrations.investigator import EvidenceInvestigatorProviderError
from app.services.customer_message_ai_modes import no_gate_has_passed
from app.services.customer_message_ai_service import outside_reader, reader_from
from app.services.provider_requests import PausePolicy, _failure_of, connection_to

FREE = {"x-ratelimit-limit-requests": "100", "x-ratelimit-limit-tokens": "8000"}
GROQ, GEMINI = "groq:openai/gpt-oss-120b", "gemini:gemini-3.6-flash"
FILE = {GROQ: "groq-openai-gpt-oss-120b.jsonl", GEMINI: "gemini-gemini-3.6-flash.jsonl"}
KEYS = {"groq": SecretStr("groq-secret"), "gemini": SecretStr("gemini-secret")}
IDS = [example.id for example in load_second().examples]
NOTHING = json.dumps({"understood": "all", "languages": ["en"], "claims": [], "unread": []})
Answer = Callable[[int], httpx2.Response]


def one_of(name: str, *, limits: dict[str, Any] | None = None, **changes: Any) -> ComparisonPlan:
    """The draft with one candidate, as if the owner had read and confirmed every number."""
    plan = json.loads(DRAFT.read_text("utf-8")) | {"decision": "DEC-999"}
    (mine,) = [c for c in plan["candidates"] if f"{c['provider']}:{c['model']}" == name]
    read = {"source": "invented for a test", "read_on": "2026-12-31", "confirmed_by_owner": True}
    wide = {
        "requests_per_minute": 1_000,
        "requests_per_day": 1_000,
        "tokens_per_minute": 1_000_000,
        "tokens_per_day": None,
    }
    mine["price"] |= read
    mine["limits"] = (mine["limits"] or wide) | read | (limits or {})
    plan["candidates"] = [mine | changes]
    return ComparisonPlan.model_validate(plan)


class Place(httpx2.AsyncBaseTransport):
    """In place of the network. It keeps what it was asked and answers by the number."""

    def __init__(self, name: str, answer: Answer | None = None, *, free: bool = True) -> None:
        self.provider = name.split(":")[0]
        self.limits = FREE if free and self.provider == "groq" else {}
        self.answer, self.asked = answer or self.fine, list[str]()

    def fine(self, number: int) -> httpx2.Response:
        return says(self.provider, NOTHING, limits=self.limits)

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        self.asked.append(asked_text(self.provider, request))
        return self.answer(len(self.asked))


async def go(plan: ComparisonPlan, folder: Path, place: Place, **more: Any) -> str:
    sleep = more.pop("sleep", lambda seconds: None)
    name = plan.candidates[0].name
    return await play(plan, folder, KEYS, instead={name: place}, sleep=sleep)


def events(folder: Path, name: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in saved_lines(folder / FILE[name])]


def kept(folder: Path) -> list[str]:
    return [json.loads(line)["example_id"] for line in saved_lines(folder / "results.jsonl")[1:]]


def refused(name: str, wait: str | None, quota: str = "PerMinute") -> httpx2.Response:
    """How each of them says: too much. Groq in a header, Google in the body."""
    if name == GROQ:
        return httpx2.Response(429, json={}, headers=FREE | ({"retry-after": wait} if wait else {}))
    details: list[dict[str, Any]] = [
        {"@type": "QuotaFailure", "violations": [{"quotaId": f"Requests{quota}PerProject"}]}
    ]
    if wait:
        details.append({"@type": "RetryInfo", "retryDelay": f"{wait}s"})
    said = {"code": 429, "message": "m", "status": "RESOURCE_EXHAUSTED", "details": details}
    return httpx2.Response(429, json={"error": said})


SIZES = (256, 512, 2_048, 4_096)

# --- Thinking. ----------------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("name", "level", "room", "suffix"),
    [
        (GROQ, "medium", 2_048, ""),
        (GROQ, "high", 2_048, ":high"),
        (GEMINI, "low", 2_048, ":low"),
        # Before, a result with more room had the name of the product's reader.
        (GROQ, "medium", 4_096, ":4096"),
        (GEMINI, "medium", 4_096, ":medium:4096"),
    ],
)
async def test_the_level_of_thinking_reaches_the_request_the_hash_and_the_reader(
    tmp_path: Path, name: str, level: str, room: int, suffix: str
) -> None:
    bodies: list[dict[str, Any]] = []
    provider, model = name.split(":", 1)

    def handle(request: httpx2.Request) -> httpx2.Response:
        bodies.append(json.loads(request.content))
        return says(provider, NOTHING, limits=FREE)

    ours = one_of(name, thinking=level, max_requests=1)
    ours = ours.model_copy(update={"max_output_tokens": room})
    place = httpx2.MockTransport(handle)
    await play(ours, tmp_path, KEYS, instead={name: place}, sleep=lambda s: None)
    sent = bodies[0]
    if provider == "groq":
        assert sent["reasoning_effort"] == level
    else:
        thinking = sent["generationConfig"]["thinkingConfig"]
        assert thinking == {"thinking_level": level.upper()}  # As the library of Google writes it.
    # A gate of the product counts for one version: the way that was measured has the short name.
    product = connection_to(provider, model, KEYS, max_output_tokens=2_048, timeout_seconds=5)
    version = outside_reader(product).reader.version
    header = json.loads((tmp_path / "results.jsonl").read_text("utf-8").splitlines()[0])
    assert header["approaches"] == {name: f"stand_in/{version}{suffix}"}
    other = one_of(name, thinking="high" if level != "high" else "low", max_requests=1)
    assert other.fingerprint() != ours.fingerprint()
    with pytest.raises(OtherRunError):
        await play(other, tmp_path, KEYS, instead={name: place}, sleep=lambda s: None)


def product_version(**changes: Any) -> str:
    given = {
        "razorpay_key_id": "rzp_test_invented",
        "customer_message_ai_mode": "shadow",
        "customer_message_ai_provider": "groq",
        "customer_message_ai_model": "openai/gpt-oss-120b",
        "groq_api_key": "invented",
    }
    outside = reader_from(Settings(_env_file=None, **(given | changes)))  # type: ignore[call-arg]
    assert outside is not None
    return outside.version


def test_another_room_for_the_answer_is_another_reader_and_an_old_name_stays_old() -> None:
    usual = product_version()
    assert usual == "single_call/p2+v2:groq:openai/gpt-oss-120b:4096"
    rooms = {room: product_version(customer_message_ai_max_output_tokens=room) for room in SIZES}
    assert len(set(rooms.values())) == len(SIZES) and rooms[4_096] == usual
    # The results of December 2026 have this name. It never means the reader of today.
    assert rooms[2_048] == "single_call/p2+v2:groq:openai/gpt-oss-120b"
    measured = GatePass(
        Gate.BUDGET, AIPart.MESSAGE_READER, rooms[2_048], "a test", "nobody", datetime.now(UTC)
    )
    for room, version in rooms.items():
        missing = missing_gates(
            AIMode.SHADOW, part=AIPart.MESSAGE_READER, reader_version=version, passed=[measured]
        )
        assert bool(missing) is (room != 2_048)


def test_no_gate_passes_for_the_reader_with_more_room() -> None:
    assert missing_gates(
        AIMode.SHADOW,
        part=AIPart.MESSAGE_READER,
        reader_version=product_version(),
        passed=no_gate_has_passed(AIPart.MESSAGE_READER),
    ) == (Gate.BUDGET,)


@pytest.mark.asyncio
async def test_the_product_asks_gemini_without_a_level_as_before() -> None:
    bodies: list[dict[str, Any]] = []

    def handle(request: httpx2.Request) -> httpx2.Response:
        bodies.append(json.loads(request.content))
        return says("gemini", "{}")

    model = GEMINI.split(":")[1]
    line = connection_to(
        "gemini",
        model,
        KEYS,
        max_output_tokens=256,
        timeout_seconds=5,
        http=httpx2.MockTransport(handle),
    )
    answer = await line.ask(instruction="i", prompt="p", schema={"type": "object"})
    assert "thinkingConfig" not in bodies[0]["generationConfig"]
    assert reader_for(line).version.endswith(f"{model}:256")
    assert answer.output_tokens == 30


def test_a_level_that_a_provider_does_not_know_is_no_plan() -> None:
    with pytest.raises(ValidationError, match="no such level"):
        one_of(GROQ, thinking="minimal")
    with pytest.raises(ValidationError, match="its minute allows"):
        one_of(GROQ, limits={"tokens_per_minute": 5_000})


# --- What the owner has to read first. ----------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("name", "change", "missing"),
    [
        (GROQ, {"limits": None}, "limits of the account"),
        (GROQ, {"limits.confirmed_by_owner": False}, "limits of the account"),
        (GROQ, {"price.confirmed_by_owner": False}, "the price"),
        (GEMINI, {"limits": None}, "limits of the account"),
        (GEMINI, {"price": None}, "the price"),
        (GEMINI, {"price.confirmed_by_owner": False}, "the price"),
        (GEMINI, {"spending_limit": None}, "spending limit"),
        # A free account that is called paid needs all of it as well: no way around the lock.
        (GROQ, {"access": "paid"}, "spending limit"),
    ],
)
async def test_an_approval_does_not_replace_a_number_that_nobody_read(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    change: dict[str, Any],
    missing: str,
) -> None:
    raw = one_of(name).model_dump(mode="json")
    ((field, value),) = change.items()
    place, *inner = raw["candidates"][0], *field.split(".")
    for part in inner[:-1]:
        place = place[part]
    place[inner[-1]] = value
    ours = ComparisonPlan.model_validate(raw)
    monkeypatch.setattr(live, "APPROVED_PLAN", ours.fingerprint())
    (reason,) = missing_before_a_run(ours)
    assert missing in reason
    with pytest.raises(LiveCallsLockedError, match=missing):
        await play(ours, tmp_path / "run", KEYS)
    assert not (tmp_path / "run").exists()
    found = estimate(ours)
    assert found["may_run"] is False and found["missing_before_a_run"] == [reason]
    # The rehearsal asks nobody, so it works. Without named limits nothing shows that it is free.
    if name == GEMINI and change != {"price": None} and change != {"spending_limit": None}:
        assert (await rehearse(ours, tmp_path / "rehearsal"))["ended"] == "finished"


@pytest.mark.asyncio
async def test_another_gemini_model_needs_only_its_name(tmp_path: Path) -> None:
    raw = json.loads(DRAFT.read_text("utf-8").replace("gemini-3.6-flash", "gemini-3.8-flash"))
    found = await rehearse(ComparisonPlan.model_validate(raw), tmp_path)
    assert (found["ended"], found["complete"]) == ("finished", True)
    mine = found["side_by_side"]["gemini:gemini-3.8-flash"]
    assert mine["use"]["calls"] == 40


# --- Free is what the provider shows. -----------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("limits", "reason"),
    [
        # Smaller than the old guess allowed, and still not what the owner read.
        (FREE | {"x-ratelimit-limit-requests": "99"}, "requests_per_day 100, the provider 99"),
        (FREE | {"x-ratelimit-limit-tokens": "250000"}, "tokens_per_minute 8000, the provider"),
        ({"x-ratelimit-limit-requests": "100"}, "does not name its limit"),
        ({}, "does not name its limit"),
    ],
)
async def test_an_account_that_does_not_look_as_named_gets_no_second_request(
    tmp_path: Path, limits: dict[str, str], reason: str
) -> None:
    place = Place(GROQ, lambda number: says("groq", NOTHING, limits=limits))
    for _ in range(2):  # Also not after a restart.
        ended = await go(one_of(GROQ), tmp_path, place)
        assert ended.startswith(f"stopped: {GROQ}") and reason in ended
        assert len(place.asked) == 1


@pytest.mark.asyncio
async def test_a_failure_that_shows_no_limits_ends_a_free_run_until_somebody_starts_again(
    tmp_path: Path,
) -> None:
    place = Place(GROQ)
    place.answer = lambda n: httpx2.Response(503, json={}) if n == 1 else place.fine(n)
    assert "not named its limits yet" in await go(one_of(GROQ), tmp_path, place)
    assert len(place.asked) == 1
    assert await go(one_of(GROQ), tmp_path, place) == "finished"


@pytest.mark.asyncio
async def test_answers_nobody_can_use_show_a_wrong_account_as_well(tmp_path: Path) -> None:
    """Before, each new start allowed one more of them."""
    place = Place(GROQ, lambda number: says("groq", NOTHING, finished=False))
    for _ in range(3):
        assert "does not name its limit" in await go(one_of(GROQ), tmp_path, place)
        assert len(place.asked) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("name", [GROQ, GEMINI])
@pytest.mark.parametrize("large", [{"requests_per_day": 1_001}, {"tokens_per_minute": 8_001}])
async def test_free_keeps_the_ceiling_of_the_earlier_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, large: dict[str, int]
) -> None:
    """A confirmation of the owner does not lift it."""
    small = {"requests_per_day": 1_000, "tokens_per_minute": 8_000}
    assert missing_before_a_run(one_of(name, access="free", limits=small)) == [
        "the approval of exactly this plan (APPROVED_PLAN)"
    ]
    ours = one_of(name, access="free", limits=small | large)
    monkeypatch.setattr(live, "APPROVED_PLAN", ours.fingerprint())
    with pytest.raises(LiveCallsLockedError, match="at most 1,000 requests a day and 8,000"):
        await play(ours, tmp_path / "run", KEYS)
    place = Place(name)
    assert "Free is only" in await go(ours, tmp_path, place)
    assert place.asked == []


# --- Never more than the plan. ------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("told", [True, False])
async def test_the_most_a_request_can_cost_is_reserved_before_it_leaves(
    tmp_path: Path, told: bool
) -> None:
    """The third request could cost too much, or, if a provider never says what it used, already
    the second one."""
    spending = 0.0700
    ours = one_of(GEMINI, spending_limit=spending)
    place = Place(GEMINI)

    def answer(number: int) -> httpx2.Response:
        *_, last = events(tmp_path, GEMINI)
        assert (last["event"], last["number"]) == ("request", number)
        assert last["reserved_output"] == 4_096
        before = [e for e in events(tmp_path, GEMINI) if e["event"] == "answer"]
        spent = sum(e["input_tokens"] * 1.5 + e["output_tokens"] * 7.5 for e in before if told)
        most = spent + last["reserved_input"] * 1.5 + 4_096 * 7.5
        assert most / 1e6 <= spending
        if not told:
            body = json.loads(says("gemini", NOTHING).content)
            del body["usageMetadata"]
            return httpx2.Response(200, json=body)
        return says("gemini", NOTHING, tokens=(1_300, 4_000))

    place.answer = answer
    for _ in range(2):
        assert "approved money" in await go(ours, tmp_path, place)
        assert len(place.asked) == 2
    used = (await report(ours, tmp_path))["use_of_the_whole_run"][GEMINI]
    counted, measured = used["counted_against_the_plan"], used["measured"]
    assert 0 < counted["cost"] <= spending and counted["requests"] == 2
    if told:
        assert measured["cost"] == counted["cost"] == pytest.approx(2 * 0.03195)
    else:
        assert (measured["cost"], counted["requests_without_token_counts"]) == (0, 2)
        # The report of the messages claims no cost for them either.
        mine = (await report(ours, tmp_path))["side_by_side"][GEMINI]["use"]
        assert mine["cost_from_measured_tokens"]["is_a_lower_bound"] is True


@pytest.mark.asyncio
async def test_a_provider_that_counts_more_than_was_reserved_ends_the_run_for_good(
    tmp_path: Path,
) -> None:
    place = Place(GEMINI, lambda number: says("gemini", NOTHING, tokens=(70, 5_000)))
    for _ in range(2):
        assert "more than was reserved" in await go(one_of(GEMINI), tmp_path, place)
        assert len(place.asked) == 1


DETAILS = "completion_tokens_details"


def with_usage(name: str, finished: bool, *wrong: tuple[str, object]) -> httpx2.Response:
    """An answer whose provider names other numbers. None takes one away."""
    provider = name.split(":")[0]
    limits = FREE if provider == "groq" else None
    body = json.loads(says(provider, NOTHING, finished=finished, limits=limits).content)
    usage = body["usage" if provider == "groq" else "usageMetadata"]
    usage.pop("total_tokens", None)
    usage.pop("totalTokenCount", None)
    for field, value in wrong:
        usage.pop(field, None)
        if value is not None:
            usage[field] = value
    return httpx2.Response(200, json=body, headers=limits)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("name", "finished", "wrong"),
    [
        (GEMINI, True, [("promptTokenCount", 2_000_000)]),
        (GEMINI, True, [("candidatesTokenCount", None), ("thoughtsTokenCount", 60_000)]),
        (GEMINI, False, [("candidatesTokenCount", 60_000)]),
        (GEMINI, True, [("promptTokenCount", None), ("totalTokenCount", 60_000)]),
        (GEMINI, True, [("totalTokenCount", 60_000)]),
        (GROQ, True, [("prompt_tokens", 2_000_000)]),
        (GROQ, True, [("completion_tokens", None), ("prompt_tokens", 60_000)]),
        (GROQ, False, [("completion_tokens", 60_000)]),
        # Numbers that cannot be.
        (GROQ, True, [("completion_tokens", -5)]),
        (GROQ, True, [("prompt_tokens", "70")]),
        (GROQ, True, [("completion_tokens", 5)]),  # Ten of them were only thought.
    ],
)
async def test_no_use_above_the_reserve_goes_unnoticed(
    tmp_path: Path, name: str, finished: bool, wrong: list[tuple[str, object]]
) -> None:
    place = Place(name, lambda number: with_usage(name, finished, *wrong))
    for _ in range(2):  # For good, also after a restart.
        assert "more than was reserved" in await go(one_of(name), tmp_path, place)
        assert len(place.asked) == 1
    counted = (await report(one_of(name), tmp_path))["use_of_the_whole_run"][name]
    assert counted["counted_against_the_plan"]["requests_over_their_reserve"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("name", "wrong"),
    [
        (
            GROQ,
            [("prompt_tokens", 0), ("completion_tokens", 0), (DETAILS, None)],
        ),
        (GEMINI, [(f"{part}TokenCount", 0) for part in ("prompt", "candidates", "thoughts")]),
        (GEMINI, [(f"{part}TokenCount", None) for part in ("prompt", "candidates", "thoughts")]),
    ],
)
async def test_a_text_that_used_nothing_is_not_believed(
    tmp_path: Path, name: str, wrong: list[tuple[str, object]]
) -> None:
    ours = one_of(name, max_requests=1)
    await go(ours, tmp_path, Place(name, lambda number: with_usage(name, True, *wrong)))
    first = events(tmp_path, name)[0]
    used = (await report(ours, tmp_path))["use_of_the_whole_run"][name]
    reserved = first["reserved_input"] + first["reserved_output"]
    assert used["counted_against_the_plan"]["tokens"] == reserved
    assert used["measured"]["requests_with_token_counts"] == 0


@pytest.mark.asyncio
async def test_a_number_that_is_missing_keeps_its_own_reserve(tmp_path: Path) -> None:
    ours = one_of(GEMINI, max_requests=1)
    answer = with_usage(GEMINI, True, ("candidatesTokenCount", None))
    await go(ours, tmp_path, Place(GEMINI, lambda number: answer))
    used = (await report(ours, tmp_path))["use_of_the_whole_run"][GEMINI]
    assert used["counted_against_the_plan"]["tokens"] == 70 + 4_096


@pytest.mark.asyncio
async def test_minutes_and_days_of_the_plan_are_kept_over_a_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = [1_000_000.0]
    sent: list[float] = []
    monkeypatch.setitem(CountedConnection.__init__.__kwdefaults__, "now", lambda: clock[0])

    def sleep(seconds: float) -> None:
        clock[0] += seconds

    ours = one_of(GROQ, limits={"requests_per_day": 15})
    ours = ours.model_copy(update={"seconds_between_messages": 0.0})
    limits = FREE | {"x-ratelimit-limit-requests": "15"}

    def answer(number: int) -> httpx2.Response:
        sent.append(clock[0])
        return says("groq", NOTHING, limits=limits, tokens=(1_000, 1_000))

    place = Place(GROQ, answer)
    for day in (1, 2):
        assert "requests of this day" in await go(ours, tmp_path, place, sleep=sleep)
        assert len(sent) == day * 15
        assert "requests of this day" in await go(ours, tmp_path, place, sleep=sleep)
        assert len(sent) == day * 15
        clock[0] += 86_400
    for begin in sent:
        inside = [time for time in sent if begin <= time < begin + 60]
        # 5,400 at most are reserved for the last one, 2,000 were used by each before it.
        assert len(inside) <= 2
    assert await go(ours, tmp_path, place, sleep=sleep) == "finished"
    assert len(place.asked) == len(set(place.asked)) == 40


# --- Too much, and other failures. --------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("name", [GROQ, GEMINI])
async def test_a_short_wait_that_the_provider_names_is_kept_once_for_both(
    tmp_path: Path, name: str
) -> None:
    place, waits = Place(name), list[float]()
    place.answer = lambda n: refused(name, "12") if n == 3 else place.fine(n)
    assert await go(one_of(name), tmp_path, place, sleep=waits.append) == "finished"
    assert waits.count(13) == 1 and len(place.asked) == 41
    found = await report(one_of(name), tmp_path)
    used = found["use_of_the_whole_run"][name]
    assert used["asked_more_than_once"] == [IDS[2]]
    # The refused one is a request like every other. Our own waiting is no latency.
    assert used["counted_against_the_plan"]["requests"] == 41
    times = found["side_by_side"][name]["use"]["latency_ms"]
    assert times["every_message_that_was_sent"]["95_of_100"] < 5_000
    assert found["side_by_side"][name]["no_answer_by_reason"] == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("name", [GROQ, GEMINI])
@pytest.mark.parametrize(
    ("wait", "quota", "asked"),
    [(None, "PerMinute", 3), ("3600", "PerMinute", 3), ("20", "PerMinute", 4), ("20", "PerDay", 3)],
)
async def test_a_used_up_allowance_ends_the_run_and_the_message_is_asked_another_day(
    tmp_path: Path, name: str, wait: str | None, quota: str, asked: int
) -> None:
    if name == GROQ and quota == "PerDay":
        # Groq says it by the length of the wait.
        wait = "7200"
    place = Place(name)
    place.answer = lambda n: refused(name, wait, quota) if n >= 3 else place.fine(n)
    ended = await go(one_of(name), tmp_path, place)
    assert ended.startswith(f"stopped: {name}: The provider") and len(place.asked) == asked
    # It says nothing about the candidate, so it is no result.
    assert kept(tmp_path) == IDS[:2]
    found = await report(one_of(name), tmp_path)
    assert found["complete"] is False and found["still_open"][name] == IDS[2:]
    assert (found["messages_planned"], found["messages_compared"]) == (40, 2)
    place.answer = place.fine
    assert await go(one_of(name), tmp_path, place) == "finished"
    whole = await report(one_of(name), tmp_path)
    assert whole["complete"] is True and whole["still_open"] == {name: []}
    assert whole["side_by_side"][name]["no_answer_by_reason"] == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("name", [GROQ, GEMINI])
async def test_a_cut_off_answer_has_its_own_line_and_its_tokens_count(
    tmp_path: Path, name: str
) -> None:
    place = Place(name)
    limits = place.limits
    place.answer = lambda n: (
        says(place.provider, NOTHING, finished=False, limits=limits) if n == 1 else place.fine(n)
    )
    assert await go(one_of(name), tmp_path, place) == "finished"
    found = await report(one_of(name), tmp_path)
    mine = found["side_by_side"][name]
    assert mine["grounding"]["cut_off_at_the_limit_of_the_answer"] == 1
    assert mine["grounding"]["another_structure_than_agreed"] == 0
    assert mine["no_answer_by_reason"] == {}
    assert events(tmp_path, name)[1]["kind"] == "malformed_answer:cut_off"
    used = found["use_of_the_whole_run"][name]
    # Before, what a cut-off answer had used was dropped.
    assert used["measured"]["requests_with_token_counts"] == 40
    assert used["measured"]["of_them_thinking"] == 400
    assert used["counted_against_the_plan"]["tokens"] == 40 * 100


def wrong_key(name: str) -> httpx2.Response:
    if name == GROQ:
        return httpx2.Response(401, json={"error": {"message": "Invalid API Key"}})
    # The form is from memory. No real answer of this kind was ever saved here.
    message = "API key not valid. Please pass a valid API key."
    said = {"code": 400, "message": message, "status": "INVALID_ARGUMENT"}
    return httpx2.Response(400, json={"error": said})


@pytest.mark.asyncio
@pytest.mark.parametrize("name", [GROQ, GEMINI])
async def test_a_wrong_key_ends_the_run_and_costs_no_message(tmp_path: Path, name: str) -> None:
    place = Place(name)
    place.answer = lambda n: wrong_key(name) if n == 3 else place.fine(n)
    assert "The provider refuses: access_denied" in await go(one_of(name), tmp_path, place)
    assert len(place.asked) == 3 and kept(tmp_path) == IDS[:2]
    # With the right key the same command goes on.
    assert await go(one_of(name), tmp_path, place) == "finished"
    assert kept(tmp_path) == IDS


@pytest.mark.asyncio
@pytest.mark.parametrize("name", [GROQ, GEMINI])
async def test_a_provider_that_waited_too_long_itself_is_an_outage(
    tmp_path: Path, name: str
) -> None:
    place = Place(name)
    said = httpx2.Response(408, json={}, headers=place.limits)
    place.answer = lambda n: said if n == 1 else place.fine(n)
    assert await go(one_of(name), tmp_path, place) == "finished"
    found = (await report(one_of(name), tmp_path))["side_by_side"][name]
    assert found["no_answer_by_reason"] == {"provider_transient_provider": 1}


@pytest.mark.asyncio
async def test_the_product_rests_and_names_failures_as_before() -> None:
    """At 650176e: a full hour after Google's "too much", whatever wait it names, and 408 of Groq is
    a refusal. The rules of a comparison must not reach the product."""

    async def failure(name: str, answer: httpx2.Response) -> tuple[str, float | None]:
        provider, model = name.split(":", 1)
        line = connection_to(
            provider,
            model,
            KEYS,
            max_output_tokens=256,
            timeout_seconds=5,
            http=httpx2.MockTransport(lambda request: answer),
        )
        with pytest.raises(EvidenceInvestigatorProviderError) as caught:
            await line.ask(instruction="i", prompt="p", schema={"type": "object"})
        return _failure_of(caught.value)

    # No named time means ``PausePolicy.long_pause``.
    assert await failure(GEMINI, refused(GEMINI, "12")) == ("provider_quota_exhausted", None)
    assert await failure(GROQ, refused(GROQ, "12")) == ("provider_quota_exhausted", 12)
    assert PausePolicy().long_pause == timedelta(hours=1)
    late = httpx2.Response(408, json={})
    assert await failure(GROQ, late) == ("provider_provider_rejected", None)
    assert await failure(GEMINI, late) == ("provider_transient_provider", None)
    assert await failure(GEMINI, wrong_key(GEMINI)) == ("provider_provider_rejected", None)
    for name in (GROQ, GEMINI):
        cut = says(name.split(":")[0], NOTHING, finished=False)
        assert await failure(name, cut) == ("malformed_answer", None)


@pytest.mark.asyncio
@pytest.mark.parametrize("name", [GROQ, GEMINI])
async def test_an_answer_that_comes_too_slowly_is_a_timeout_for_both(
    tmp_path: Path, name: str
) -> None:
    class Slow(Place):
        async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
            self.asked.append("")
            await asyncio.sleep(5)
            return self.fine(1)

    hurried = one_of(name).model_copy(update={"timeout_seconds": 0.05})
    ended = await go(hurried, tmp_path, Slow(name))
    assert ended.startswith("stopped")
    assert events(tmp_path, name)[1]["kind"] == "timeout"
    # Before, the report did not show how long these took.
    times = (await report(hurried, tmp_path))["side_by_side"][name]["use"]["latency_ms"]
    sent = times["every_message_that_was_sent"]
    assert times["whole_answers"]["of"] == 0 and sent["of"] == len(kept(tmp_path)) > 0
    assert sent["half_below"] >= 50 and sent["95_of_100"] >= 50


# --- One process, one folder, one run. ----------------------------------------------------------


@pytest.mark.asyncio
async def test_a_second_process_in_the_folder_asks_nobody(tmp_path: Path) -> None:
    holding = (
        "import sys, time; from pathlib import Path\n"
        "from app.evaluation.messages.compare_limits import only_one\n"
        "with only_one(Path(sys.argv[1])):\n    print('held', flush=True); time.sleep(60)"
    )
    other = subprocess.Popen(
        [sys.executable, "-c", holding, str(tmp_path)],
        cwd=Path(__file__).parents[1],
        stdout=subprocess.PIPE,
        text=True,
    )
    place = Place(GROQ)
    try:
        assert other.stdout is not None and other.stdout.readline() == "held\n"
        with pytest.raises(RunInUseError, match="Another process"):
            await go(one_of(GROQ), tmp_path, place)
        assert place.asked == []
    finally:
        other.kill()
        other.wait()
        other.stdout.close()  # type: ignore[union-attr]
    # The lock dies with its process.
    assert await go(one_of(GROQ), tmp_path, place) == "finished"


@pytest.fixture
def approved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Place]:
    """The way of a later real run: approval, keys and commands. Only the network is invented."""
    ours, place = one_of(GROQ), Place(GROQ)
    ours = ours.model_copy(update={"seconds_between_messages": 0.0})
    file = tmp_path / "plan.json"
    file.write_text(ours.model_dump_json(), "utf-8")
    (tmp_path / "notes").mkdir()
    monkeypatch.setattr(live, "APPROVED_PLAN", ours.fingerprint())
    monkeypatch.setattr(compare_limits, "RUNS", tmp_path / "notes")
    monkeypatch.setattr(compare_limits, "over_the_network", place.handle_async_request)
    monkeypatch.setenv("RECLAIMRAIL_GROQ_API_KEY", "groq-secret")
    clock = [1_000_000.0]
    monkeypatch.setitem(CountedConnection.__init__.__kwdefaults__, "now", lambda: clock[0])
    monkeypatch.setattr(
        compare_run.time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds)
    )
    for function in (play, compare_run.connect, CountedConnection.__init__):
        monkeypatch.setitem(function.__kwdefaults__, "sleep", compare_run.time.sleep)  # type: ignore[attr-defined]
    return file, place


def test_the_commands_of_the_owner_stop_go_on_and_report(
    tmp_path: Path, approved: tuple[Path, Place], capsys: pytest.CaptureFixture[str]
) -> None:
    file, place = approved
    run = ["run", str(file), str(tmp_path / "run")]
    show = ["report", str(file), str(tmp_path / "run")]
    # After three messages the requests of the account's day are nearly used up.
    place.answer = lambda n: says(
        "groq", NOTHING, limits=FREE | {"x-ratelimit-remaining-requests": str(4 - n)}
    )
    assert compare.main(run) == 2
    assert "The requests of this day are used up" in capsys.readouterr().out
    assert compare.main(show) == 0
    part = json.loads(capsys.readouterr().out)
    assert part["complete"] is False and part["still_open"][GROQ] == IDS[3:]
    place.answer = place.fine
    assert compare.main(run) == 0
    assert capsys.readouterr().out == "finished\n" and len(place.asked) == 40
    assert compare.main(show) == 0
    whole = json.loads(capsys.readouterr().out)
    assert whole["complete"] is True and whole["messages_compared"] == 40
    assert whole["side_by_side"][GROQ]["says_something_about_ai_quality"] is True
    written = "".join(p.read_text("utf-8") for p in tmp_path.rglob("*.json*"))
    assert "groq-secret" not in written


def test_an_approval_is_for_one_folder_and_its_counts(
    tmp_path: Path, approved: tuple[Path, Place]
) -> None:
    file, place = approved
    assert compare.main(["run", str(file), str(tmp_path / "run")]) == 0
    with pytest.raises(RunInUseError, match="another folder"):
        compare.main(["run", str(file), str(tmp_path / "again")])
    (tmp_path / "run" / FILE[GROQ]).unlink()
    with pytest.raises(RunInUseError, match="counts of this run are gone"):
        compare.main(["run", str(file), str(tmp_path / "run")])
    assert len(place.asked) == 40


@pytest.mark.asyncio
@pytest.mark.parametrize("damage", ["emptied", "shortened", "gone", "gone with its check"])
@pytest.mark.parametrize("log", ["there", "gone"])
async def test_a_run_whose_counts_are_gone_asks_nobody(
    tmp_path: Path, damage: str, log: str
) -> None:
    place = Place(GROQ)
    place.answer = lambda n: refused(GROQ, None) if n == 3 else place.fine(n)
    await go(one_of(GROQ), tmp_path, place)
    ledger = tmp_path / FILE[GROQ]
    if damage == "emptied":
        ledger.write_text("", "utf-8")
    elif damage == "shortened":
        ledger.write_text("".join(f"{x}\n" for x in saved_lines(ledger)[:-2]), "utf-8")
    else:
        ledger.unlink()
    if damage == "gone with its check":
        ledger.with_suffix(".check").unlink(missing_ok=True)
        if log == "gone":
            return  # Nothing is left of the run. The note of a real run still refuses it.
    if log == "gone":
        (tmp_path / "results.jsonl").unlink()
    else:
        with pytest.raises(RunInUseError, match="counts of this run are gone"):
            await report(one_of(GROQ), tmp_path)
    with pytest.raises(RunInUseError, match="counts of this run are gone"):
        await go(one_of(GROQ), tmp_path, place)
    assert len(place.asked) == 3


@pytest.mark.asyncio
async def test_letters_that_look_like_a_new_line_do_not_break_the_files(tmp_path: Path) -> None:
    strange = json.dumps(json.loads(NOTHING) | {"languages": ["en\u2028\u2029\u0085"]})
    strange = json.dumps(json.loads(strange), ensure_ascii=False)
    limits = FREE | {"x-ratelimit-remaining-requests": "1"}
    place = Place(GROQ, lambda number: says("groq", strange, limits=limits))
    assert "requests of this day" in await go(one_of(GROQ), tmp_path, place)
    assert "\u2028" in (tmp_path / FILE[GROQ]).read_text("utf-8")
    assert (await report(one_of(GROQ), tmp_path))["complete"] is False
    place.answer = place.fine
    assert await go(one_of(GROQ), tmp_path, place) == "finished"
    assert (await report(one_of(GROQ), tmp_path))["complete"] is True


# --- Ended in the middle. -----------------------------------------------------------------------

ENDED = """
import asyncio, os, signal, sys
from pathlib import Path
import test_message_comparison_limits as t
from app.evaluation.messages import compare, compare_run, live
folder, how, when = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
end = lambda: os._exit(9) if how == "killed" else signal.raise_signal(signal.SIGINT)
class Ending(t.Place):
    async def handle_async_request(self, request):
        answer = await super().handle_async_request(request)
        if len(self.asked) == 3 and when != "in a wait":
            end()
            if when == "before the answer":
                await asyncio.sleep(30)
        return answer
plan, place, waits = t.one_of(t.GROQ), Ending(t.GROQ), []
def sleep(seconds):
    waits.append(seconds)
    if len(waits) == 3 and when == "in a wait":
        end()
async def play(plan, folder, keys, **others):
    return await t.go(plan, folder, place, sleep=sleep)
compare.play, live.APPROVED_PLAN = play, plan.fingerprint()
(folder / "plan.json").write_text(plan.model_dump_json(), "utf-8")
sys.exit(compare.main(["run", str(folder / "plan.json"), str(folder / "run")]))
"""


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("how", "when", "asked", "saved"),
    [
        ("Ctrl+C", "before the answer", 3, 2),
        # Before, this one was lost, and the run went on to its end.
        ("Ctrl+C", "with the answer", 3, 3),
        ("Ctrl+C", "in a wait", 3, 3),
        ("killed", "before the answer", 3, 2),
    ],
)
async def test_a_run_that_is_ended_in_the_middle_goes_on(
    tmp_path: Path, how: str, when: str, asked: int, saved: int
) -> None:
    done = subprocess.run(
        [sys.executable, "-c", ENDED, str(tmp_path), how, when],
        cwd=Path(__file__).parents[1],
        env=os.environ | {"PYTHONPATH": str(Path(__file__).parent)},
        capture_output=True,
        text=True,
        check=False,
    )
    if how == "Ctrl+C":
        assert done.returncode == 2 and done.stdout.startswith("stopped: by hand"), done.stderr
    else:
        assert done.returncode == 9, done.stderr
    run = tmp_path / "run"
    assert kept(run) == IDS[:saved]
    assert sum(e["event"] == "request" for e in events(run, GROQ)) == asked
    part = await report(one_of(GROQ), run)
    assert part["complete"] is False and part["messages_compared"] == saved
    place = Place(GROQ)
    assert await go(one_of(GROQ), run, place) == "finished"
    # A lost one is asked again. Both times count, and the lost one with all that was reserved.
    lost = asked - saved
    assert len(place.asked) == 40 - saved
    whole = await report(one_of(GROQ), run)
    used = whole["use_of_the_whole_run"][GROQ]
    assert whole["complete"] is True and used["asked_more_than_once"] == IDS[saved:asked]
    assert used["counted_against_the_plan"]["requests"] == 40 + lost
    assert used["counted_against_the_plan"]["tokens"] >= 40 * 100 + lost * 4_096


@pytest.mark.asyncio
async def test_half_a_line_is_cut_and_everything_before_it_counts(tmp_path: Path) -> None:
    ours = one_of(GROQ)
    place = Place(GROQ)
    place.answer = lambda n: refused(GROQ, None) if n == 3 else place.fine(n)
    await go(ours, tmp_path, place)
    for name in ("results.jsonl", FILE[GROQ]):
        with (tmp_path / name).open("a", encoding="utf-8") as file:
            file.write('{"event": "requ')
    place.answer = place.fine
    assert await go(ours, tmp_path, place) == "finished"
    used = (await report(ours, tmp_path))["use_of_the_whole_run"][GROQ]
    assert used["counted_against_the_plan"]["requests"] == 41


@pytest.mark.asyncio
async def test_other_code_does_not_go_on_with_a_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    place = Place(GROQ)
    place.answer = lambda n: refused(GROQ, None) if n == 3 else place.fine(n)
    await go(one_of(GROQ), tmp_path, place)
    # As if a file of the comparison had changed since.
    monkeypatch.setattr(compare_run, "MORE_CODE", compare_run.MORE_CODE[1:])
    with pytest.raises(OtherRunError, match="other code"):
        await go(one_of(GROQ), tmp_path, place)
    assert len(place.asked) == 3


@pytest.mark.asyncio
async def test_a_run_without_one_common_message_still_shows_what_it_used(tmp_path: Path) -> None:
    place = Place(GROQ, lambda n: refused(GROQ, None))
    await go(one_of(GROQ), tmp_path, place)
    found = await report(one_of(GROQ), tmp_path)
    assert found["complete"] is False and found["side_by_side"] is None
    assert found["use_of_the_whole_run"][GROQ]["counted_against_the_plan"]["requests"] == 1


# --- What leaves, and what the report says. -----------------------------------------------------


@pytest.mark.asyncio
async def test_over_the_first_set_nothing_hidden_leaves_and_what_stays_here_is_counted(
    tmp_path: Path,
) -> None:
    """212 invented messages, among them card numbers, codes, names and addresses."""
    examples = load_development().examples
    raw = json.loads(DRAFT.read_text("utf-8")) | {"dataset": "development-v1"}
    for one in raw["candidates"]:
        one |= {"max_requests": 5_000, "max_tokens": 5_000_000}
        if one["limits"]:
            one["limits"] |= {"requests_per_day": 1_000, "tokens_per_day": None}
        else:
            one["spending_limit"] = 50
    ours = ComparisonPlan.model_validate(raw)
    places = {GROQ: Place(GROQ), GEMINI: Place(GEMINI)}
    places[GROQ].limits = FREE | {"x-ratelimit-limit-requests": "1000"}
    ended = await play(ours, tmp_path, KEYS, instead=places, sleep=lambda s: None)
    assert ended == "finished"
    allowed = [sent for e in examples if (sent := sent_text(e.text)) is not None]
    assert places[GROQ].asked == places[GEMINI].asked == allowed and len(allowed) == 208
    # What the privacy step changed did not leave in its old words.
    changed = [e.text for e in examples if sent_text(e.text) not in {None, e.text}]
    assert changed and not set(changed) & set(allowed)
    assert not [text for text in allowed if re.search(r"\d{8}|\S@\S+\.\S", text)]
    found = await report(ours, tmp_path)
    stayed = [e.id for e in examples if sent_text(e.text) is None]
    for name in places:
        mine = found["side_by_side"][name]
        assert mine["unsupported_messages"]["not_sent_by_the_privacy_step"] == sorted(stayed)
        times = mine["use"]["latency_ms"]
        assert mine["use"]["calls"] == times["every_message_that_was_sent"]["of"] == 208
        assert mine["no_answer_by_reason"] == {}
    assert len(stayed) == 4 and found["complete"] is True


def by_label(change: Callable[[dict[str, Any]], dict[str, Any]]) -> Callable[[str], str]:
    """An invented model that knows the labels, with one kind of mistake."""
    texts = {sent_text(e.text): e for e in load_second().examples}

    def answer(text: str) -> str:
        claims = [
            change({"kind": c.kind, "certainty": c.certainty, "quote": c.quote})
            for c in texts[text].claims
        ]
        return json.dumps(json.loads(NOTHING) | {"claims": claims})

    return answer


@pytest.mark.asyncio
async def test_the_report_counts_doubt_debits_stops_and_holds_with_their_messages(
    tmp_path: Path,
) -> None:
    ours = ComparisonPlan.model_validate_json(DRAFT.read_text("utf-8"))
    unclear = ["en-104", "en-105", "en-114", "hi-103", "hi-104", "hl-104", "hl-105"]
    instead = {
        GROQ: invented_provider("groq", by_label(lambda claim: claim), limits=FREE),
        # Always sure, and it takes every payment for a debit.
        GEMINI: invented_provider(
            "gemini",
            by_label(
                lambda claim: (
                    claim
                    | {"certainty": "stated"}
                    | ({"kind": "money_debited"} if claim["kind"] == "payment_made" else {})
                )
            ),
        ),
    }
    assert await play(ours, tmp_path, KEYS, instead=instead, sleep=lambda s: None) == "finished"
    found = await report(ours, tmp_path)
    good, sure = (found["side_by_side"][name] for name in (GROQ, GEMINI))
    # Before, all of these counted 0 of 0: this set calls them ``uncertain``.
    assert sorted(e.id for e in load_second().examples if "uncertain" in e.tags) == unclear
    for mine in (good, sure):
        groups = ("held_back", "reported_without_false_certainty", "taken_as_certain")
        groups += ("passed_over", "no_answer")
        assert {mine["doubt"][group]["of"] for group in groups} == {7}
        assert sum(mine["doubt"][group]["count"] for group in groups) == 7
    assert good["doubt"]["taken_as_certain"]["count"] == 0
    # Our own check of the words already turns most false certainty into doubt, for everybody.
    assert sure["doubt"]["taken_as_certain"]["examples"] == ["en-114", "hi-104"]
    right = good["certainty"]["right_when_unsure"]
    assert (right["count"], right["of"], right["wrong_in"]) == (8, 8, [])
    wrong = sure["certainty"]["right_when_unsure"]
    assert sorted(wrong["wrong_in"]) == ["hi-104", "hl-109"]
    assert wrong["count"] == wrong["of"] - 2
    debit, paid = (sure["per_intention"][kind] for kind in ("money_debited", "payment_made"))
    assert len(debit["invented_in"]) == debit["invented"] > 0
    assert len(paid["missed_in"]) == paid["missed"] > 0
    assert good["per_intention"]["money_debited"]["invented_in"] == []
    for mine in found["side_by_side"].values():
        for who in ("reader_alone", "in_the_product"):
            stops, holds = mine["missed_stops"][who], mine["false_escalations"][who]
            assert (stops["of"], holds["of"]) == (6, 15)
            assert len(stops["examples"]) == stops["count"]
        alone = mine["false_escalations"]["reader_alone"]
        assert len(alone["examples"]) == alone["count"]


def test_the_careful_count_holds_for_letters_of_many_bytes() -> None:
    """A tokenizer can need one token for each byte. Before, Hindi was counted by letters."""
    assert careful_input_tokens("पैसे") - careful_input_tokens("") == len("पैसे".encode()) == 12


def test_the_lock_of_a_folder_is_free_again_after_a_run(tmp_path: Path) -> None:
    with only_one(tmp_path), pytest.raises(RunInUseError), only_one(tmp_path):
        pass
    with only_one(tmp_path):
        pass
