"""The corrected investigator without a model: its form, its evidence, its budget.

The purchases are new inventions. The answers are written by hand, so nothing here says how well
a real model investigates.
"""

import asyncio
import json
from dataclasses import replace
from typing import Any

import httpx2
import pytest

from app.core.config import Settings
from app.domain.investigation import FindingAnswer, FindingKind, InvestigatorTurn
from app.domain.purchase_investigation.review import review_answer
from app.domain.purchase_investigation.subjects import fill_in_subjects
from app.evaluation.investigations.budget import look
from app.integrations.focused_investigation_task import (
    FOCUSED_INVESTIGATION_TASK,
    FOCUSED_SCHEMA,
    FORMS,
    REASON_LENGTH,
    SUMMARY_LENGTH,
    parse_focused_answer,
)
from app.integrations.groq import GroqEvidenceInvestigator
from app.integrations.purchase_investigation_task import CONCLUDED
from app.services.compact_evidence import expand, says_the_same, shorten, tokens
from app.services.focused_investigation import FOCUSED, LOOKUPS_FOR_THE_MODEL
from app.services.recovery_investigator_service import WHOLE_PURCHASE, _Purchase, build_observation
from tests.connection_cases import NEW_CASES

BUDGET, LOOKUPS = 12_000, 8
Json = dict[str, Any]


def answer(**changes: Any) -> Json:
    return {
        "outcome": CONCLUDED,
        "summary": "Short.",
        "findings": {},
        "unresolved_gaps": [],
        "next_steps": [],
    } | changes


def says(says: str, *evidence: str) -> list[Json]:
    return [{"says": says, "evidence_ids": list(evidence)}]


class Prepared:
    """What the service does before the first turn."""

    def __init__(self, name: str) -> None:
        self.purchase = _Purchase.of(NEW_CASES[name]())
        self.shown: set[str] = set()
        self.long: list[Json] = []
        self.short: list[Json] = []
        lookups = FOCUSED.read_first(self.purchase, most=LOOKUPS - 1)
        for sequence, item in enumerate(lookups, 1):
            seen = look(self.purchase.facts, (item.tool, dict(item.arguments)))
            self.shown |= set(seen.evidence_ids)
            self.long.append(build_observation(sequence, seen, self.purchase.gaps, self.shown))
            self.short.append(FOCUSED.observation(sequence, seen, self.purchase.gaps, self.shown))
        self.tools = FOCUSED.tools(self.purchase.facts, self.short)

    def request(self, *, tokens_left: int = BUDGET, calls_left: int = 2) -> Json | None:
        request = FOCUSED.request(
            self.purchase,
            already_read=self.short,
            case={"id": "case", "version": 1, "evidence_cutoff_at": "now"},
            conversation_id="c",
            tools=self.tools,
            observations=[],
            tool_calls_left=calls_left,
            tokens_left=tokens_left,
        )
        return json.loads(json.dumps(request, default=str)) if request is not None else None


# --- Evidence that code reads first. -----------------------------------------------------------


@pytest.mark.parametrize("name", NEW_CASES)
def test_the_required_evidence_is_there_before_the_first_turn(name: str) -> None:
    prepared = Prepared(name)
    assert len(prepared.short) <= LOOKUPS - LOOKUPS_FOR_THE_MODEL
    assert prepared.short[0]["tool"] == "get_purchase_payments"
    for gap in prepared.purchase.gaps:
        assert not gap.wanted or gap.wanted & prepared.shown, gap.key
    # Every connection that rules found can be cited.
    for connection in prepared.purchase.connections:
        assert set(connection.evidence_ids) <= prepared.shown, connection.key


@pytest.mark.parametrize("name", NEW_CASES)
def test_the_short_form_says_the_same(name: str) -> None:
    prepared = Prepared(name)
    for long, short in zip(prepared.long, prepared.short, strict=True):
        assert "rows" in short, "this one had to stay long"
        assert says_the_same(long, short)
        assert tokens(short) <= tokens(long)


def test_a_result_that_a_table_would_change_stays_long() -> None:
    result = {
        "tool": "t",
        "outcome": "succeeded",
        "evidence_ids": [],
        "gaps_left": [],
        "payload": {"items": [{"a": None, "b": 1}, {"b": 2}], "page": 1},
    }
    assert shorten(result) is result
    result["payload"] = {"items": [{"a": 1}, {"b": 2}], "page": 1}
    short = shorten(result)
    assert expand(short) == result["payload"]
    # A value that is lost or changed is noticed.
    assert not says_the_same(result, short | {"rows": [[1, None], [None, 3]]})
    assert not says_the_same(result | {"evidence_ids": ["payment:x"]}, short)


@pytest.mark.parametrize("name", NEW_CASES)
def test_nothing_is_offered_or_told_twice(name: str) -> None:
    prepared = Prepared(name)
    request = prepared.request()
    assert request is not None
    read = {item["tool"] for item in prepared.short if item.get("pages") == 1}
    offered = {tool["name"] for tool in request["tools"]}
    assert not offered & (read - {"get_payment_evidence"})
    text = json.dumps(request)
    assert "speaks_for" not in text, "the recommendation has to be the model's own"
    assert "response_contract" not in request and "look_up" not in text
    old = WHOLE_PURCHASE.request(
        prepared.purchase,
        already_read=(),
        case={"id": "case", "version": 1, "evidence_cutoff_at": "now"},
        conversation_id="c",
        tools=WHOLE_PURCHASE.tools(prepared.purchase.facts, ()),
        observations=prepared.long,
        tool_calls_left=2,
        tokens_left=BUDGET,
    )
    assert old is not None
    assert tokens(request) < 0.7 * tokens(old), "the same evidence in clearly less text"


def test_the_budget_is_never_planned_over() -> None:
    prepared = Prepared("kept_twice_with_a_refund")
    free, last = prepared.request(), prepared.request(calls_left=0)
    assert free is not None and "_evaluation_forced_function_names" not in free
    assert last is not None
    assert last["_evaluation_forced_function_names"] == [FOCUSED_INVESTIGATION_TASK.answer_name]
    tight = prepared.request(tokens_left=6_500)
    assert tight is not None and "_evaluation_forced_function_names" in tight
    assert prepared.request(tokens_left=1_500) is None
    assert Settings.model_fields["recovery_investigator_max_total_tokens"].default == BUDGET


# --- The form of the answer. -------------------------------------------------------------------


def texts(schema: Json) -> list[Json]:
    if schema["type"] == "object":
        return [item for part in schema["properties"].values() for item in texts(part)]
    if schema["type"] == "array":
        return texts(schema["items"])
    return [schema]


def test_every_kind_has_its_own_answers_and_no_field_for_a_name() -> None:
    findings = FOCUSED_SCHEMA["properties"]["findings"]["properties"]  # type: ignore[index]
    assert set(findings) == {item.value for item in FindingKind} == {k.value for k in FORMS}
    for form in findings.values():
        assert set(form["items"]["properties"]) == {"says", "evidence_ids"}
    # Nobody can know these, because an order that nobody reported stays invisible.
    for kind in ("purchase_paid", "double_payment"):
        assert findings[kind]["items"]["properties"]["says"]["enum"] == ["yes"]
    assert (
        FindingAnswer.YES.value
        not in (findings["payment_status"]["items"]["properties"]["says"]["enum"])
    )
    assert "anyOf" not in json.dumps(FOCUSED_SCHEMA)
    for limit in (SUMMARY_LENGTH, REASON_LENGTH):
        assert str(limit) in FOCUSED_INVESTIGATION_TASK.instruction


@pytest.mark.parametrize(
    "wrong",
    [
        {"summary": "x" * (SUMMARY_LENGTH + 1)},
        {"findings": {"purchase_paid": says("no", "payment:1")}},
        {"findings": {"purchase_unpaid": says("yes", "payment:1")}},
        {"findings": {"payment_status": says("yes", "payment:1")}},
        {"findings": {"payment_status": says("failed")}},
        {"findings": {"double_payment": says("yes", "payment:1")}},
        {"findings": {"purchase_paid": [{**says("yes", "p")[0], "subject": "pay_1"}]}},
        {"findings": {"purchase_paid": [{**says("yes", "p")[0], "amount_minor": 1}]}},
        {"mark_paid": True},
        {},  # It cites nothing.
        {
            "findings": {
                "payment_status": says("failed", "p") * 4,
                "late_authorization": says("no", "p") * 2,
                "order_verified": says("no", "p") * 3,
                "customer_statement_supported": says("no", "p") * 2,
                "approval_usable": says("no", "p") * 2,
            }
        },
        {"unresolved_gaps": "none"},
        {"next_steps": [{"step": "refund", "reason": "r", "evidence_ids": ["p"]}]},
        {
            "next_steps": [
                {"step": "no_action", "reason": "x" * (REASON_LENGTH + 1), "evidence_ids": ["p"]}
            ]
        },
    ],
)
def test_an_answer_outside_the_form_is_refused(wrong: Json) -> None:
    with pytest.raises(ValueError):
        parse_focused_answer(answer(**wrong))


def test_the_provider_receives_the_form_with_its_limits() -> None:
    sent: list[Json] = []

    def reply(request: httpx2.Request) -> httpx2.Response:
        sent.append(json.loads(request.content))
        call = {
            "name": FOCUSED_INVESTIGATION_TASK.answer_name,
            "arguments": json.dumps(answer(findings={"purchase_paid": says("yes", "payment:1")})),
        }
        return httpx2.Response(
            200,
            json={
                "model": "openai/gpt-oss-120b",
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
                "choices": [{"message": {"tool_calls": [{"id": "1", "function": call}]}}],
            },
        )

    provider = GroqEvidenceInvestigator(
        api_key="not-a-key",
        model_name="openai/gpt-oss-120b",
        transport=httpx2.MockTransport(reply),
        task=FOCUSED_INVESTIGATION_TASK,
    )
    request = Prepared("paid_elsewhere").request(calls_left=0)
    assert request is not None
    asyncio.run(
        provider.next_turn(
            request
            | {"_evaluation_forced_function_names": (FOCUSED_INVESTIGATION_TASK.answer_name,)}
        )
    )
    form = sent[0]["tools"][-1]["function"]
    assert form["name"] == FOCUSED_INVESTIGATION_TASK.answer_name
    assert form["parameters"] == FOCUSED_SCHEMA


# --- Names come from the evidence. -------------------------------------------------------------


def reviewed(name: str, findings: Json, **more: Any) -> tuple[InvestigatorTurn, Any]:
    prepared = Prepared(name)
    gaps = [gap.key for gap in prepared.purchase.gaps if gap.must_be_said]
    turn = parse_focused_answer(
        answer(findings=findings, unresolved_gaps=gaps, next_steps=more.get("next_steps", []))
    )
    turn = fill_in_subjects(turn, prepared.purchase.facts, shown=prepared.shown)
    return turn, review_answer(
        turn,
        prepared.purchase.facts,
        prepared.purchase.gaps,
        prepared.purchase.steps,
        shown=prepared.shown,
    )


def refusals(review: Any) -> list[list[str]]:
    return [[str(getattr(r, "value", r)) for r in item.refusals] for item in review.findings]


def payment_ids(name: str) -> list[tuple[str, str]]:
    return [(item.evidence_id, item.payment_id) for item in NEW_CASES[name]().payments]


def test_a_payment_is_named_by_what_is_cited() -> None:
    (_, _), (evidence, payment_id) = payment_ids("paid_elsewhere")
    turn, review = reviewed(
        "paid_elsewhere",
        {
            "payment_status": says("captured", evidence),
            "purchase_paid": says("yes", evidence),
        },
    )
    assert [item.subject for item in turn.findings] == [payment_id, None]
    assert refusals(review) == [[], []]


def test_two_payments_in_one_citation_name_none() -> None:
    (first, _), (second, _) = payment_ids("paid_elsewhere")
    turn, review = reviewed("paid_elsewhere", {"payment_status": says("captured", first, second)})
    assert turn.findings[0].subject is None
    assert refusals(review)[0], "nothing may be guessed"


def test_a_double_payment_needs_exactly_the_two_that_kept_money() -> None:
    _, (b, b_id), (refunded, _), (d, d_id) = payment_ids("kept_twice_with_a_refund")
    turn, review = reviewed("kept_twice_with_a_refund", {"double_payment": says("yes", b, d)})
    assert (turn.findings[0].subject, turn.findings[0].other_subject) == (b_id, d_id)
    assert refusals(review) == [[]]
    for wrong in ((b, refunded), (b, refunded, d)):
        _, review = reviewed("kept_twice_with_a_refund", {"double_payment": says("yes", *wrong)})
        assert refusals(review)[0], wrong


def test_an_approval_an_outage_and_a_claim_are_named_too() -> None:
    facts = NEW_CASES["approval_before_a_payment"]()
    turn, review = reviewed(
        "approval_before_a_payment", {"approval_usable": says("no", facts.approvals[0].evidence_id)}
    )
    assert turn.findings[0].subject == facts.approvals[0].approval_id
    assert refusals(review) == [[]]

    facts = NEW_CASES["outage_on_an_open_payment"]()
    turn, _ = reviewed(
        "outage_on_an_open_payment",
        {"provider_incident": says("yes", facts.incidents[0].evidence_id)},
    )
    assert turn.findings[0].subject == facts.incidents[0].incident_id

    facts = NEW_CASES["claim_about_a_failed_payment"]()
    turn, _ = reviewed(
        "claim_about_a_failed_payment",
        {"customer_statement_supported": says("no", facts.statements[0].evidence_id)},
    )
    assert turn.findings[0].subject == facts.statements[0].subject


def test_a_claim_is_no_evidence_of_a_payment() -> None:
    statement = NEW_CASES["claim_about_a_failed_payment"]().statements[0]
    _, review = reviewed(
        "claim_about_a_failed_payment", {"purchase_paid": says("yes", statement.evidence_id)}
    )
    assert refusals(review)[0]


def test_evidence_that_was_not_read_names_nothing() -> None:
    facts = NEW_CASES["paid_elsewhere"]()
    paid = facts.payments[1]
    turn = parse_focused_answer(
        answer(findings={"payment_status": says("captured", paid.evidence_id)})
    )
    assert fill_in_subjects(turn, facts, shown=set()).findings[0].subject is None
    named = replace(facts, payments=facts.payments[:1])
    assert fill_in_subjects(turn, named, shown={paid.evidence_id}).findings[0].subject is None
