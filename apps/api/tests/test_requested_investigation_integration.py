"""One investigation that an operator asks for, and the whole chain from a customer's message to
the stored decision. Real services and PostgreSQL. The investigator is written by hand, and the
reader of messages plays saved answers. No model is called.
"""

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from typing import Any
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import func, select, update

from app.api.routes import recovery_investigations
from app.api.routes.recovery_investigations import get_investigator
from app.core.config import Settings, get_settings
from app.core.database import get_database_session
from app.db.models.customer_message import CustomerMessageAIJob
from app.db.models.investigation import RecoveryInvestigationSession
from app.db.models.payment_promise import AIPartModeRecord
from app.domain.customer_messages.ai_modes import AIPart, Gate, GatePass
from app.domain.investigation import (
    InvestigationTurnAction,
    InvestigatorProviderResponse,
    InvestigatorTurn,
)
from app.integrations.focused_investigation_task import (
    FOCUSED_PROMPT_VERSION,
    parse_focused_answer,
)
from app.integrations.purchase_investigation_task import CONCLUDED
from app.integrations.recorded_answers import RecordedTransport
from app.main import app
from app.services.customer_message_ai_service import JobResult, outside_reader
from app.services.recovery_investigator_service import (
    DailyInvestigationLimitError,
    RecoveryInvestigationResult,
    run_shadow_investigation,
)
from app.services.requested_investigation_service import (
    InvestigatedCaseNotFoundError,
    InvestigationNotAvailableError,
    investigate_on_request,
    investigator_version,
)
from tests.test_customer_message_ai_integration import clean_queue, money_and_contact, say, work
from tests.test_order_registration_integration import register
from tests.test_purchase_investigation_integration import (
    UNCERTAIN,
    money_state,
    neighbour,
    newest,
    two_orders,
)
from tests.test_purchase_recovery_integration import Shop, at, shop
from tests.test_recovery_decision_integration import failed_case, stored, sweep
from tests.test_safe_core_integration import second_order, shop_number

__all__ = ["clean_queue", "neighbour", "shop"]  # Shared fixtures.

TOKEN = "an operator token that only tests use"
Json = dict[str, Any]


class Corrected:
    """Reads the short evidence and fills in the corrected form, as the test wrote it."""

    provider_name = "stand-in"
    model_name = "written-by-hand"

    def __init__(
        self, answer: Callable[["Corrected"], Json], *lookups: tuple[str, Json], used: int = 900
    ) -> None:
        self.answer, self.lookups, self.used = answer, list(lookups), used
        self.requests: list[Json] = []

    def rows(self, tool: str) -> list[Json]:
        request = self.requests[-1]
        return [
            dict(zip(item["columns"], row, strict=True))
            for item in (*request["evidence_already_read"], *request["observations"])
            if item["tool"] == tool
            for row in item["rows"]
        ]

    def payment(self, payment_id: str) -> str:
        return next(
            str(row["evidence_ids"][0])
            for row in self.rows("get_purchase_payments")
            if row["payment_id"] == payment_id
        )

    async def next_turn(self, request: dict[str, object]) -> InvestigatorProviderResponse:
        self.requests.append(json.loads(json.dumps(request, default=str)))
        if self.lookups and "_evaluation_forced_function_names" not in request:
            tool, arguments = self.lookups.pop(0)
            turn = InvestigatorTurn(
                action=InvestigationTurnAction.CALL_TOOL,
                tool_name=tool,
                tool_arguments={"case_id": self.requests[-1]["case"]["id"], **arguments},
            )
        else:
            questions = self.requests[-1]["open_questions"]
            turn = parse_focused_answer(
                {
                    "outcome": CONCLUDED,
                    "summary": "Looked at what was left open.",
                    "findings": {},
                    "unresolved_gaps": [
                        q["gap"] for q in questions if q["must_be_reported_unresolved"]
                    ],
                    "next_steps": [],
                }
                | self.answer(self)
            )
        return InvestigatorProviderResponse(
            turn=turn,
            model_name="written-by-hand",
            input_token_count=self.used,
            output_token_count=10,
            provider="stand-in",
        )


def something(s: Corrected) -> Json:
    """One true finding about the first payment. A conclusion has to cite something."""
    row = s.rows("get_purchase_payments")[0]
    return {"findings": {"payment_status": says(row["status"], row["evidence_ids"][0])}}


def says(says: str, *evidence: str) -> list[Json]:
    return [{"says": says, "evidence_ids": list(evidence)}]


def switched_on(**changes: object) -> Settings:
    return get_settings().model_copy(
        update={
            "recovery_investigator_on_request_enabled": True,
            "recovery_investigator_daily_requests": 500,
            "recovery_operator_access_token": SecretStr(TOKEN),
        }
        | changes
    )


def budget_passed(part: AIPart) -> list[GatePass]:
    """Only here. In the product no gate has passed."""
    version = investigator_version(Corrected(something))
    return [GatePass(Gate.BUDGET, part, version, "a test", "nobody", at(0))]


async def switch(shop: Shop, provider: Any, mode: str) -> None:  # noqa: F811
    """As a person does it. The database takes only the next version."""
    key, version = (
        (shop.account_id, AIPart.PURCHASE_INVESTIGATOR.value),
        investigator_version(provider),
    )
    async with shop.sessions.begin() as session:
        row = await session.get(AIPartModeRecord, key, with_for_update=True)
        if row is None:
            row = AIPartModeRecord(account_id=key[0], part=key[1], version=0)
            session.add(row)
        elif (row.mode, row.reader_version) == (mode, version):
            return
        row.mode, row.reader_version, row.version = mode, version, row.version + 1
        row.changed_at, row.changed_by, row.reason = at(0), "a test", "a test"


async def ask(
    shop: Shop,  # noqa: F811
    case_id: UUID,
    provider: Any,
    minute: float = 5,
    **changes: object,
) -> RecoveryInvestigationResult:
    if provider is not None:
        await switch(shop, provider, "shadow")
    return await investigate_on_request(
        shop.sessions,
        settings=switched_on(**changes),
        provider=provider,
        recovery_case_id=case_id,
        requested_by="operator-1",
        reason="Two orders disagree",
        requested_at=at(minute),
        gates=budget_passed,
    )


async def sessions_of(shop: Shop, case_id: UUID) -> int:  # noqa: F811
    async with shop.sessions() as session:
        return (
            await session.scalar(
                select(func.count())
                .select_from(RecoveryInvestigationSession)
                .where(RecoveryInvestigationSession.recovery_case_id == case_id)
            )
            or 0
        )


@pytest.mark.asyncio
async def test_a_requested_investigation_leaves_a_complete_receipt(shop: Shop) -> None:  # noqa: F811
    case_id, _ = await two_orders(shop, "failed", **UNCERTAIN)
    b = shop.payment_id("b")
    before = await money_state(shop, case_id)
    provider = Corrected(
        lambda s: {
            "findings": {"payment_status": says("failed", s.payment(shop.payment_id("a")))},
            "next_steps": [
                {
                    "step": "wait_for_payment_evidence",
                    "reason": "The bank can still confirm the second payment.",
                    "evidence_ids": [s.payment(b)],
                }
            ],
        }
    )
    result = await ask(shop, case_id, provider)
    record = await newest(shop, case_id)

    assert record.session.status == "completed", record.session.answer_problems
    assert (record.session.started_by, record.session.requested_by) == ("operator", "operator-1")
    assert record.session.request_reason == "Two orders disagree"
    assert record.session.prompt_version == FOCUSED_PROMPT_VERSION
    assert record.session.evidence_connections == []
    assert record.lookups and {item.read_by for item in record.lookups} == {"code"}
    assert record.session.tool_call_count == len(record.lookups)
    assert record.session.shadow_mode
    (found,) = record.findings
    assert (found.subject, found.refusals) == (shop.payment_id("a"), [])
    assert record.model_advice[0].accepted
    assert await money_state(shop, case_id) == before

    # The same evidence again: the stored investigation, and nobody is asked.
    again = await ask(shop, case_id, provider, 6)
    assert again.session_id == result.session_id
    assert len(provider.requests) == 1


@pytest.mark.asyncio
async def test_a_lookup_of_the_model_is_told_apart(shop: Shop) -> None:  # noqa: F811
    case_id = await shop.failed_case()
    a = shop.payment_id("a")
    provider = Corrected(
        lambda s: {"findings": {"payment_status": says("failed", s.payment(a))}},
        ("get_payment_evidence", {"payment_id": a}),
    )
    await ask(shop, case_id, provider)
    record = await newest(shop, case_id)
    assert record.session.status == "completed", record.session.answer_problems
    assert [item.read_by for item in record.lookups][-1] == "model"
    assert [item.sequence_number for item in record.lookups] == [*range(1, len(record.lookups) + 1)]


@pytest.mark.asyncio
async def test_planning_and_a_request_stand_side_by_side(shop: Shop) -> None:  # noqa: F811
    case_id = await shop.failed_case()
    await run_shadow_investigation(
        shop.sessions, recovery_case_id=case_id, provider=None, started_at=at(4)
    )
    planned = await newest(shop, case_id)
    assert (planned.session.started_by, planned.session.requested_by) == ("planning", None)
    provider = Corrected(something)
    await ask(shop, case_id, provider)
    assert (len(provider.requests), await sessions_of(shop, case_id)) == (1, 2)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("used", "requests", "ended"),
    [
        # Too little is left for another lookup, so the answer is asked for.
        (5_000, 2, ("completed", "evidence_conclusion")),
        # Too little is left for an answer, so nobody is asked again.
        (9_500, 1, ("fallback", "token_budget_exhausted")),
    ],
)
async def test_the_token_budget_is_kept_before_a_request(
    shop: Shop,  # noqa: F811
    used: int,
    requests: int,
    ended: tuple[str, str],
) -> None:
    case_id = await shop.failed_case()
    lookup = ("get_payment_evidence", {"payment_id": shop.payment_id("a")})
    provider = Corrected(something, lookup, lookup, lookup, used=used)
    await ask(shop, case_id, provider)
    record = await newest(shop, case_id)
    assert (record.session.status, record.session.terminal_reason) == ended
    assert len(provider.requests) == requests


@pytest.mark.asyncio
async def test_switched_off_or_unconfigured_stores_nothing(shop: Shop) -> None:  # noqa: F811
    case_id = await shop.failed_case()
    provider = Corrected(something)
    with pytest.raises(InvestigationNotAvailableError):
        await ask(shop, case_id, provider, recovery_investigator_on_request_enabled=False)
    with pytest.raises(InvestigationNotAvailableError):
        await ask(shop, case_id, None)
    with pytest.raises(InvestigatedCaseNotFoundError):
        await ask(shop, uuid4(), provider)
    assert (provider.requests, await sessions_of(shop, case_id)) == ([], 0)
    assert Settings.model_fields["recovery_investigator_on_request_enabled"].default is False


@pytest.mark.asyncio
async def test_the_daily_limit_holds_for_requests_at_the_same_moment(
    shop: Shop,  # noqa: F811
    neighbour: Shop,  # noqa: F811
) -> None:
    case_ids = [(shop, await shop.failed_case()), (neighbour, await neighbour.failed_case())]
    async with shop.sessions() as session:
        used = await session.scalar(
            select(func.count())
            .select_from(RecoveryInvestigationSession)
            .where(
                RecoveryInvestigationSession.started_by == "operator",
                RecoveryInvestigationSession.started_at > at(5 - 24 * 60),
            )
        )
    provider = Corrected(something)
    results = await asyncio.gather(
        *(
            ask(owner, case_id, provider, recovery_investigator_daily_requests=(used or 0) + 1)
            for owner, case_id in case_ids
        ),
        return_exceptions=True,
    )
    refused = [item for item in results if isinstance(item, DailyInvestigationLimitError)]
    assert (len(refused), len(provider.requests)) == (1, 1)
    assert sum([await sessions_of(owner, case_id) for owner, case_id in case_ids]) == 1


@pytest_asyncio.fixture
async def http(
    shop: Shop,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[AsyncClient]:
    async def database() -> AsyncIterator[Any]:
        async with shop.sessions() as session:
            yield session

    monkeypatch.setattr(recovery_investigations, "get_session_factory", lambda: shop.sessions)
    app.dependency_overrides[get_database_session] = database
    app.dependency_overrides[get_settings] = lambda: switched_on()
    app.dependency_overrides[get_investigator] = lambda: Corrected(something)
    try:
        async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as client:
            yield client
    finally:
        for dependency in (get_database_session, get_settings, get_investigator):
            app.dependency_overrides.pop(dependency)


@pytest.mark.asyncio
async def test_only_an_operator_may_ask(shop: Shop, http: AsyncClient) -> None:  # noqa: F811
    case_id = await shop.failed_case()
    url = f"/recovery/cases/{case_id}/investigations"
    body = {"requested_by": "operator-1", "reason": "Please look"}
    name = "X-ReclaimRail-Operator-Token"

    for headers in ({}, {name: "wrong"}):
        assert (await http.post(url, json=body, headers=headers)).status_code in {401, 403}
    assert await sessions_of(shop, case_id) == 0
    headers = {name: TOKEN}
    assert (await http.post(url, json=body | {"model": "x"}, headers=headers)).status_code == 422
    app.dependency_overrides[get_investigator] = lambda: None
    assert (await http.post(url, json=body, headers=headers)).status_code == 503
    assert await sessions_of(shop, case_id) == 0

    # A provider on the network stays off here: the entry knows of no gate that has passed.
    app.dependency_overrides[get_investigator] = lambda: Corrected(something)
    await switch(shop, Corrected(something), "shadow")
    assert (await http.post(url, json=body, headers=headers)).status_code == 503
    assert await sessions_of(shop, case_id) == 0
    saved = Corrected(something)
    saved.provider_name = "recorded"
    app.dependency_overrides[get_investigator] = lambda: saved
    assert (await http.post(url, json=body, headers=headers)).status_code == 503
    await switch(shop, saved, "recorded")
    answered = await http.post(url, json=body, headers=headers)
    assert answered.status_code == 200, answered.text
    assert answered.json()["shadow_mode"] is True
    unknown = url.replace(str(case_id), str(uuid4()))
    assert (await http.post(unknown, json=body, headers=headers)).status_code == 404


# --- From a message to a stored decision. ------------------------------------------------------


@pytest.mark.asyncio
async def test_from_a_customer_message_to_a_stored_decision(shop: Shop) -> None:  # noqa: F811
    """No written rule understands this sentence. A saved answer of GPT-OSS 120B does."""
    case_id = await failed_case(shop, **UNCERTAIN)
    a = shop.payment_id("a")
    await say(shop, "Didi ke PhonePe se bhej diya maine", 3, ai=True)
    untouched = await money_and_contact(shop)

    # The message is read by the model in shadow mode, and code checks its claim.
    assert await work(shop, outside_reader(RecordedTransport()), 4) is JobResult.COMPARED
    # The investigator works on what is left and recommends.
    provider = Corrected(
        lambda s: (
            something(s)
            | {
                "next_steps": [
                    {
                        "step": "wait_for_payment_evidence",
                        "reason": "The bank can still confirm this payment.",
                        "evidence_ids": [s.payment(a)],
                        "not_chosen": [
                            {"step": "suggest_recovery_action", "reason": "It could be paid twice."}
                        ],
                    }
                ]
            }
        )
    )
    investigation = await ask(shop, case_id, provider)
    assert investigation.status.value == "completed"
    # What only the model read is not handed on as a fact or a claim.
    assert "PhonePe" not in json.dumps(provider.requests)

    # The rules decide, and the decision is stored with what the models contributed.
    await sweep(shop, 6)
    decision = (await stored(shop, case_id))[-1]
    assert decision.intervention in {"request_human_investigation", "wait_for_payment"}
    assert set(decision.reasons) & {"customer_message_open", "uncertain_failure_hold"}
    assert decision.recovery_action is None
    advice = decision.ai_advice
    assert advice["changed_the_decision"] is False
    record: Any = advice["record"]
    (reading,) = record["message_readings"]
    assert (reading["model"], reading["recorded_answer"]) == ("openai/gpt-oss-120b", True)
    assert reading["claims"] and not any(c["confirmed_by_code"] for c in reading["claims"])
    assert record["investigator"]["result"] == "confirmed_and_known_to_the_rules"
    (step,) = record["investigator"]["steps"]
    assert step == {
        "says": "wait_for_payment_evidence",
        "confirmed_by_code": True,
        "reasons": step["reasons"],
    }
    assert record["allowed_to_act"] is False
    # The rules did not see that the customer says "paid". That is care, not a confirmed payment.
    assert record["adds_to_the_rules"] == ["care_that_only_the_model_asks_for:says_paid"]
    assert record["meaningful"] is True

    # No model moved money, contact, an approval or the pause of the message.
    assert await money_and_contact(shop) == untouched
    async with shop.sessions() as session:
        job = await session.scalar(select(CustomerMessageAIJob))
    assert job is not None and job.receipt is not None and job.receipt["changed"] == "nothing"


@pytest.mark.asyncio
async def test_a_connection_through_the_model_stays_a_suggestion(
    shop: Shop,  # noqa: F811
) -> None:
    case_id = await failed_case(shop, **shop_number(shop))
    # The shop told us about a second order. Razorpay was not asked about it yet.
    await register(shop, second_order(shop), 2)
    await say(shop, "Didi ke PhonePe se bhej diya maine", 3, ai=True)
    assert await work(shop, outside_reader(RecordedTransport()), 4) is JobResult.COMPARED
    await sweep(shop, 6)
    decision = (await stored(shop, case_id))[-1]
    kinds = [item["kind"] for item in decision.evidence_connections]
    assert "claim_and_unchecked_order" not in kinds, "no rule read this claim"
    (suggested,) = decision.ai_advice["record"]["suggested_connections"]  # type: ignore[index]
    assert (suggested["kind"], suggested["suggested_by_ai"]) == ("claim_and_unchecked_order", True)
    assert "ai_suggestion" in {part["authority"] for part in suggested["parts"]}


@pytest.mark.asyncio
async def test_later_planning_does_not_hide_a_requested_investigation(shop: Shop) -> None:  # noqa: F811
    case_id = await failed_case(shop)
    await ask(shop, case_id, Corrected(something))
    async with shop.sessions.begin() as session:
        await session.execute(
            update(RecoveryInvestigationSession)
            .where(RecoveryInvestigationSession.recovery_case_id == case_id)
            .values(evidence_cutoff_at=at(4))
        )
    await run_shadow_investigation(
        shop.sessions, recovery_case_id=case_id, provider=None, started_at=at(7)
    )
    await sweep(shop, 8)
    advice = (await stored(shop, case_id))[-1].ai_advice
    assert advice["contribution"] != "none"
    assert advice["record"]["investigator"]["result"] != "no_model_was_asked"  # type: ignore[index]


@pytest.mark.asyncio
async def test_the_decision_stores_connections_with_their_authority(shop: Shop) -> None:  # noqa: F811
    case_id, _ = await two_orders(shop, "captured")
    await sweep(shop, 5)
    decision = (await stored(shop, case_id))[-1]
    (connection,) = decision.evidence_connections
    assert connection["kind"] == "paid_by_another_payment"
    assert connection["suggested_by_ai"] is False
    assert "other_orders_may_exist" in connection["uncertainty"]  # type: ignore[operator]
    assert decision.ai_advice["record"]["meaningful"] is False  # type: ignore[index]
