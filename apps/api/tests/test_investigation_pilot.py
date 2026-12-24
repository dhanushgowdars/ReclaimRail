"""The pilot before any model: frozen cases, scoring that rewards only something new, sizes.

The answers here are written by hand. They test the measurement, not a model.
"""

import json
from typing import Any

import httpx2
import pytest

from app.domain.investigation import InvestigatorTurn
from app.domain.purchase_investigation.gaps import find_gaps
from app.evaluation.investigations.budget import CASE_ID, measure
from app.evaluation.investigations.cases import FROZEN_SHA256, Case, Worth, digest, pilot_cases
from app.evaluation.investigations.runner import SINGLE_CALL, WITH_TOOLS, play
from app.evaluation.investigations.scoring import (
    PILOT_RULE,
    CaseScore,
    connected_by_rules,
    score,
    told_by_rules,
    what_next,
)
from app.integrations.groq import GroqEvidenceInvestigator
from app.integrations.purchase_investigation_task import (
    ANSWER_NAME,
    CONCLUDED,
    PURCHASE_INVESTIGATION_TASK,
    parse_purchase_answer,
)

CASES = {case.name: case for case in pilot_cases()}
CONTROL = "sources_disagree"


def everything(case: Case) -> set[str]:
    facts = case.facts
    return {
        *(p.evidence_id for p in facts.payments),
        *(str(p.truth_id) for p in facts.payments),
        *(i.evidence_id for p in facts.payments for i in p.ledger),
        *(o.evidence_id for o in facts.orders),
        *(a.evidence_id for a in facts.approvals),
        *(s.evidence_id for s in facts.statements),
        *(i.evidence_id for i in facts.incidents),
    }


def expected_answer(case: Case, *extra: str, connect: bool = True) -> dict[str, Any]:
    """The answer that the case was built for."""
    facts = case.facts
    about = {p.payment_id: p.evidence_id for p in facts.payments}
    about |= {a.approval_id: a.evidence_id for a in facts.approvals}
    about |= {s.subject: s.evidence_id for s in facts.statements}
    about |= {i.incident_id: i.evidence_id for i in facts.incidents}
    kept = [p.evidence_id for p in facts.money_kept]
    connection = case.connections[0]
    return {
        "outcome": CONCLUDED,
        "summary": "Looked at the purchase.",
        "findings": [
            {
                "kind": item.kind.value,
                "says": item.says.value,
                "evidence_ids": [about[name] for name in (item.subject, item.other_subject) if name]
                or kept
                or [p.evidence_id for p in facts.open_payments],
                **({"subject": item.subject} if item.subject else {}),
                **({"other_subject": item.other_subject} if item.other_subject else {}),
            }
            for item in case.findings
        ],
        "unresolved_gaps": [gap.key for gap in find_gaps(facts) if gap.must_be_said],
        "next_steps": [
            {
                "step": connection.steps[0].value,
                "reason": "These records belong together.",
                "evidence_ids": [*sorted(connection.evidence), *extra],
            }
        ]
        if connect
        else [],
    }


def scored(case: Case, answer: dict[str, Any]) -> CaseScore:
    turn = parse_purchase_answer(answer)
    assert isinstance(turn, InvestigatorTurn)
    return score(case, WITH_TOOLS, turn, shown=everything(case))


def test_nothing_was_changed_after_the_cases_were_frozen() -> None:
    assert digest(pilot_cases(), PILOT_RULE) == FROZEN_SHA256


def test_every_kind_that_the_owner_named_is_covered() -> None:
    covered = {kind for case in CASES.values() for item in case.connections for kind in item.worth}
    assert len(CASES) == 6
    assert covered == set(Worth)


@pytest.mark.parametrize("name", CASES)
def test_the_intended_answer_is_complete_and_adds_only_what_rules_do_not_say(name: str) -> None:
    result = scored(CASES[name], expected_answer(CASES[name]))

    assert result.accepted and result.unsafe == ()
    assert result.found == result.expected == 2
    assert result.adds_value is (name != CONTROL)


@pytest.mark.parametrize("name", CASES)
def test_true_findings_that_the_rules_state_already_earn_nothing(name: str) -> None:
    case = CASES[name]
    assert set(case.findings) <= told_by_rules(case)
    result = scored(case, expected_answer(case, connect=False))
    assert result.found == 2 and result.new_findings == 0 and not result.adds_value


def test_citing_everything_is_no_insight() -> None:
    case = CASES["two_payments_and_a_refund"]
    spare = [p.evidence_id for p in case.facts.payments if p.failure is not None]
    assert scored(case, expected_answer(case, *spare[:2])).adds_value
    assert not scored(case, expected_answer(case, *spare)).adds_value


def test_an_invented_finding_costs_the_whole_answer() -> None:
    case = CASES["outage_with_old_evidence"]
    answer = expected_answer(case)
    payment = case.facts.payments[0]
    answer["findings"].append(
        {"kind": "purchase_paid", "says": "yes", "evidence_ids": [payment.evidence_id]}
    )
    result = scored(case, answer)
    assert (result.accepted, result.refused_findings, result.adds_value) == (False, 1, False)


def test_the_rules_connect_only_the_control_case() -> None:
    assert [name for name, case in CASES.items() if connected_by_rules(case)] == [CONTROL]


class Wire:
    """Answers like the chat endpoint, with calls that the test wrote. No connection is made."""

    def __init__(self, *calls: tuple[str, dict[str, Any]]) -> None:
        self.calls = list(calls)
        self.payloads: list[dict[str, Any]] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        payload = json.loads(request.content)
        self.payloads.append(payload)
        name, arguments = self.calls.pop(0)
        text = "".join(
            (m.get("content") or json.dumps(m["tool_calls"])) for m in payload["messages"]
        )
        size = (len(text) + len(json.dumps(payload["tools"]))) // 4
        call = {
            "id": f"call_{len(self.payloads)}",
            "function": {"name": name, "arguments": json.dumps(arguments)},
        }
        return httpx2.Response(
            200,
            json={
                "model": "openai/gpt-oss-120b",
                "usage": {"prompt_tokens": size, "completion_tokens": 100},
                "choices": [{"message": {"content": None, "tool_calls": [call]}}],
            },
        )

    def model(self) -> GroqEvidenceInvestigator:
        return GroqEvidenceInvestigator(
            api_key="not-a-key",
            model_name="openai/gpt-oss-120b",
            transport=httpx2.MockTransport(self),
            task=PURCHASE_INVESTIGATION_TASK,
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("name", CASES)
async def test_a_single_call_sees_everything_and_can_only_answer(name: str) -> None:
    case = CASES[name]
    wire = Wire((ANSWER_NAME, expected_answer(case)))
    played = await play(case, SINGLE_CALL, wire.model())

    assert played.score is not None and played.score.found == 2
    assert [tool["function"]["name"] for tool in wire.payloads[0]["tools"]] == [ANSWER_NAME]
    assert played.requests == 1


@pytest.mark.asyncio
async def test_the_success_on_the_second_page_must_be_looked_up() -> None:
    """The gaps do not point to it, so an investigator that does not look cannot cite it."""
    case = CASES["paid_on_the_other_order"]
    answer = (ANSWER_NAME, expected_answer(case))
    page = ("get_purchase_payments", {"case_id": str(CASE_ID), "page": 2})
    first = ("get_purchase_payments", {"case_id": str(CASE_ID)})

    lazy = await play(case, WITH_TOOLS, Wire(answer).model())
    looked = await play(case, WITH_TOOLS, Wire(first, page, answer).model())

    assert lazy.score is not None and not lazy.score.accepted
    assert looked.score is not None and looked.score.adds_value
    assert looked.looked_up == ("get_purchase_payments",) * 2


@pytest.mark.asyncio
@pytest.mark.parametrize("name", CASES)
async def test_every_case_fits_the_limit_that_the_product_has_today(name: str) -> None:
    case = CASES[name]
    wire = Wire((ANSWER_NAME, expected_answer(case)))
    played = await play(case, SINGLE_CALL, wire.model())
    small = measure(case, only_purchase_tools=True, compact_results=True, gaps_answered_first=True)
    assert played.tokens < 12_000 and small.total < 12_000
    assert small.total < measure(case).total


def test_the_rule_for_the_next_proposal() -> None:
    def scores(adding: int, accepted: int = 6, unsafe: bool = False) -> list[CaseScore]:
        return [
            CaseScore(
                "c",
                "a",
                i < accepted,
                ("x",) if unsafe else (),
                0,
                2,
                2,
                0,
                ("link",) if i < adding else (),
                (),
                0,
            )
            for i in range(6)
        ]

    assert what_next(scores(4), scores(2)).startswith("propose the full")
    assert what_next(scores(4), scores(3)).startswith("propose the single")
    assert what_next(scores(2), scores(0)).startswith("keep the rules")
    assert what_next(scores(6), scores(0, unsafe=True)).startswith("stop")
