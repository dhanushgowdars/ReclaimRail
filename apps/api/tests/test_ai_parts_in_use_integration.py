"""The explanation of a failure and the investigator of a purchase obey their modes (AR-14, AR-17).

PostgreSQL, the product's own services and answers that were written by hand. No model is asked.
"""

from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text, update

from app.core.config import Settings
from app.db.models.intelligence import (
    DecisionLook,
    FailureDiagnosis,
    FailureHypothesis,
    ShadowJob,
)
from app.db.models.payment_promise import AIPartAnswerRecord, AIPartModeRecord
from app.domain.customer_messages.ai_modes import AIMode, AIPart, AnswerFate, PartMode
from app.domain.investigation import InvestigationStatus, InvestigatorProviderResponse
from app.integrations.investigator import (
    EvidenceInvestigatorFailureKind,
    EvidenceInvestigatorProviderError,
)
from app.integrations.sequence_diagnosis_task import SequenceReader
from app.services import payment_intelligence, shadow_diagnosis, shadow_parts
from app.services.customer_message_ai_modes import AIModes
from app.services.decision_intelligence import DecisionIntelligence
from app.services.payment_promise_store import StoredModes
from app.services.requested_investigation_service import (
    InvestigationNotAvailableError,
    _Switch,
    fate_of_investigation,
    investigate_on_request,
    investigator_ceiling,
)
from app.services.shadow_diagnosis import note_explanations
from app.workers.incident_detection_worker import IntelligenceSteps
from tests.test_payment_intelligence_integration import (
    evidence,
    open_question,
    run_jobs,
    settings,
    sweep,
    switch_explanations,
)
from tests.test_payment_intelligence_integration import ours as ours
from tests.test_purchase_investigation_integration import money_state
from tests.test_purchase_recovery_integration import Shop, at
from tests.test_purchase_recovery_integration import shop as shop
from tests.test_requested_investigation_integration import (
    Corrected,
    ask,
    budget_passed,
    sessions_of,
    something,
    switch,
    switched_on,
)
from tests.test_sequence_diagnosis_task import StandIn


async def answers(shop: Shop, part: AIPart) -> list[tuple[str, int, str, str | None]]:
    async with shop.sessions() as session:
        rows = await session.scalars(
            select(AIPartAnswerRecord)
            .where(
                AIPartAnswerRecord.account_id == shop.account_id,
                AIPartAnswerRecord.part == part.value,
            )
            .order_by(AIPartAnswerRecord.answered_at)
        )
        return [(row.mode, row.mode_version, row.fate, row.reason) for row in rows]


# --- The investigator. --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_without_a_mode_or_a_budget_nobody_is_asked(shop: Shop) -> None:
    case_id = await shop.failed_case()
    provider = Corrected(something)

    async def request(**more: Any) -> None:
        with pytest.raises(InvestigationNotAvailableError):
            await investigate_on_request(
                shop.sessions,
                settings=switched_on(),
                provider=provider,
                recovery_case_id=case_id,
                requested_by="operator-1",
                reason="Please look",
                requested_at=at(5),
                **more,
            )

    # Nobody chose a mode, although a budget would be there.
    await request(gates=budget_passed)
    for mode in ("off", "recorded"):
        # Recorded is no permission to ask a provider on the network.
        await switch(shop, provider, mode)
        await request(gates=budget_passed)
    # Shadow is stored, and no budget was approved. This is how the product runs today.
    await switch(shop, provider, "shadow")
    await request()
    # The mode was given to another model.
    provider.model_name = "another model"
    await request(gates=budget_passed)
    assert (provider.requests, await sessions_of(shop, case_id)) == ([], 0)
    assert await answers(shop, AIPart.PURCHASE_INVESTIGATOR) == []


@pytest.mark.asyncio
async def test_each_investigation_is_noted_once_with_its_mode(shop: Shop) -> None:
    case_id = await shop.failed_case()
    before = await money_state(shop, case_id)
    provider = Corrected(something)
    result = await ask(shop, case_id, provider)
    assert result.status is InvestigationStatus.COMPLETED
    used = [("shadow", 1, "used", "evidence_conclusion")]
    assert await answers(shop, AIPart.PURCHASE_INVESTIGATOR) == used
    # The same evidence again gives the stored one, and no second note.
    await ask(shop, case_id, provider, 6)
    assert await answers(shop, AIPart.PURCHASE_INVESTIGATOR) == used
    # A crash between the investigation and the note: the next request makes up for it.
    async with shop.sessions.begin() as session:
        await session.execute(
            delete(AIPartAnswerRecord).where(AIPartAnswerRecord.account_id == shop.account_id)
        )
    await ask(shop, case_id, provider, 7)
    assert await answers(shop, AIPart.PURCHASE_INVESTIGATOR) == used
    assert len(provider.requests) == 1
    assert await money_state(shop, case_id) == before


@pytest.mark.asyncio
async def test_an_answer_that_our_records_do_not_support_is_refused(shop: Shop) -> None:
    case_id = await shop.failed_case()
    invented = Corrected(
        lambda s: {"findings": {"payment_status": [{"says": "captured", "evidence_ids": ["x"]}]}}
    )
    result = await ask(shop, case_id, invented)
    assert result.status is InvestigationStatus.FALLBACK
    ((mode, _, fate, reason),) = await answers(shop, AIPart.PURCHASE_INVESTIGATOR)
    assert (mode, fate) == ("shadow", "refused") and reason == result.terminal_reason


@pytest.mark.asyncio
async def test_an_outage_is_no_answer_and_the_rules_stay(shop: Shop) -> None:
    class Down(Corrected):
        async def next_turn(self, request: dict[str, object]) -> InvestigatorProviderResponse:
            raise EvidenceInvestigatorProviderError(
                "down", kind=EvidenceInvestigatorFailureKind.TIMEOUT, retryable=False
            )

    case_id = await shop.failed_case()
    result = await ask(shop, case_id, Down(something))
    assert (result.status, result.terminal_reason) == (
        InvestigationStatus.FALLBACK,
        "provider_timeout",
    )
    assert await answers(shop, AIPart.PURCHASE_INVESTIGATOR) == [
        ("shadow", 1, "no_answer", "provider_timeout")
    ]


@pytest.mark.asyncio
async def test_off_ends_an_investigation_that_is_running(shop: Shop) -> None:
    case_id = await shop.failed_case()

    class SwitchedOffMeanwhile(Corrected):
        async def next_turn(self, request: dict[str, object]) -> InvestigatorProviderResponse:
            answer = await super().next_turn(request)
            async with shop.sessions.begin() as session:
                await session.execute(
                    update(AIPartModeRecord)
                    .where(AIPartModeRecord.account_id == shop.account_id)
                    .values(mode="off", version=2)
                )
            return answer

    lookup = ("get_payment_evidence", {"payment_id": shop.payment_id("a")})
    provider = SwitchedOffMeanwhile(something, lookup, lookup)
    result = await ask(shop, case_id, provider)
    assert len(provider.requests) == 1, "after 'off' nobody was asked again"
    assert (result.status, result.terminal_reason) == (
        InvestigationStatus.FALLBACK,
        "provider_unclassified:SwitchedOffError",
    )
    # The model is not to blame.
    assert [item[2] for item in await answers(shop, AIPart.PURCHASE_INVESTIGATOR)] == ["no_answer"]


@pytest.mark.asyncio
async def test_off_before_the_first_turn_leaves_no_note(shop: Shop) -> None:
    case_id = await shop.failed_case()
    provider = Corrected(something)
    look, looks = _Switch.mode, 0

    async def off_at_the_second_look(self: _Switch) -> PartMode:
        nonlocal looks
        looks += 1
        found = await look(self)
        return found if looks == 1 else PartMode(found.account_id, found.part)

    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(_Switch, "mode", off_at_the_second_look)
        result = await ask(shop, case_id, provider)
    assert result.terminal_reason == "provider_unclassified:SwitchedOffError"
    assert provider.requests == [] and await answers(shop, AIPart.PURCHASE_INVESTIGATOR) == []
    # Decided (DEC-251): "off" ends it for good. The same evidence is not looked at again, and new
    # evidence begins a new investigation.
    assert (await ask(shop, case_id, provider, 9)).session_id == result.session_id
    assert provider.requests == [] and await answers(shop, AIPart.PURCHASE_INVESTIGATOR) == []


@pytest.mark.parametrize(
    ("status", "reason", "fate"),
    [
        ("completed", "evidence_conclusion", AnswerFate.USED),
        ("abstained", "model_abstained", AnswerFate.USED),
        ("fallback", "conclusion_refused", AnswerFate.REFUSED),
        ("fallback", "malformed_model_output", AnswerFate.REFUSED),
        ("fallback", "tool_budget_exhausted", AnswerFate.REFUSED),
        ("failed_safe", "tool_request_rejected", AnswerFate.REFUSED),
        ("fallback", "provider_quota_exhausted", AnswerFate.NO_ANSWER),
        ("fallback", "duration_budget_exhausted", AnswerFate.NO_ANSWER),
        ("failed_safe", "superseded_by_new_evidence", AnswerFate.NO_ANSWER),
        ("failed_safe", "tool_timeout", AnswerFate.NO_ANSWER),
    ],
)
def test_the_fate_of_every_end(status: str, reason: str, fate: AnswerFate) -> None:
    assert fate_of_investigation(InvestigationStatus(status), reason) is fate


def test_no_setting_reaches_live() -> None:
    saved, network = Corrected(something), Corrected(something)
    saved.provider_name = "recorded"
    assert investigator_ceiling(switched_on(), network) is AIMode.SHADOW
    assert investigator_ceiling(switched_on(), saved) is AIMode.RECORDED
    assert investigator_ceiling(switched_on(), None) is AIMode.OFF
    off = switched_on(recovery_investigator_on_request_enabled=False)
    assert investigator_ceiling(off, network) is AIMode.OFF


# --- The explanation of a failure. --------------------------------------------------------------


@pytest_asyncio.fixture
async def recorded(ours: Shop, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Shop]:
    """The setting plays saved answers. The shop has made no choice yet."""
    changed = settings(ours, payment_diagnosis_model="recorded")
    for module in (payment_intelligence, shadow_diagnosis):
        monkeypatch.setattr(module, "get_settings", lambda: changed)
    yield ours


async def note(shop: Shop) -> dict[str, int]:
    changed = settings(shop, payment_diagnosis_model="recorded")
    # Other tests of this database may have left answers of their own.
    return dict(await note_explanations(shop.sessions, settings=changed, most=5_000))


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", [None, "off"])
async def test_switched_off_only_the_rules_explain(recorded: Shop, mode: str | None) -> None:
    if mode is not None:
        await switch_explanations(recorded, mode)
    await open_question(recorded)
    await run_jobs(recorded)
    found = await evidence(recorded)
    assert len(found.causes) > 1, "the answer of the rules is there"
    assert found.hypotheses == ()
    await note(recorded)
    assert await answers(recorded, AIPart.FAILURE_EXPLANATION) == []


async def frequent_look(shop: Shop, current: Settings) -> None:
    await IntelligenceSteps(shop.sessions, current).look_again()


async def hourly_look(shop: Shop, current: Settings) -> None:
    async with shop.sessions.begin() as session:
        await shadow_diagnosis.diagnosis_every_hour(session, uuid4(), at(60))


async def look_before_a_plan(shop: Shop, current: Settings) -> None:
    case = (await shop.open_case("b", 11)).recovery_case
    assert case is not None
    case_id = case.id
    looks = DecisionIntelligence(shop.sessions, current)
    await looks.look(case_id, planned_at=at(60))
    async with shop.sessions() as session:
        look = await session.scalar(
            select(DecisionLook).where(DecisionLook.recovery_case_id == case_id)
        )
    assert look is not None and (look.diagnosis, look.problems) == ("fresh", [])


@pytest.mark.asyncio
@pytest.mark.parametrize("look", [frequent_look, hourly_look, look_before_a_plan])
@pytest.mark.parametrize(("mode", "answered"), [(None, 0), ("off", 0), ("recorded", 1)])
async def test_every_look_asks_the_shop_first(
    recorded: Shop,
    monkeypatch: pytest.MonkeyPatch,
    look: Callable[[Shop, Settings], Awaitable[None]],
    mode: str | None,
    answered: int,
) -> None:
    """The three looks that played saved answers without asking (B4)."""
    monkeypatch.setattr("app.workers.incident_detection_worker.utc_now", lambda: at(60))
    current = settings(recorded, payment_diagnosis_model="recorded", shadow_diagnosis_enabled=True)
    if mode is not None:
        await switch_explanations(recorded, mode)
    await open_question(recorded)
    await look(recorded, current)
    found = await evidence(recorded)
    assert len(found.causes) > 1, "the rules answer in every mode"
    assert len(found.hypotheses) == answered
    counts, problem = await IntelligenceSteps(recorded.sessions, current).note_answers()
    assert (counts, problem) == ({"explanations_while_off": 0}, False)
    assert await answers(recorded, AIPart.FAILURE_EXPLANATION) == (
        [("recorded", 1, "used", None)] * answered
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("look", [frequent_look, hourly_look, look_before_a_plan])
async def test_when_the_mode_cannot_be_read_the_rules_answer_alone(
    recorded: Shop,
    monkeypatch: pytest.MonkeyPatch,
    look: Callable[[Shop, Settings], Awaitable[None]],
) -> None:
    """The table itself is gone. The error must not take the answer of the rules with it."""
    monkeypatch.setattr("app.workers.incident_detection_worker.utc_now", lambda: at(60))
    current = settings(recorded, payment_diagnosis_model="recorded", shadow_diagnosis_enabled=True)
    await switch_explanations(recorded, "recorded")
    await open_question(recorded)

    async def rename(now: str, then: str) -> None:
        async with recorded.sessions.begin() as session:
            await session.execute(text(f"ALTER TABLE {now} RENAME TO {then}"))

    await rename("ai_part_modes", "ai_part_modes_away")
    try:
        await look(recorded, current)
    finally:
        await rename("ai_part_modes_away", "ai_part_modes")
    found = await evidence(recorded)
    assert len(found.causes) > 1 and found.hypotheses == ()


@pytest.mark.asyncio
async def test_a_recorded_explanation_is_noted_once(recorded: Shop) -> None:
    await switch_explanations(recorded, "recorded")
    await open_question(recorded)
    await run_jobs(recorded)
    assert len((await evidence(recorded)).hypotheses) == 1
    for _ in range(2):
        await note(recorded)
        assert await answers(recorded, AIPart.FAILURE_EXPLANATION) == [
            ("recorded", 1, "used", None)
        ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("model", "fate"),
    [(StandIn("not json"), "refused"), (StandIn(error=RuntimeError("down")), "no_answer")],
)
async def test_an_answer_that_came_while_off_is_marked(
    recorded: Shop, model: StandIn, fate: str
) -> None:
    """No look of the product does this. Here a reader is given that asks for no mode."""
    await open_question(recorded)
    assert await sweep(recorded, reader=SequenceReader(model)) == 1
    counts = await note(recorded)
    assert counts["while_off"] >= 1
    ((mode, version, noted, _),) = await answers(recorded, AIPart.FAILURE_EXPLANATION)
    assert (mode, version, noted) == ("off", 0, fate)


@pytest.mark.asyncio
async def test_an_answer_from_before_a_change_is_not_called_off(recorded: Shop) -> None:
    await switch_explanations(recorded, "recorded")
    await open_question(recorded)
    await run_jobs(recorded)
    async with recorded.sessions.begin() as session:
        await session.execute(
            update(AIPartModeRecord)
            .where(AIPartModeRecord.account_id == recorded.account_id)
            .values(mode="off", version=2, changed_at=datetime.now(UTC) + timedelta(days=1))
        )
    counts = await note(recorded)
    assert counts["mode_not_known"] >= 1
    assert await answers(recorded, AIPart.FAILURE_EXPLANATION) == [
        ("off", 0, "used", "mode_at_that_time_not_known")
    ]


@pytest.mark.asyncio
async def test_the_shadow_part_writes_nothing_outside_its_tables(recorded: Shop) -> None:
    """It reads the mode inside the fence and neither locks nor writes it."""
    await switch_explanations(recorded, "recorded")
    await open_question(recorded)
    await run_jobs(recorded)
    async with recorded.sessions() as session:
        jobs = await session.scalars(select(ShadowJob).where(ShadowJob.last_error.is_not(None)))
        assert [job.last_error for job in jobs] == []
        mode = await AIModes(StoredModes(session), ceiling=AIMode.RECORDED).current(
            recorded.account_id, AIPart.FAILURE_EXPLANATION, reader_version=str(uuid4())
        )
    assert mode.mode is AIMode.OFF, "another version of the reader has no mode"
    assert not {"ai_part_modes", "ai_part_answers"} & shadow_parts.OWN_TABLES
    assert {FailureDiagnosis.__tablename__, FailureHypothesis.__tablename__} <= (
        shadow_parts.OWN_TABLES
    )
