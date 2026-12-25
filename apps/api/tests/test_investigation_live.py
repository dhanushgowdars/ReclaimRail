"""The runner of the approved pilot, with invented answers. No request leaves this file."""

import json
from pathlib import Path
from typing import Any

import httpx2
import pytest

from app.evaluation.investigations import live
from app.evaluation.investigations.budget import CASE_ID
from app.evaluation.investigations.cases import FROZEN_SHA256, pilot_cases
from app.evaluation.investigations.live import PilotGate, PilotPlan, prompt_digest
from app.integrations.purchase_investigation_task import ANSWER_NAME
from tests.test_investigation_pilot import CASES, expected_answer

FREE = {
    "x-ratelimit-limit-requests": "100",
    "x-ratelimit-remaining-requests": "90",
    "x-ratelimit-limit-tokens": "8000",
}


def a_plan(**changes: Any) -> PilotPlan:
    return PilotPlan(
        **{
            "decision": "DEC-163",
            "frozen_sha256": FROZEN_SHA256,
            "prompt_sha256": prompt_digest(),
            "provider": "groq",
            "model": "openai/gpt-oss-120b",
            "cases": tuple(case.name for case in pilot_cases()),
            "approaches": ("single_call", "with_tools"),
            "max_requests": 36,
            "max_tokens": 144_000,
            "max_tokens_per_reading": 12_000,
            "max_output_tokens": 4_096,
            **changes,
        }
    )


class Provider:
    """Gives every case the answer it was built for, or what the test wants instead."""

    def __init__(self, *, tokens: tuple[int, int] = (2_500, 500)) -> None:
        self.tokens = tokens
        self.sent: list[dict[str, Any]] = []
        self.instead: list[httpx2.Response | Exception | tuple[str, dict[str, Any]]] = []
        self.always: tuple[str, dict[str, Any]] | None = None
        self.headers = dict(FREE)
        self.gate: PilotGate | None = None

    async def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.sent.append(json.loads(request.content))
        assert self.gate is not None and self.gate.reading is not None
        call = self.always or (ANSWER_NAME, expected_answer(CASES[self.gate.reading[0]]))
        if self.instead:
            other = self.instead.pop(0)
            if isinstance(other, Exception):
                raise other
            if isinstance(other, httpx2.Response):
                return other
            call = other
        read, written = self.tokens
        function = {"name": call[0], "arguments": json.dumps(call[1])}
        message = {"content": None, "tool_calls": [{"id": "call_1", "function": function}]}
        usage = {
            "prompt_tokens": read,
            "completion_tokens": written,
            "total_tokens": read + written,
            "completion_tokens_details": {"reasoning_tokens": 100},
        }
        return httpx2.Response(
            200,
            headers=self.headers,
            json={"model": "m", "choices": [{"message": message}], "usage": usage},
        )


def a_gate(folder: Path, provider: Provider, plan: PilotPlan) -> PilotGate:
    now = [0.0]

    async def sleep(seconds: float) -> None:
        now[0] += seconds

    gate = PilotGate(
        folder / "responses.jsonl", plan, send=provider, sleep=sleep, clock=lambda: now[0]
    )
    gate.headers |= provider.headers
    provider.gate = gate
    return gate


@pytest.fixture
def plan(monkeypatch: pytest.MonkeyPatch) -> PilotPlan:
    wanted = a_plan()
    monkeypatch.setattr(live, "APPROVED_PLAN", wanted.fingerprint())
    return wanted


async def played(plan: PilotPlan, folder: Path, provider: Provider) -> str:
    return await live.run(plan, folder, a_gate(folder, provider, plan), "not-a-key")


def results(folder: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in (folder / "results.jsonl").read_text("utf-8").splitlines()]


@pytest.mark.asyncio
async def test_without_an_open_approval_nothing_can_run(tmp_path: Path) -> None:
    provider, plan = Provider(), a_plan()
    assert live.APPROVED_PLAN is None
    with pytest.raises(live.LockedError):
        await played(plan, tmp_path, provider)
    assert provider.sent == []


@pytest.mark.asyncio
async def test_another_plan_or_prompt_is_refused(plan: PilotPlan, tmp_path: Path) -> None:
    with pytest.raises(live.LockedError):
        await played(a_plan(max_requests=35), tmp_path, Provider())
    with pytest.raises(live.LockedError):
        live.check_frozen(a_plan(prompt_sha256="0" * 64))
    with pytest.raises(ValueError):
        a_plan(max_requests=37)
    with pytest.raises(ValueError):
        a_plan(model="openai/gpt-oss-20b")


@pytest.mark.asyncio
async def test_a_run_is_saved_and_the_report_rebuilds_it(plan: PilotPlan, tmp_path: Path) -> None:
    assert await played(plan, tmp_path, Provider()) == "finished"
    assert len(results(tmp_path)) == 12

    report = await live.report(plan, tmp_path)

    assert report["complete"] and report["over_the_network"]["requests"] == 12
    # An investigator that looks up nothing further misses what two of the cases need.
    assert report["criteria"]["accepted_of_the_investigator"]["seen"] == 4
    assert report["criteria"]["cases_with_added_value"]["seen"] == 4
    assert report["single_call_cases_with_added_value"] == 5
    assert report["proposal"].startswith("propose the single call")
    refused = next(r for r in report["readings"] if r["approach"] == "with_tools")
    assert refused["answer"]["refused_because"] == ["finding_refused"]
    assert await played(plan, tmp_path, provider := Provider()) == "finished"
    assert provider.sent == []


@pytest.mark.asyncio
async def test_a_changed_answer_file_is_noticed(plan: PilotPlan, tmp_path: Path) -> None:
    await played(plan, tmp_path, Provider())
    log = tmp_path / "responses.jsonl"
    log.write_text(log.read_text("utf-8").replace('"body_sha256": "', '"body_sha256": "0', 1))
    with pytest.raises(ValueError, match="would not be the same"):
        await live.report(plan, tmp_path)


@pytest.mark.asyncio
async def test_no_request_can_break_the_limit_of_a_case(plan: PilotPlan, tmp_path: Path) -> None:
    """A model that thinks long and looks further: each answer may use only what is left."""
    provider = Provider(tokens=(3_300, 1_200))
    provider.always = ("get_purchase_payments", {"case_id": str(CASE_ID)})
    await played(plan, tmp_path, provider)
    for body in provider.sent:
        assert 900 <= body["max_completion_tokens"] <= 4_096
    looked = [r for r in results(tmp_path) if r["approach"] == "with_tools"]
    assert looked and all(r["tokens"] <= 12_000 and r["finished"] for r in looked)
    assert {r["stopped"] for r in looked} == {"token_budget_exhausted"}


@pytest.mark.asyncio
async def test_an_answer_of_the_model_is_never_asked_for_again(
    plan: PilotPlan, tmp_path: Path
) -> None:
    provider = Provider()
    provider.instead = [("no_such_function", {})]
    await played(plan, tmp_path, provider)
    first = results(tmp_path)[0]
    assert (first["finished"], first["stopped"], first["requests"]) == (
        True,
        "malformed_response",
        1,
    )
    await played(plan, tmp_path, again := Provider())
    assert again.sent == []


@pytest.mark.asyncio
async def test_a_failure_of_the_network_may_be_tried_once_more(
    plan: PilotPlan, tmp_path: Path
) -> None:
    provider = Provider()
    provider.instead = [httpx2.Response(503, headers=FREE, json={})]
    await played(plan, tmp_path, provider)
    assert results(tmp_path)[0]["finished"] is False
    assert not (await live.report(plan, tmp_path))["complete"]
    await played(plan, tmp_path, again := Provider())
    assert len(again.sent) == 1
    assert (await live.report(plan, tmp_path))["complete"]


@pytest.mark.asyncio
async def test_an_answer_that_got_lost_counts_in_full(plan: PilotPlan, tmp_path: Path) -> None:
    provider = Provider()
    provider.instead = [httpx2.ReadTimeout("late")]
    await played(plan, tmp_path, provider)
    await played(plan, tmp_path, again := Provider())
    lost = [r for r in results(tmp_path) if not r["finished"]]
    assert lost[0]["tokens"] > 4_096 and again.sent == []
    assert (await live.report(plan, tmp_path))["proposal"] == "not decided"


@pytest.mark.asyncio
async def test_a_wrong_answer_that_passed_our_check_stops_everything(
    plan: PilotPlan, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.evaluation.investigations.scoring._contradicts", lambda *_: True)
    provider = Provider()
    assert "wrong" in await played(plan, tmp_path, provider)
    assert "wrong" in await played(plan, tmp_path, provider)
    assert len(provider.sent) == 1


@pytest.mark.parametrize(
    "headers",
    [
        {"x-ratelimit-limit-tokens": "250000"},
        {"x-ratelimit-remaining-requests": "1"},
        {"x-ratelimit-limit-requests": "500000"},
    ],
)
@pytest.mark.asyncio
async def test_a_paid_plan_or_an_empty_day_starts_nothing(
    plan: PilotPlan, tmp_path: Path, headers: dict[str, str]
) -> None:
    provider = Provider()
    provider.headers |= headers
    assert (await played(plan, tmp_path, provider)).startswith("stopped")
    assert provider.sent == []


@pytest.mark.asyncio
async def test_a_reading_that_might_not_fit_is_not_started(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    small = a_plan(max_requests=5)
    monkeypatch.setattr(live, "APPROVED_PLAN", small.fingerprint())
    provider = Provider()
    assert "approved requests" in await played(small, tmp_path, provider)
    assert len(provider.sent) == 1
