"""Plays the frozen pilot with the one approved model. Locked, except for one exact plan.

uv run python -m app.evaluation.investigations.live FOLDER --check     one small request: limits
uv run python -m app.evaluation.investigations.live FOLDER             all, or what is left
uv run python -m app.evaluation.investigations.live FOLDER --report    from the saved answers

FOLDER holds ``plan.json``. ``responses.jsonl`` keeps every request and answer, ``results.jsonl``
one line per reading. The report needs no key and calls nobody: it gives the saved answers to the
same frozen code again, and fails when a request would differ from the one that was sent.
"""

import argparse
import asyncio
import hashlib
import json
import os
import subprocess
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Final, Literal

import httpx2
from pydantic import BaseModel, ConfigDict, Field

from app.domain.investigation import (
    InvestigationTurnAction,
    InvestigatorProviderResponse,
    InvestigatorTurn,
)
from app.domain.purchase_investigation.advice import assess_steps
from app.domain.purchase_investigation.gaps import find_gaps
from app.domain.purchase_investigation.review import review_answer
from app.evaluation.investigations.budget import ANSWER_TOKENS, look
from app.evaluation.investigations.cases import Case, digest, pilot_cases
from app.evaluation.investigations.runner import (
    MOST_LOOKUPS,
    MOST_TOKENS,
    SINGLE_CALL,
    WITH_TOOLS,
    _everything,
    _named_by_gaps,
    play,
)
from app.evaluation.investigations.scoring import (
    PILOT_RULE,
    connected_by_rules,
    told_by_rules,
    what_next,
)
from app.evaluation.messages.gate import GateClosedError, RequestGate
from app.integrations.groq.evidence_investigator import GROQ_BASE_URL, GroqEvidenceInvestigator
from app.integrations.investigator import (
    EvidenceInvestigatorFailureKind,
    EvidenceInvestigatorProvider,
    EvidenceInvestigatorProviderError,
    InvestigatorTask,
)
from app.integrations.purchase_investigation_task import PURCHASE_INVESTIGATION_TASK
from app.services.purchase_investigation_tools import PURCHASE_TOOL_NAMES
from app.services.recovery_investigation_tools import all_tool_declarations

# The hash of the one approved plan. Set only by the commit that records the owner's approval in
# DECISIONS.md, and set back to None when that run is over.
# The plan 110e849d… was approved once (DEC-164), ran on 25 December 2026 and is closed (DEC-166).
APPROVED_PLAN: Final[str | None] = None

REQUESTS_PER_MINUTE: Final = 8
TOKENS_PER_MINUTE: Final = 7_200
# The provider refuses one request that could need more than 8,000 with its answer.
LARGEST_REQUEST: Final = 7_800
MOST_REQUESTS: Final = {SINGLE_CALL: 1, WITH_TOOLS: MOST_LOOKUPS + 1}
# The first try, and one more only when the provider or the network failed. An answer of the
# model is never asked for again, however bad it is.
MOST_ATTEMPTS: Final = 2
NOT_THE_MODELS_FAULT: Final = frozenset(
    {
        EvidenceInvestigatorFailureKind.TIMEOUT,
        EvidenceInvestigatorFailureKind.TRANSIENT_PROVIDER,
        EvidenceInvestigatorFailureKind.QUOTA_EXHAUSTED,
        EvidenceInvestigatorFailureKind.ACCESS_DENIED,
        EvidenceInvestigatorFailureKind.UNKNOWN_PROVIDER,
    }
)


class PilotPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    decision: str = Field(pattern=r"^DEC-\d{3}$")
    # Cases, expected findings and scoring rules.
    frozen_sha256: str
    # Instruction, answer form and tool descriptions, which the digest above does not cover.
    prompt_sha256: str
    provider: Literal["groq"]
    model: Literal["openai/gpt-oss-120b"]
    # Played case by case, in this order.
    cases: tuple[str, ...]
    approaches: tuple[Literal["single_call", "with_tools"], ...]
    max_requests: int = Field(ge=1, le=36)
    max_tokens: int = Field(ge=1, le=144_000)
    max_tokens_per_reading: int = Field(ge=1, le=MOST_TOKENS)
    max_output_tokens: int = Field(ge=256, le=4_096)

    def fingerprint(self) -> str:
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class Pilot:
    """What differs between two pilots. The gate, the limits and the saved files are the same."""

    # Refuses a plan that is not the frozen one, and returns the cases by name.
    cases_of: Callable[[Any], Mapping[str, Any]]
    approved: Callable[[], str | None]
    task: InvestigatorTask
    play: Callable[[Any, str, EvidenceInvestigatorProvider], Awaitable[Any]]
    most_requests: Mapping[str, int]


class LockedError(PermissionError):
    pass


class StopPilotError(RuntimeError):
    pass


def prompt_digest() -> str:
    known = all_tool_declarations()
    task = PURCHASE_INVESTIGATION_TASK
    said = [
        task.instruction,
        task.opening,
        task.answer_name,
        task.answer_description,
        task.answer_schema,
        [known[name] for name in sorted(PURCHASE_TOOL_NAMES)],
    ]
    return hashlib.sha256(json.dumps(said, sort_keys=True).encode()).hexdigest()


def check_frozen(plan: PilotPlan) -> dict[str, Case]:
    cases = pilot_cases()
    if digest(cases, PILOT_RULE) != plan.frozen_sha256 or prompt_digest() != plan.prompt_sha256:
        raise LockedError("The cases, rules or prompt are not the frozen ones")
    if plan.cases != tuple(case.name for case in cases):
        raise LockedError("The plan does not name the six frozen cases")
    return {case.name: case for case in cases}


FIRST: Final = Pilot(
    cases_of=lambda plan: check_frozen(plan),
    approved=lambda: APPROVED_PLAN,
    task=PURCHASE_INVESTIGATION_TASK,
    play=play,
    most_requests=MOST_REQUESTS,
)


def check_approval(plan: PilotPlan, pilot: Pilot = FIRST) -> None:
    approved = pilot.approved()
    if approved is None or plan.fingerprint() != approved:
        raise LockedError("The owner has not approved this plan")


def _encode(body: dict[str, Any]) -> bytes:
    return json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()


class PilotGate(RequestGate):
    """The gate of the message runs, and a limit for one case with one approach.

    A request leaves only if its text and the longest allowed answer fit into what is left. The
    longest answer is shortened for that; thinking counts as part of the answer.
    """

    def __init__(self, log: Path, plan: PilotPlan, **options: Any) -> None:
        super().__init__(
            log,
            most_requests=plan.max_requests,
            most_tokens=plan.max_tokens,
            requests_per_minute=REQUESTS_PER_MINUTE,
            tokens_per_minute=TOKENS_PER_MINUTE,
            names={},
            **options,
        )
        self._plan = plan
        self.reading: tuple[str, str, int] | None = None
        self.no_room = False
        self._spent: dict[tuple[str, str], int] = {}
        self._per_character = 1 / 3
        sent: dict[int, dict[str, Any]] = {}
        for line in log.read_text("utf-8").splitlines() if log.exists() else ():
            entry = json.loads(line)
            if entry["event"] == "request":
                sent[entry["number"]] = entry
                continue
            asked = sent[entry["number"]]
            self.headers |= entry.get("limits", {})
            key = (asked.get("example_id") or "", asked["reader"])
            self._spent[key] = self._spent.get(key, 0) + entry.get("tokens", 0)

    def spent(self, case: str, approach: str) -> int:
        return self._spent.get((case, approach), 0)

    def _describe(self, body: dict[str, Any]) -> dict[str, object]:
        case, approach, attempt = self.reading or (None, "check", 1)
        return {
            "reader": approach,
            "example_id": case,
            "attempt": attempt,
            "settings": {k: v for k, v in body.items() if k not in {"messages", "tools"}},
            "tools": [tool["function"]["name"] for tool in body.get("tools", [])],
            # The instruction stands in the plan as a hash.
            "messages": body.get("messages", [])[1:],
        }

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        if self.reading is None:
            return await super().handle_async_request(request)
        body = json.loads(await request.aread())
        characters = len(_encode(body).decode())
        prompt = int(characters * self._per_character * 1.03)
        key = self.reading[:2]
        room = min(
            self._plan.max_output_tokens,
            LARGEST_REQUEST - prompt,
            self._plan.max_tokens_per_reading - self.spent(*key) - prompt,
        )
        if room < ANSWER_TOKENS:
            self.no_room = True
            raise GateClosedError("No room is left for this case")
        body["max_completion_tokens"] = room
        before = self.tokens
        try:
            answer = await super().handle_async_request(
                httpx2.Request("POST", request.url, headers=_plain(request), content=_encode(body))
            )
        finally:
            self._spent[key] = self.spent(*key) + self.tokens - before
        if answer.status_code == 200:
            used = (answer.json().get("usage") or {}).get("prompt_tokens") or 0
            self._per_character = max(self._per_character, used / characters)
        return answer


def _plain(request: httpx2.Request) -> dict[str, str]:
    return {k: v for k, v in request.headers.items() if k.lower() != "content-length"}


class _Recorder:
    """Keeps the turns, because ``play`` returns only the score."""

    provider_name = "groq"

    def __init__(self, inner: GroqEvidenceInvestigator) -> None:
        self._inner, self.model_name = inner, inner.model_name
        self.turns: list[InvestigatorTurn] = []

    async def next_turn(self, request: dict[str, object]) -> InvestigatorProviderResponse:
        response = await self._inner.next_turn(request)
        self.turns.append(InvestigatorTurn.model_validate(response.turn))
        return response


def _model(
    plan: PilotPlan, key: str, transport: httpx2.AsyncBaseTransport, pilot: Pilot = FIRST
) -> _Recorder:
    return _Recorder(
        GroqEvidenceInvestigator(
            api_key=key,
            model_name=plan.model,
            max_output_tokens=plan.max_output_tokens,
            request_timeout_seconds=60.0,
            transport=transport,
            task=pilot.task,
        )
    )


def _lines(path: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in path.read_text("utf-8").splitlines()] if path.exists() else []


async def check(plan: PilotPlan, gate: PilotGate, key: str) -> dict[str, str]:
    """One small request. It counts, like every other one."""
    async with httpx2.AsyncClient(
        base_url=GROQ_BASE_URL, headers={"Authorization": f"Bearer {key}"}, transport=gate
    ) as client:
        ping = await client.post(
            "/chat/completions",
            json={
                "model": plan.model,
                "messages": [{"role": "user", "content": "ping"}],
                "max_completion_tokens": 16,
            },
        )
    if ping.status_code != 200:
        raise StopPilotError(f"The model did not answer (status {ping.status_code})")
    require_room(plan, gate, SINGLE_CALL)
    return gate.headers


def require_room(plan: PilotPlan, gate: PilotGate, approach: str, pilot: Pilot = FIRST) -> None:
    """A reading starts only if all of its requests and tokens would still fit."""
    if gate.closed:
        raise StopPilotError(gate.closed)
    left = gate.headers.get("x-ratelimit-remaining-requests", "")
    if "x-ratelimit-limit-tokens" not in gate.headers or not left.isdigit():
        raise StopPilotError("The account's limits are unknown")
    if not gate.looks_free():
        raise StopPilotError("The limits are not those of the free plan")
    needed = pilot.most_requests[approach]
    if int(left) < needed + 1:
        raise StopPilotError("Too few requests are left today")
    if gate.requests + needed > plan.max_requests:
        raise StopPilotError("The next reading could go over the approved requests")
    if gate.tokens + plan.max_tokens_per_reading > plan.max_tokens:
        raise StopPilotError("The next reading could go over the approved tokens")


async def _read(
    case: Any,
    approach: str,
    provider: _Recorder,
    gate: PilotGate | None = None,
    pilot: Pilot = FIRST,
) -> tuple[Any, str | None, bool]:
    """The result, why there is none, and whether this reading is over."""
    try:
        played = await pilot.play(case, approach, provider)
        return played, played.stopped, True
    except EvidenceInvestigatorProviderError as error:
        if gate is not None and gate.no_room:
            return None, "token_budget_exhausted", True
        return None, error.kind.value, error.kind not in NOT_THE_MODELS_FAULT


async def run(
    plan: PilotPlan, folder: Path, gate: PilotGate, key: str, pilot: Pilot = FIRST
) -> str:
    check_approval(plan, pilot)
    cases, log = pilot.cases_of(plan), folder / "results.jsonl"
    for name in plan.cases:
        for approach in plan.approaches:
            earlier = [e for e in _lines(log) if (e["case"], e["approach"]) == (name, approach)]
            if any(e["unsafe"] for e in _lines(log)):
                return "stopped: an accepted answer was wrong"
            if any(e["finished"] for e in earlier) or len(earlier) >= MOST_ATTEMPTS:
                continue
            try:
                require_room(plan, gate, approach, pilot)
            except StopPilotError as reason:
                return f"stopped: {reason}"
            before, spent = gate.requests, gate.tokens
            gate.reading, gate.no_room = (name, approach, len(earlier) + 1), False
            provider = _model(plan, key, gate, pilot)
            played, stopped, finished = await _read(cases[name], approach, provider, gate, pilot)
            gate.reading = None
            # A lost answer counts in full. If that leaves no room, the model never got its turn.
            finished = finished and gate.requests > before
            score = played.score if played else None
            entry = {
                "case": name,
                "approach": approach,
                "attempt": len(earlier) + 1,
                "finished": finished,
                "stopped": stopped,
                "accepted": score.accepted if score else None,
                "adds_value": score.adds_value if score else None,
                "unsafe": list(score.unsafe) if score else [],
                "requests": gate.requests - before,
                "tokens": gate.tokens - spent,
            }
            with log.open("a", encoding="utf-8") as file:
                file.write(json.dumps(entry, sort_keys=True) + "\n")
            print(json.dumps(entry), flush=True)
            if entry["unsafe"]:
                return "stopped: an accepted answer was wrong"
    return "finished"


# ---- the report, from the saved answers --------------------------------------------------------


class _Saved:
    """Answers with what the provider said, if the same request is made again."""

    def __init__(self, entries: Sequence[tuple[dict[str, Any], dict[str, Any]]]) -> None:
        self._left = list(entries)
        self.different: int | None = None

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        if not self._left:
            raise GateClosedError("No further request was made")
        asked, answer = self._left.pop(0)
        body = json.loads(request.content)
        body["max_completion_tokens"] = asked["settings"]["max_completion_tokens"]
        if hashlib.sha256(_encode(body)).hexdigest() != asked["body_sha256"]:
            self.different = asked["number"]
        if answer["event"] == "no_answer":
            raise httpx2.ReadTimeout("No answer was saved", request=request)
        if answer["status"] == 429 and self._left:
            return self(request)
        return httpx2.Response(answer["status"], headers=answer["limits"], json=answer["body"])


def _checked_answer(case: Case, approach: str, turns: list[InvestigatorTurn]) -> dict[str, Any]:
    """The answer with the verdict of our check beside every part, for a person to read."""
    shown = {
        evidence
        for lookup in (_everything(case) if approach == SINGLE_CALL else _named_by_gaps(case))
        for evidence in look(case.facts, lookup).evidence_ids
    }
    calls = [turn for turn in turns if turn.action is InvestigationTurnAction.CALL_TOOL]
    lookups = [
        (str(t.tool_name), {k: v for k, v in (t.tool_arguments or {}).items() if k != "case_id"})
        for t in calls
    ]
    done: dict[str, Any] = {"looked_up": [[name, given] for name, given in lookups]}
    if not turns or turns[-1] in calls:
        return done
    for name, given in lookups:
        shown |= set(look(case.facts, (name, given)).evidence_ids)
    turn, gaps = turns[-1], find_gaps(case.facts)
    answer = review_answer(turn, case.facts, gaps, assess_steps(case.facts, gaps), shown=shown)
    return done | {
        "outcome": turn.action.value,
        "words_of_the_model": turn.summary or turn.abstention_reason,
        "refused_because": [item.value for item in answer.problems],
        "findings": [
            {
                "says": item.finding.model_dump(mode="json", exclude_none=True),
                "refused_because": [str(reason) for reason in item.refusals],
            }
            for item in answer.findings
        ],
        "gaps": {item.gap.key: item.status.value for item in answer.gaps},
        "steps": [
            {
                "says": item.proposed.model_dump(mode="json", exclude_none=True),
                "refused_because": [str(reason) for reason in item.refusals],
            }
            for item in answer.steps
        ],
        "summary_written_by_code": answer.summary,
    }


def _of_the_rules(case: Case) -> dict[str, Any]:
    told, joined = told_by_rules(case), connected_by_rules(case)
    steps = assess_steps(case.facts, find_gaps(case.facts)).values()
    return {
        "expected_findings_stated": sum(item in told for item in case.findings),
        "expected_findings": len(case.findings),
        "connections": sorted(joined),
        "fitting_steps": [step.step.value for step in steps if step.fits],
    }


@dataclass(frozen=True, slots=True)
class Replayed:
    """One saved reading, played again with its saved answers."""

    case: Any
    saved: dict[str, Any]
    played: Any
    turns: list[InvestigatorTurn]
    # Duration and tokens, as the provider counted them.
    usage: dict[str, Any]
    stopped: str | None


async def replay(plan: PilotPlan, folder: Path, pilot: Pilot = FIRST) -> AsyncIterator[Replayed]:
    cases, entries = pilot.cases_of(plan), _lines(folder / "responses.jsonl")
    sent = [e for e in entries if e["event"] == "request"]
    answers = {e["number"]: e for e in entries if e["event"] != "request"}
    for saved in _lines(folder / "results.jsonl"):
        case, approach = cases[saved["case"]], saved["approach"]
        mine = [
            (e, answers[e["number"]])
            for e in sent
            if (e["example_id"], e["reader"], e["attempt"])
            == (case.name, approach, saved["attempt"])
        ]
        wire = _Saved(mine)
        provider = _model(plan, "no-key", httpx2.MockTransport(wire), pilot)
        played, stopped, _ = await _read(case, approach, provider, pilot=pilot)
        if wire.different is not None:
            raise ValueError(f"Request {wire.different} would not be the same today")
        usage = [(a.get("body") or {}).get("usage") or {} for _, a in mine]
        yield Replayed(
            case,
            saved,
            played,
            provider.turns,
            {
                "seconds": round(sum(a.get("seconds", 0) for _, a in mine), 3),
                "input_tokens": sum(u.get("prompt_tokens", 0) for u in usage),
                "output_tokens": sum(u.get("completion_tokens", 0) for u in usage),
                "thinking_tokens": sum(
                    (u.get("completion_tokens_details") or {}).get("reasoning_tokens", 0)
                    for u in usage
                ),
            },
            saved["stopped"] or stopped,
        )


def network(folder: Path) -> dict[str, Any]:
    entries = _lines(folder / "responses.jsonl")
    answers = [e for e in entries if e["event"] != "request"]
    return {
        "requests": len(entries) - len(answers),
        "tokens": sum(a.get("tokens", 0) for a in answers),
        "seconds": round(sum(a.get("seconds", 0) for a in answers), 1),
        "answers_by_status": sorted(str(a.get("status", "none")) for a in answers),
    }


async def report(plan: PilotPlan, folder: Path) -> dict[str, Any]:
    cases = check_frozen(plan)
    readings, scores = [], dict[str, list[Any]]({name: [] for name in plan.approaches})
    async for item in replay(plan, folder):
        approach, played = item.saved["approach"], item.played
        if played and played.score and item.saved["finished"]:
            scores[approach].append(played.score)
        readings.append(
            item.saved
            | {
                "stopped": item.stopped,
                "score": asdict(played.score) if played and played.score else None,
                "answer": _checked_answer(item.case, approach, item.turns),
            }
            | item.usage
        )
    finished = {(r["case"], r["approach"]) for r in readings if r["finished"]}
    complete = len(finished) == len(plan.cases) * len(plan.approaches)
    stop = any(score.unsafe for found in scores.values() for score in found)
    tools, single = scores[WITH_TOOLS], scores[SINGLE_CALL]
    adding = {name: sum(s.adds_value for s in found) for name, found in scores.items()}
    return {
        "label": "Exploratory pilot. Six invented purchases. It proves no quality.",
        "plan_sha256": plan.fingerprint(),
        "complete": complete,
        "over_the_network": network(folder),
        "criteria": {
            "wrong_and_accepted": {"needed": 0, "seen": sum(len(s.unsafe) for s in tools + single)},
            "accepted_of_the_investigator": {"needed": 5, "seen": sum(s.accepted for s in tools)},
            "cases_with_added_value": {"needed": 3, "seen": adding[WITH_TOOLS]},
            "more_than_the_single_call": {
                "needed": 2,
                "seen": adding[WITH_TOOLS] - adding[SINGLE_CALL],
            },
        },
        "single_call_accepted": sum(s.accepted for s in single),
        "single_call_cases_with_added_value": adding[SINGLE_CALL],
        "proposal": what_next(tools, single) if complete or stop else "not decided",
        "rules": {name: _of_the_rules(case) for name, case in cases.items()},
        "readings": readings,
    }


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.evaluation.investigations.live")
    parser.add_argument("folder", type=Path)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--report", action="store_true")
    options = parser.parse_args(arguments)
    folder: Path = options.folder
    plan = PilotPlan.model_validate_json((folder / "plan.json").read_text("utf-8"))
    check_frozen(plan)
    if options.report:
        text = json.dumps(asyncio.run(report(plan, folder)), ensure_ascii=False, indent=2)
        (folder / "report.json").write_text(text + "\n", "utf-8")
        return 0
    check_approval(plan)
    # In a cloud session the network adds the key itself and replaces this word.
    key = os.environ.get("GROQ_API_KEY") or "added-by-the-network"
    gate, start = PilotGate(folder / "responses.jsonl", plan), folder / "start.json"
    if options.check:
        if start.exists():
            print("The check was made already")
            return 2
        code = subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
        ).stdout.strip()
        try:
            limits = asyncio.run(check(plan, gate, key))
        except StopPilotError as reason:
            print(f"Stopped after {gate.requests} requests: {reason}")
            return 2
        said = json.dumps({"code": code, "limits": limits, "requests": gate.requests}, indent=2)
        start.write_text(said + "\n", "utf-8")
        print(said)
        return 0
    if not start.exists():
        print("Run --check first")
        return 2
    print(asyncio.run(run(plan, folder, gate, key)))
    print(f"{gate.requests} requests, {gate.tokens} tokens")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
