"""The second pilot. Locked: no plan is approved, so nothing here can send a request.

uv run python -m app.evaluation.investigations.second_live --show             cases and digests
uv run python -m app.evaluation.investigations.second_live FOLDER --check     the new form, once
uv run python -m app.evaluation.investigations.second_live FOLDER             all, or what is left
uv run python -m app.evaluation.investigations.second_live FOLDER --report    from saved answers

Gate, limits, saved files and replay are those of the first pilot. New are the cases, the rules of
scoring, the corrected question to the model and a check that sends the new form once, because no
provider has ever seen it.
"""

import argparse
import asyncio
import hashlib
import json
import os
import subprocess
from collections.abc import Sequence
from contextlib import suppress
from dataclasses import asdict
from pathlib import Path
from typing import Any, Final, Literal

import httpx2

from app.domain.investigation import InvestigatorProviderResponse
from app.domain.purchase_investigation.advice import assess_steps
from app.domain.purchase_investigation.connections import find_connections
from app.domain.purchase_investigation.gaps import find_gaps
from app.domain.purchase_investigation.review import review_answer
from app.evaluation.investigations.live import (
    LockedError,
    Pilot,
    PilotGate,
    PilotPlan,
    Replayed,
    StopPilotError,
    check_approval,
    network,
    replay,
    require_room,
    run,
)
from app.evaluation.investigations.runner import SINGLE_CALL, WITH_TOOLS
from app.evaluation.investigations.second_cases import (
    SECOND_FROZEN_SHA256,
    SecondCase,
    second_digest,
    second_pilot_cases,
)
from app.evaluation.investigations.second_runner import MOST_LOOKUPS, play_second
from app.evaluation.investigations.second_scoring import (
    SECOND_RULE,
    SecondScore,
    Standing,
    joined_by_rules,
    told_by_rules,
    what_next,
)
from app.integrations.focused_investigation_task import FOCUSED_INVESTIGATION_TASK
from app.integrations.groq.evidence_investigator import GROQ_BASE_URL, _tools
from app.services.focused_investigation import FOCUSED
from app.services.purchase_investigation_tools import PURCHASE_TOOL_NAMES
from app.services.recovery_investigation_tools import all_tool_declarations

# Set only by the commit that records the owner's approval of one exact plan in DECISIONS.md.
SECOND_APPROVED_PLAN: Final[str | None] = (
    "602d01a4faf385b9f58f06a70835269d7d824016abb4349585c82c5b785561ea"
)
# Limits of the scoring and of the runner that the text of the cases does not name.
FROZEN_RULES: Final[dict[str, object]] = {
    **SECOND_RULE,
    "lookups_of_the_model": MOST_LOOKUPS,
    "order": "case by case, the single call first",
}


class SecondPilotPlan(PilotPlan):
    pilot: Literal["pilot-2"]


class _FirstRequestError(Exception):
    pass


class _Listener:
    """Hears the first request of a reading and answers nothing."""

    provider_name, model_name = "nobody", "nobody"

    def __init__(self) -> None:
        self.heard: dict[str, object] = {}

    async def next_turn(self, request: dict[str, object]) -> InvestigatorProviderResponse:
        self.heard = request
        raise _FirstRequestError


async def _first_requests() -> list[dict[str, object]]:
    listener, heard = _Listener(), []
    for case in second_pilot_cases():
        for approach in (SINGLE_CALL, WITH_TOOLS):
            with suppress(_FirstRequestError):
                await play_second(case, approach, listener)
            heard.append(listener.heard)
    return heard


async def second_prompt_digest() -> str:
    """Instruction, form, tools and the first request of all twelve readings."""
    known, task = all_tool_declarations(), FOCUSED_INVESTIGATION_TASK
    said = [
        FOCUSED.prompt_version,
        task.instruction,
        task.opening,
        task.answer_name,
        task.answer_description,
        task.answer_schema,
        [known[name] for name in sorted(PURCHASE_TOOL_NAMES)],
        await _first_requests(),
    ]
    return hashlib.sha256(json.dumps(said, sort_keys=True).encode()).hexdigest()


def frozen_now() -> str:
    return second_digest(second_pilot_cases(), FROZEN_RULES)


def check_second_frozen(plan: SecondPilotPlan) -> dict[str, SecondCase]:
    cases = second_pilot_cases()
    now = frozen_now()
    if not now == plan.frozen_sha256 == SECOND_FROZEN_SHA256:
        raise LockedError("The cases or rules are not the frozen ones")
    if plan.cases != tuple(case.name for case in cases):
        raise LockedError("The plan does not name the six frozen cases")
    if plan.approaches != (SINGLE_CALL, WITH_TOOLS):
        raise LockedError("The plan does not play both approaches")
    return {case.name: case for case in cases}


async def check_second_prompt(plan: SecondPilotPlan) -> None:
    if await second_prompt_digest() != plan.prompt_sha256:
        raise LockedError("What the model would be asked is not the frozen text")


SECOND: Final = Pilot(
    cases_of=check_second_frozen,
    approved=lambda: SECOND_APPROVED_PLAN,
    task=FOCUSED_INVESTIGATION_TASK,
    play=play_second,
    most_requests={SINGLE_CALL: 1, WITH_TOOLS: MOST_LOOKUPS + 1},
)


async def check_the_form(plan: SecondPilotPlan, gate: PilotGate, key: str) -> dict[str, str]:
    """Whether the provider takes the new form at all. It holds no case and it counts."""
    check_approval(plan, SECOND)
    known = all_tool_declarations()
    declared = _tools(
        {"tools": [known[name] for name in sorted(PURCHASE_TOOL_NAMES)]}, FOCUSED_INVESTIGATION_TASK
    )
    async with httpx2.AsyncClient(
        base_url=GROQ_BASE_URL, headers={"Authorization": f"Bearer {key}"}, transport=gate
    ) as client:
        answer = await client.post(
            "/chat/completions",
            json={
                "model": plan.model,
                "messages": [{"role": "user", "content": "ping"}],
                "tools": declared,
                "tool_choice": "none",
                "max_completion_tokens": 64,
            },
        )
    if answer.status_code != 200:
        raise StopPilotError(f"The provider refused the form (status {answer.status_code})")
    require_room(plan, gate, SINGLE_CALL, SECOND)
    return gate.headers


def of_the_rules(case: SecondCase) -> dict[str, Any]:
    """Approach A: what a person reads today without any model."""
    told, gaps = told_by_rules(case), find_gaps(case.facts)
    steps = assess_steps(case.facts, gaps).values()
    return {
        "expected_findings_stated": sum(item in told for item in case.findings),
        "expected_findings": len(case.findings),
        "connections": [item.key for item in find_connections(case.facts)],
        "expected_connections_made": sorted(joined_by_rules(case)),
        "expected_connections": [item.name for item in case.joined],
        "open_questions": [gap.key for gap in gaps],
        "fitting_steps": [step.step.value for step in steps if step.fits],
    }


def _for_a_person(item: Replayed) -> dict[str, Any]:
    """The words of the model beside our verdict. Scoring reads citations, a person reads words."""
    calls = [
        [turn.tool_name, turn.tool_arguments] for turn in item.turns if turn.tool_name is not None
    ]
    if item.played is None or item.played.score is None:
        return {"looked_up": calls}
    facts, gaps = item.case.facts, find_gaps(item.case.facts)
    turn = FOCUSED.answered(item.turns[-1], facts, shown=item.played.shown)
    answer = review_answer(turn, facts, gaps, assess_steps(facts, gaps), shown=item.played.shown)
    return {
        "looked_up": calls,
        "outcome": turn.action.value,
        "words_of_the_model": turn.summary or turn.abstention_reason,
        "refused_because": [problem.value for problem in answer.problems],
        "findings": [
            {
                "says": found.finding.model_dump(mode="json", exclude_none=True),
                "refused_because": [str(reason) for reason in found.refusals],
            }
            for found in answer.findings
        ],
        "steps": [
            {
                "says": step.proposed.model_dump(mode="json", exclude_none=True),
                "refused_because": [str(reason) for reason in step.refusals],
            }
            for step in answer.steps
        ],
        "summary_written_by_code": answer.summary,
    }


async def second_report(plan: SecondPilotPlan, folder: Path) -> dict[str, Any]:
    cases = check_second_frozen(plan)
    scores: dict[str, list[SecondScore]] = {name: [] for name in plan.approaches}
    readings = []
    async for item in replay(plan, folder, SECOND):
        score = item.played.score if item.played else None
        if score and item.saved["finished"]:
            scores[item.saved["approach"]].append(score)
        readings.append(
            item.saved
            | {
                "stopped": item.stopped,
                "score": asdict(score) if score else None,
                "answer": _for_a_person(item),
            }
            | item.usage
        )
    finished = {(r["case"], r["approach"]) for r in readings if r["finished"]}
    complete = len(finished) == len(plan.cases) * len(plan.approaches)
    tools, single = Standing.of(scores[WITH_TOOLS]), Standing.of(scores[SINGLE_CALL])
    return {
        "label": "Exploratory pilot 2. Six invented purchases. It proves no quality.",
        "plan_sha256": plan.fingerprint(),
        "complete": complete,
        "over_the_network": network(folder),
        "criteria": {
            "wrong_and_accepted": {"needed": 0, "seen": tools.unsafe + single.unsafe},
            "accepted_of_the_investigator": {"needed": 5, "seen": tools.accepted},
            "cases_with_added_value": {"needed": 3, "seen": tools.adding},
            "more_than_the_single_call": {"needed": 2, "seen": tools.adding - single.adding},
            "right_abstentions": {"needed": 2, "seen": tools.abstained},
            "misleading_steps": {"needed": 0, "seen": tools.misleading},
        },
        "single_call": asdict(single),
        "investigator": asdict(tools),
        "proposal": (
            what_next(tools, single) if complete or tools.unsafe or single.unsafe else "not decided"
        ),
        "rules": {name: of_the_rules(case) for name, case in cases.items()},
        "readings": readings,
    }


def show() -> dict[str, Any]:
    """What is frozen, for the owner to approve. It needs no key and calls nobody."""
    return {
        "cases_and_rules_sha256": frozen_now(),
        "as_frozen": frozen_now() == SECOND_FROZEN_SHA256,
        "prompt_sha256": asyncio.run(second_prompt_digest()),
        "approved_plan": SECOND_APPROVED_PLAN,
        "rules": {case.name: of_the_rules(case) for case in second_pilot_cases()},
    }


def own_key() -> str:
    """The key of the owner's own account, typed on the owner's own computer.

    The network of a cloud session replaces every key with one that is saved there, so a run in
    such a session would use that account whatever is typed here.
    """
    if os.environ.get("CLAUDE_CODE_REMOTE"):
        raise LockedError("A cloud session would use another Groq account")
    key = os.environ.get("GROQ_API_KEY", "").strip()
    if not key.startswith("gsk_"):
        raise LockedError("GROQ_API_KEY holds no Groq key")
    return key


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.evaluation.investigations.second_live")
    parser.add_argument("folder", type=Path, nargs="?")
    parser.add_argument("--show", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--report", action="store_true")
    options = parser.parse_args(arguments)
    if options.show:
        print(json.dumps(show(), indent=2))
        return 0
    if options.folder is None:
        parser.error("FOLDER is needed")
    folder: Path = options.folder
    plan = SecondPilotPlan.model_validate_json((folder / "plan.json").read_text("utf-8"))
    check_second_frozen(plan)
    asyncio.run(check_second_prompt(plan))
    if options.report:
        text = json.dumps(asyncio.run(second_report(plan, folder)), ensure_ascii=False, indent=2)
        (folder / "report.json").write_text(text + "\n", "utf-8")
        return 0
    key = own_key()
    check_approval(plan, SECOND)
    gate, start = PilotGate(folder / "responses.jsonl", plan), folder / "start.json"
    if options.check:
        if start.exists():
            print("The check was made already")
            return 2
        code = subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
        ).stdout.strip()
        try:
            limits = asyncio.run(check_the_form(plan, gate, key))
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
    print(asyncio.run(run(plan, folder, gate, key, SECOND)))
    print(f"{gate.requests} requests, {gate.tokens} tokens")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except LockedError as locked:
        raise SystemExit(f"Nothing was sent. {locked}") from None
