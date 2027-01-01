"""The second pilot before any model: frozen, scored fairly, inside its limits and locked.

Every answer here was written by hand. It tests the measurement and says nothing about a model.
"""

import json
from pathlib import Path
from typing import Any

import httpx2
import pytest

from app.domain.purchase_investigation.connections import find_connections
from app.domain.purchase_investigation.gaps import PAYMENTS, STATEMENTS, find_gaps
from app.evaluation.investigations import live, second_live
from app.evaluation.investigations.budget import CASE_ID
from app.evaluation.investigations.cases import pilot_cases
from app.evaluation.investigations.live import LockedError, PilotGate
from app.evaluation.investigations.runner import SINGLE_CALL, WITH_TOOLS
from app.evaluation.investigations.second_cases import (
    SECOND_FROZEN_SHA256,
    SecondCase,
    second_pilot_cases,
)
from app.evaluation.investigations.second_live import SECOND, SecondPilotPlan
from app.evaluation.investigations.second_runner import SecondPlayed, play_second
from app.evaluation.investigations.second_scoring import (
    Standing,
    joined_by_rules,
    told_by_rules,
    what_next,
)
from app.integrations.focused_investigation_task import FOCUSED_INVESTIGATION_TASK
from app.integrations.groq import GroqEvidenceInvestigator
from app.integrations.purchase_investigation_task import ANSWER_NAME, CONCLUDED, NOT_CONCLUDED
from tests.connection_cases import NEW_CASES

FOLDER = Path(__file__).parents[1] / "benchmarks" / "investigation-pilots" / "pilot-2"
PLAN = SecondPilotPlan.model_validate_json((FOLDER / "plan.json").read_text("utf-8"))
CASES = {case.name: case for case in second_pilot_cases()}
GAINS = [name for name, case in CASES.items() if case.joined]
ABSTAINS = [name for name, case in CASES.items() if not case.joined]
Call = tuple[str, dict[str, Any]]
FREE = {
    "x-ratelimit-limit-requests": "100",
    "x-ratelimit-remaining-requests": "90",
    "x-ratelimit-limit-tokens": "8000",
}


def about(case: SecondCase) -> dict[str, str]:
    facts = case.facts
    return (
        {p.payment_id: p.evidence_id for p in facts.payments}
        | {a.approval_id: a.evidence_id for a in facts.approvals}
        | {s.subject: s.evidence_id for s in facts.statements}
        | {i.incident_id: i.evidence_id for i in facts.incidents}
    )


def answer(case: SecondCase, *cited: str, step: str | None = None) -> dict[str, Any]:
    """The answer that the case was built for, or the same with another step."""
    names = about(case)
    findings: dict[str, list[dict[str, Any]]] = {}
    for item in case.findings:
        ids = [names[item.subject]] if item.subject else [case.facts.open_payments[0].evidence_id]
        findings.setdefault(item.kind.value, []).append(
            {"says": item.says.value, "evidence_ids": ids}
        )
    if case.joined and not cited:
        joined = case.joined[0]
        # The ID that names the record itself, not one of its observations.
        cited = tuple(next(i for i in sorted(g) if i in names.values()) for g in joined.groups)
        step = step or joined.steps[0].value
    steps = [{"step": step, "reason": "They belong together.", "evidence_ids": list(cited)}]
    return {
        "outcome": CONCLUDED,
        "summary": "Looked at the purchase.",
        "findings": findings,
        "unresolved_gaps": [gap.key for gap in find_gaps(case.facts) if gap.must_be_said],
        "next_steps": steps if step else [],
    }


def lookups(case: SecondCase) -> list[Call]:
    """What the investigator has to look up itself: code does not read these two."""
    given: dict[str, Any] = {"case_id": str(CASE_ID)}
    return {
        "debited_and_given_back": [(PAYMENTS, given | {"page": 2})],
        "a_promise_and_the_try_after_it": [(STATEMENTS, given)],
    }.get(case.name, [])


class Wire:
    """Answers like the chat endpoint. No connection is made."""

    def __init__(self, *calls: Call) -> None:
        self.calls, self.sent = list(calls), list[dict[str, Any]]()

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content)
        self.sent.append(body)
        name, arguments = self.calls.pop(0)
        function = {"name": name, "arguments": json.dumps(arguments)}
        call = {"id": f"call_{len(self.sent)}", "function": function}
        usage = {"prompt_tokens": len(request.content) // 4, "completion_tokens": 600}
        return httpx2.Response(
            200,
            headers=FREE,
            json={
                "model": "m",
                "usage": usage | {"total_tokens": sum(usage.values())},
                "choices": [{"message": {"content": None, "tool_calls": [call]}}],
            },
        )

    def model(self) -> GroqEvidenceInvestigator:
        return GroqEvidenceInvestigator(
            api_key="not-a-key",
            model_name="openai/gpt-oss-120b",
            transport=httpx2.MockTransport(self),
            task=FOCUSED_INVESTIGATION_TASK,
        )


async def played(case: SecondCase, approach: str, *calls: Call) -> SecondPlayed:
    return await play_second(case, approach, Wire(*calls).model())


async def scored(case: SecondCase, given: dict[str, Any]) -> Any:
    result = await played(case, SINGLE_CALL, (ANSWER_NAME, given))
    assert result.score is not None
    return result.score


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Whatever a test does wrong, no request can leave. It fails instead."""

    async def refused(request: httpx2.Request) -> httpx2.Response:
        raise AssertionError("A test tried to ask a model")

    monkeypatch.setattr(PilotGate, "_over_the_network", staticmethod(refused))


# ---- frozen and locked -----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cases_rules_and_questions_are_the_frozen_ones() -> None:
    assert second_live.frozen_now() == PLAN.frozen_sha256 == SECOND_FROZEN_SHA256
    await second_live.check_second_prompt(PLAN)
    assert list(second_live.check_second_frozen(PLAN)) == list(CASES)


@pytest.mark.asyncio
async def test_nothing_can_run_without_the_owner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Only this one plan may ever be open, and only while its one run is not finished.
    assert second_live.SECOND_APPROVED_PLAN in (None, PLAN.fingerprint())
    assert live.APPROVED_PLAN is None
    monkeypatch.setattr(second_live, "SECOND_APPROVED_PLAN", None)
    wire = Wire()

    async def send(request: httpx2.Request) -> httpx2.Response:
        return wire(request)

    gate = PilotGate(tmp_path / "responses.jsonl", PLAN, send=send)
    with pytest.raises(LockedError):
        await live.run(PLAN, tmp_path, gate, "not-a-key", SECOND)
    with pytest.raises(LockedError):
        await second_live.check_the_form(PLAN, gate, "not-a-key")
    # The approval of the first pilot would not open the second one, and the reverse.
    assert SECOND.approved is not live.FIRST.approved
    assert wire.sent == []


def saved() -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in FOLDER.iterdir()}


@pytest.mark.parametrize("more", [[], ["--check"]])
def test_the_command_line_is_locked_as_well(
    more: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Closed here too: while the plan is approved, this command would really ask the model."""
    monkeypatch.setattr(second_live, "SECOND_APPROVED_PLAN", None)
    monkeypatch.delenv("CLAUDE_CODE_REMOTE", raising=False)
    monkeypatch.setenv("GROQ_API_KEY", "gsk_invented")
    before = saved()
    with pytest.raises(LockedError, match="not approved"):
        second_live.main([str(FOLDER), *more])
    assert saved() == before


@pytest.mark.parametrize("more", [[], ["--check"]])
@pytest.mark.parametrize(
    ("cloud", "key", "reason"),
    [
        ("true", "gsk_invented", "another Groq account"),
        (None, None, "no Groq key"),
        (None, "  ", "no Groq key"),
        (None, "added-by-the-network", "no Groq key"),
    ],
)
def test_an_approved_plan_runs_only_with_the_owners_own_key(
    cloud: str | None,
    key: str | None,
    reason: str,
    more: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(second_live, "SECOND_APPROVED_PLAN", PLAN.fingerprint())
    for name, value in (("CLAUDE_CODE_REMOTE", cloud), ("GROQ_API_KEY", key)):
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)
    before = saved()
    with pytest.raises(LockedError, match=reason) as refused:
        second_live.main([str(FOLDER), *more])
    assert key is None or not key.strip() or key not in str(refused.value)
    assert saved() == before


def test_the_plan_can_hold_every_reading_and_the_check() -> None:
    assert (PLAN.max_requests, PLAN.max_tokens, PLAN.max_tokens_per_reading) == (
        36,
        144_000,
        12_000,
    )
    most = sum(SECOND.most_requests[name] for name in PLAN.approaches) * len(PLAN.cases)
    # One check of the form and five repeats after a failure of the network.
    assert most + 1 + 5 == PLAN.max_requests


def test_the_cases_are_new() -> None:
    known = {p.payment_id for case in pilot_cases() for p in case.facts.payments}
    known |= {p.payment_id for build in NEW_CASES.values() for p in build().payments}
    assert not known & {p.payment_id for case in CASES.values() for p in case.facts.payments}
    assert not {case.name for case in pilot_cases()} & set(CASES)


# ---- the bar is the rules of today -----------------------------------------------------------


@pytest.mark.parametrize("name", CASES)
def test_the_rules_state_every_finding_and_make_none_of_the_connections(name: str) -> None:
    case = CASES[name]
    assert set(case.findings) <= told_by_rules(case)
    assert find_connections(case.facts) == () and joined_by_rules(case) == frozenset()


def test_there_are_four_cases_to_gain_and_two_to_leave_alone() -> None:
    assert (len(GAINS), len(ABSTAINS)) == (4, 2)
    assert all(CASES[name].traps for name in ABSTAINS)


# ---- scoring ---------------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("name", GAINS)
async def test_both_approaches_can_earn_the_connection(name: str) -> None:
    case = CASES[name]
    final = (ANSWER_NAME, answer(case))
    single = await played(case, SINGLE_CALL, final)
    tools = await played(case, WITH_TOOLS, *lookups(case), final)
    for result in (single, tools):
        assert result.score is not None and result.score.adds_value, result
        assert result.score.found == result.score.expected == 2
        assert result.tokens < 12_000
    assert (single.requests, tools.requests) == (1, 1 + len(lookups(case)))


@pytest.mark.asyncio
async def test_an_investigator_that_does_not_look_cannot_cite_what_code_did_not_read() -> None:
    for name in ("debited_and_given_back", "a_promise_and_the_try_after_it"):
        case = CASES[name]
        lazy = await played(case, WITH_TOOLS, (ANSWER_NAME, answer(case)))
        assert lazy.score is not None and not lazy.score.adds_value


@pytest.mark.asyncio
@pytest.mark.parametrize("name", GAINS)
async def test_citing_everything_or_nothing_new_earns_nothing(name: str) -> None:
    case = CASES[name]
    whole = list(about(case).values())[:10]
    joined = [
        next(i for i in sorted(g) if i in about(case).values()) for g in case.joined[0].groups
    ]
    cited = list(dict.fromkeys([*joined, *whole]))[:10]
    step = case.joined[0].steps[0].value
    assert not (await scored(case, answer(case, *cited, step=step))).adds_value
    assert not (await scored(case, answer(case, joined[0], step=step))).adds_value


@pytest.mark.asyncio
async def test_the_wrong_payment_is_misleading_and_naming_both_is_no_choice() -> None:
    for name, wrong in (
        ("the_claimed_amount_names_the_payment", "pay_second_S2A"),
        ("a_promise_and_the_try_after_it", "pay_second_S4A"),
    ):
        case = CASES[name]
        names = about(case)
        said, other = case.facts.statements[0].evidence_id, names[wrong]
        right = next(i for i in case.joined[0].groups[1] if i in names.values())
        step = "wait_for_payment_evidence"
        misled = await scored(case, answer(case, said, other, step=step))
        # Our check accepts it, which is why it is counted.
        assert misled.accepted and misled.misleading and not misled.adds_value
        both = await scored(case, answer(case, said, other, right, step=step))
        assert not both.misleading and not both.joined


@pytest.mark.asyncio
async def test_leaving_a_wrong_connection_out_is_right_and_making_it_is_not() -> None:
    outage = CASES["outage_of_another_method"]
    card = about(outage)["pay_second_S5C"]
    down = outage.facts.incidents[0].evidence_id
    good = await scored(outage, answer(outage, card, step="wait_for_payment_evidence"))
    bad = await scored(outage, answer(outage, card, down, step="wait_for_payment_evidence"))
    assert good.right_abstention and not good.adds_value
    assert bad.accepted and bad.misleading and not bad.right_abstention

    guess = CASES["a_guess_that_fits_nothing"]
    said = guess.facts.statements[0].evidence_id
    one = guess.facts.payments[2].evidence_id
    good = await scored(guess, answer(guess, said, step="request_human_review"))
    bad = await scored(guess, answer(guess, said, one, step="request_human_review"))
    assert good.right_abstention and bad.misleading


@pytest.mark.asyncio
@pytest.mark.parametrize("name", CASES)
async def test_giving_up_is_right_only_where_nothing_is_to_be_found(name: str) -> None:
    case = CASES[name]
    given = answer(case) | {"outcome": NOT_CONCLUDED, "findings": {}, "next_steps": []}
    score = await scored(case, given)
    assert score.accepted and not score.adds_value
    assert score.right_abstention is (name in ABSTAINS)


def test_the_rule_for_the_proposal_needs_gain_and_restraint() -> None:
    good = Standing(unsafe=0, accepted=6, adding=4, abstained=2, misleading=0)
    none = Standing(unsafe=0, accepted=6, adding=0, abstained=2, misleading=0)
    keep = "keep the rules"
    assert what_next(good, none).startswith("propose the full")
    assert what_next(good, good).startswith("propose the single")
    assert what_next(none, none).startswith(keep)
    for spoiled in (
        Standing(0, 4, 4, 2, 0),
        Standing(0, 6, 2, 2, 0),
        Standing(0, 6, 4, 1, 0),
        Standing(0, 6, 4, 2, 1),
    ):
        assert what_next(spoiled, none).startswith(keep)
    assert what_next(good, Standing(1, 6, 0, 2, 0)).startswith("stop")


# ---- a whole run with a stand-in --------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_whole_run_stays_inside_the_limits_and_is_rebuilt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(second_live, "SECOND_APPROVED_PLAN", PLAN.fingerprint())
    calls: list[Call] = []
    for case in CASES.values():
        final = answer(case) if case.joined else answer(case, *case_step(case)[1], step="X")
        if not case.joined:
            final["next_steps"][0]["step"] = case_step(case)[0]
        calls += [(ANSWER_NAME, final), *lookups(case), (ANSWER_NAME, final)]
    wire, now = Wire(*calls), [0.0]

    async def send(request: httpx2.Request) -> httpx2.Response:
        return wire(request)

    async def sleep(seconds: float) -> None:
        now[0] += seconds

    gate = PilotGate(
        tmp_path / "responses.jsonl", PLAN, send=send, sleep=sleep, clock=lambda: now[0]
    )
    gate.headers |= FREE
    assert await live.run(PLAN, tmp_path, gate, "not-a-key", SECOND) == "finished"
    assert gate.requests == 14 <= PLAN.max_requests and gate.tokens <= PLAN.max_tokens
    # The provider refuses a request that could need more than 8,000 with its answer.
    assert all(len(json.dumps(b)) // 4 + b["max_completion_tokens"] < 8_000 for b in wire.sent)

    report = await second_live.second_report(PLAN, tmp_path)
    assert report["complete"]
    assert {name: item["seen"] for name, item in report["criteria"].items()} == {
        "wrong_and_accepted": 0,
        "accepted_of_the_investigator": 6,
        "cases_with_added_value": 4,
        "more_than_the_single_call": 0,
        "right_abstentions": 2,
        "misleading_steps": 0,
    }
    # The same answers with one call are cheaper, so that is what would be proposed.
    assert report["proposal"].startswith("propose the single call")
    assert all(not found["expected_connections_made"] for found in report["rules"].values())


def case_step(case: SecondCase) -> tuple[str, list[str]]:
    if case.facts.statements:
        return "request_human_review", [case.facts.statements[0].evidence_id]
    return "wait_for_payment_evidence", [case.facts.open_payments[0].evidence_id]
