"""What is known right before a plan, and what notices of outages may do to it (A3).

The real services run against PostgreSQL. All payments and notices are made up here. Nobody asks
Razorpay or a model.
"""

import asyncio
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
import pytest_asyncio
from pydantic import SecretStr, ValidationError
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import DBAPIError

from app.core.config import Settings
from app.db.models.intelligence import (
    DecisionLook,
    ExperimentAssignment,
    FailureDiagnosis,
    LearningSetting,
    OptionBelief,
    ProviderDowntimeRecord,
    StrategyChoice,
)
from app.db.models.payment import PaymentStateTransition
from app.db.models.purchase import Purchase
from app.db.models.recovery import RecoveryAction, RecoveryAgentRun, RecoveryCase
from app.db.models.recovery_decision import RecoveryDecisionRecord
from app.domain.incidents.downtime import NoticeOrigin
from app.integrations.razorpay.downtimes import read_downtime
from app.integrations.razorpay.orders import RazorpayOrderPayment
from app.services import (
    decision_intelligence,
    payment_intelligence,
    purchase_evidence,
    recovery_decision_service,
    recovery_incident_context,
    shadow_learning,
    shadow_parts,
)
from app.services.decision_intelligence import DecisionIntelligence
from app.services.failed_payment_recovery_batch import run_failed_payment_recovery_batch
from app.services.order_registration_service import store_order_payments
from app.services.provider_downtime_store import store_notice
from app.services.recovery_decision_service import record_changed_cases
from app.services.shadow_learning import record_choice
from tests.test_payment_intelligence_integration import entity
from tests.test_purchase_recovery_integration import AMOUNT, Shop, at, mark_orders_checked
from tests.test_purchase_recovery_integration import KEY as CONTACT_KEY
from tests.test_purchase_recovery_integration import shop as shop

DRAW_KEY = SecretStr("a key for draws that only these tests use")
USES_SETTINGS = (
    decision_intelligence,
    payment_intelligence,
    purchase_evidence,
    recovery_decision_service,
    recovery_incident_context,
    shadow_learning,
)


def settings(shop: Shop, **changes: Any) -> Settings:
    return Settings(
        **{
            "_env_file": None,
            "razorpay_key_id": SecretStr("rzp_test_key"),
            "razorpay_key_secret": SecretStr("test-secret"),
            "razorpay_account_id": shop.account_id,
            "shadow_diagnosis_enabled": True,
            "shadow_learning_enabled": True,
            "learning_draw_key": DRAW_KEY,
        }
        | changes
    )


@pytest.fixture
def use(shop: Shop, monkeypatch: pytest.MonkeyPatch) -> Any:
    def change(**changes: Any) -> Settings:
        found = settings(shop, **changes)
        for module in USES_SETTINGS:
            monkeypatch.setattr(module, "get_settings", lambda: found)
        return found

    monkeypatch.setattr(payment_intelligence, "utc_now", lambda: at(0))
    monkeypatch.setattr(decision_intelligence, "utc_now", lambda: at(0))
    # Nothing is made up later: what stands here was found before the plan.
    monkeypatch.setattr(shadow_parts, "PARTS", shadow_parts.ShadowParts())
    return change


@pytest_asyncio.fixture(autouse=True)
async def clean(shop: Shop) -> AsyncIterator[None]:
    yield
    async with shop.sessions.begin() as session:
        for model in (LearningSetting, OptionBelief, ProviderDowntimeRecord):
            await session.execute(delete(model).where(model.account_id == shop.account_id))


async def plan(shop: Shop, minute: float, current: Settings | None) -> tuple[UUID, ...]:
    await mark_orders_checked(shop)
    async with shop.sessions.begin() as session:
        # The database wrote its own time. Here it is earlier.
        await session.execute(
            update(RecoveryCase)
            .where(RecoveryCase.updated_at > at(minute))
            .values(updated_at=at(minute - 15))
        )
    result = await run_failed_payment_recovery_batch(
        shop.sessions,
        reference_time=at(minute),
        batch_size=100,
        contact_key=CONTACT_KEY,
        intelligence=DecisionIntelligence(shop.sessions, current) if current else None,
    )
    assert result.failed_ids == ()
    return result.planned_case_ids


async def notice(
    shop: Shop,
    status: str = "started",
    minute: float = -10,
    *,
    origin: NoticeOrigin = NoticeOrigin.PROVIDER_TEST_MODE,
    account_id: str | None = None,
    **changes: Any,
) -> UUID:
    heard = read_downtime(
        entity(status, minute, **changes),
        origin=origin,
        account_id=account_id or shop.account_id,
        heard_at=at(minute),
    )
    async with shop.sessions.begin() as session:
        return (await store_notice(session, heard))[0]


async def told_at(shop: Shop, record: UUID, minute: float) -> None:
    """The database wrote its own time for the last news. The tests live in August."""
    async with shop.sessions.begin() as session:
        await session.execute(
            update(ProviderDowntimeRecord)
            .where(ProviderDowntimeRecord.id == record)
            .values(changed_at=at(minute))
        )


async def failed_netbanking(shop: Shop) -> None:
    """For good, so that nothing but the outage can hold it back."""
    await shop.webhook("a", "failed", 0, extra={"method": "netbanking", "bank": "HDFC"})
    await shop.allow_contact()


async def of_case(shop: Shop, model: Any) -> list[Any]:
    purchase = (await shop.purchase()).id
    async with shop.sessions() as session:
        return list(
            await session.scalars(
                select(model)
                .where(
                    model.recovery_case_id.in_(
                        select(RecoveryCase.id).where(RecoveryCase.purchase_id == purchase)
                    )
                )
                .order_by(
                    {
                        DecisionLook: DecisionLook.decided_for,
                        RecoveryDecisionRecord: RecoveryDecisionRecord.sequence_number,
                        RecoveryAgentRun: RecoveryAgentRun.run_number,
                        RecoveryAction: RecoveryAction.created_at,
                    }[model]
                )
            )
        )


async def of_purchase(shop: Shop, model: Any) -> list[Any]:
    purchase = (await shop.purchase()).id
    async with shop.sessions() as session:
        return list(await session.scalars(select(model).where(model.purchase_id == purchase)))


# --- The look and the plan. ---------------------------------------------------------------------


@pytest.mark.asyncio
async def test_everything_is_known_and_drawn_before_the_plan(shop: Shop, use: Any) -> None:
    await shop.webhook("a", "failed", 0)
    await shop.allow_contact()
    await plan(shop, 30, use())

    (look,), (run,) = await of_case(shop, DecisionLook), await of_case(shop, RecoveryAgentRun)
    (diagnosis,) = await of_purchase(shop, FailureDiagnosis)
    (group,), (choice,) = (
        await of_purchase(shop, ExperimentAssignment),
        await of_purchase(shop, StrategyChoice),
    )
    # The plan carries the ID of the look, so both can be compared.
    assert run.id == look.id == choice.agent_run_id
    assert choice.recovery_decision_id is None
    assert (look.diagnosis, look.diagnosis_id, look.outage) == ("fresh", diagnosis.id, "read")
    assert (look.cause, look.cause_is_certain) == ("wrong_details", True)
    assert choice.cause == look.cause, "the cause of this moment and not 'unclear'"
    assert (look.strategy, look.options, look.policy_answer) == (
        "drawn",
        ["payment_link/none/first_allowed", "no_contact"],
        "allow",
    )
    assert (look.decided_by, look.problems) == ("fixed_rule", [])
    assert look.took_ms < 3_000
    assert (group.assigned_at, group.in_force, choice.in_force) == (at(30), False, False)
    (decision,) = await of_case(shop, RecoveryDecisionRecord)
    assert decision.intervention == "suggest_recovery_link"
    # Before the plan, by the clock of the database.
    async with shop.sessions() as session:
        earlier = await session.scalar(
            text(
                "SELECT (SELECT xmin::text::bigint FROM experiment_assignments WHERE id = :draw) < "
                "(SELECT xmin::text::bigint FROM recovery_agent_runs WHERE id = :run)"
            ),
            {"draw": group.id, "run": run.id},
        )
    assert earlier is True


@pytest.mark.asyncio
async def test_the_plan_is_the_same_with_and_without_a_look(shop: Shop, use: Any) -> None:
    """The fixed rule decides. The look says what the parts would have said."""
    use()
    await shop.webhook("a", "failed", 0)
    await shop.allow_contact()
    await plan(shop, 30, None)
    without = [
        (item.action_type, item.status, item.policy_outcome)
        for item in await of_case(shop, RecoveryAction)
    ]
    decided = [
        (item.intervention, item.reasons, item.basis_sha256)
        for item in await of_case(shop, RecoveryDecisionRecord)
    ]
    await shop.cleanup()

    await shop.webhook("a", "failed", 0)
    await shop.allow_contact()
    await plan(shop, 30, use())
    assert without == [
        (item.action_type, item.status, item.policy_outcome)
        for item in await of_case(shop, RecoveryAction)
    ]
    again = [
        (item.intervention, item.reasons) for item in await of_case(shop, RecoveryDecisionRecord)
    ]
    assert again == [(intervention, reasons) for intervention, reasons, _ in decided]
    assert len(await of_case(shop, DecisionLook)) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("part", ["diagnose_and_store", "load_payment_notices", "options_of_case"])
@pytest.mark.parametrize("how", ["fails", "hangs", "ends_its_transaction"])
async def test_a_part_that_fails_or_hangs_never_costs_the_plan(
    shop: Shop, use: Any, monkeypatch: pytest.MonkeyPatch, part: str, how: str
) -> None:
    async def broken(session: Any, *_: Any, **__: Any) -> Any:
        if how == "hangs":
            await session.execute(select(func.pg_sleep(30)))
        if how == "ends_its_transaction":
            await session.commit()
        raise RuntimeError("this text could hold values of the purchase")

    monkeypatch.setattr(decision_intelligence, part, broken)
    if how == "hangs":
        # Only here. On a busy computer a short limit makes the other parts late as well.
        monkeypatch.setattr(decision_intelligence, "SECONDS_FOR_A_LOOK", 0.6)
    await shop.webhook("a", "failed", 0)
    await shop.allow_contact()
    started = asyncio.get_running_loop().time()
    assert len(await plan(shop, 30, use())) == 1
    assert asyncio.get_running_loop().time() - started < 5

    (look,) = await of_case(shop, DecisionLook)
    assert await of_case(shop, RecoveryAction)
    state = {
        "diagnose_and_store": look.diagnosis,
        "load_payment_notices": look.outage,
        "options_of_case": look.strategy,
    }[part]
    assert state == ("late" if how == "hangs" else "failed")
    assert look.problems and "values of the purchase" not in " ".join(look.problems)
    if part == "diagnose_and_store":
        assert (look.cause, look.diagnosis_id) == ("unclear", None)
        if how != "hangs":
            # The others go on with less.
            assert (look.outage, look.strategy) == ("read", "drawn")
            assert (await of_purchase(shop, StrategyChoice))[0].cause == "unclear"


@pytest.mark.asyncio
async def test_a_look_that_cannot_be_stored_never_costs_the_plan(
    shop: Shop, use: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def full(*_: Any, **__: Any) -> None:
        raise RuntimeError("no space")

    monkeypatch.setattr(DecisionIntelligence, "_store", full)
    await shop.webhook("a", "failed", 0)
    await shop.allow_contact()
    assert len(await plan(shop, 30, use())) == 1
    assert await of_case(shop, DecisionLook) == []
    (run,), (choice,) = (
        await of_case(shop, RecoveryAgentRun),
        await of_purchase(shop, StrategyChoice),
    )
    assert choice.agent_run_id == run.id, "the draw still names its plan"


@pytest.mark.asyncio
async def test_a_round_has_a_limit_for_all_looks_together(
    shop: Shop, use: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(decision_intelligence, "SECONDS_FOR_A_ROUND", 0.0)
    await shop.webhook("a", "failed", 0)
    await shop.allow_contact()
    assert len(await plan(shop, 30, use())) == 1
    (look,) = await of_case(shop, DecisionLook)
    assert (look.diagnosis, look.outage, look.strategy) == ("late", "late", "late")
    assert await of_purchase(shop, ExperimentAssignment) == []


@pytest.mark.asyncio
async def test_only_what_is_on_is_asked(shop: Shop, use: Any) -> None:
    use(shadow_diagnosis_enabled=False, shadow_learning_enabled=False)
    assert decision_intelligence.decision_intelligence(shop.sessions) is None

    await shop.webhook("a", "failed", 0)
    await shop.allow_contact()
    await plan(shop, 30, use(shadow_learning_enabled=False, learning_draw_key=None))
    (look,) = await of_case(shop, DecisionLook)
    assert (look.diagnosis, look.outage, look.strategy) == ("fresh", "read", "off")
    assert await of_purchase(shop, ExperimentAssignment) == []


@pytest.mark.asyncio
async def test_a_payment_beside_the_look_does_not_wait_for_it(
    shop: Shop, use: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The customer pays while the look works. It is stored at once, and the plan sees it."""
    looking, paid = asyncio.Event(), asyncio.Event()
    real = decision_intelligence.choose_before_the_plan

    async def slow(*given: Any, **named: Any) -> bool:
        drawn = await real(*given, **named)
        looking.set()
        await paid.wait()
        return drawn

    monkeypatch.setattr(decision_intelligence, "choose_before_the_plan", slow)
    await shop.webhook("a", "failed", 0)
    await shop.allow_contact()
    planning = asyncio.create_task(plan(shop, 30, use()))
    await looking.wait()
    async with asyncio.timeout(2):
        await shop.webhook("b", "captured", 20)
    paid.set()
    await planning
    decisions = await of_case(shop, RecoveryDecisionRecord)
    assert [item.intervention for item in decisions] == ["suppress_paid_purchase"]
    for item in await of_case(shop, RecoveryAction):
        assert (item.action_type, item.status) != ("create_payment_link", "allowed")
    # It stays drawn: a customer who pays alone counts in both groups alike.
    assert len(await of_purchase(shop, ExperimentAssignment)) == 1


@pytest.mark.asyncio
async def test_a_second_plan_and_a_second_worker_draw_nothing_new(shop: Shop, use: Any) -> None:
    await shop.webhook("a", "failed", 0)
    await shop.allow_contact()
    current = use()
    await plan(shop, 30, current)
    (group,), (case,) = await of_purchase(shop, ExperimentAssignment), await of_case_ids(shop)
    looks = [DecisionIntelligence(shop.sessions, current) for _ in range(3)]
    await asyncio.gather(*(item.look(case, planned_at=at(31)) for item in looks))
    assert [row.id for row in await of_purchase(shop, ExperimentAssignment)] == [group.id]
    assert len(await of_purchase(shop, StrategyChoice)) == 1
    later = [row for row in await of_case(shop, DecisionLook) if row.decided_for == at(31)]
    # A link is planned already, so the policy would refuse a second one.
    assert {row.strategy for row in later} <= {"drawn_before", "not_eligible"}
    # The job after the decision finds the draw and leaves it alone.
    (decision,) = await of_case(shop, RecoveryDecisionRecord)
    async with shop.sessions.begin() as session:
        assert await record_choice(session, decision.id, at(30)) is False


async def of_case_ids(shop: Shop) -> list[UUID]:
    purchase = (await shop.purchase()).id
    async with shop.sessions() as session:
        return list(
            await session.scalars(
                select(RecoveryCase.id).where(RecoveryCase.purchase_id == purchase)
            )
        )


@pytest.mark.asyncio
async def test_workers_at_the_same_moment_draw_once(shop: Shop, use: Any) -> None:
    await shop.webhook("a", "failed", 0)
    await shop.allow_contact()
    current = use()
    creation = await shop.open_case("a", 20)
    assert creation.recovery_case is not None
    case = creation.recovery_case.id
    async with shop.sessions.begin() as session:
        (await session.get_one(RecoveryCase, case)).customer_contact_allowed = True
    looks = [DecisionIntelligence(shop.sessions, current) for _ in range(4)]
    await asyncio.gather(*(item.look(case, planned_at=at(30)) for item in looks))
    assert len(await of_purchase(shop, ExperimentAssignment)) == 1
    assert len(await of_purchase(shop, StrategyChoice)) == 1
    states = [row.strategy for row in await of_case(shop, DecisionLook)]
    assert len(states) == 4
    assert {row.diagnosis for row in await of_case(shop, DecisionLook)} == {"fresh"}
    assert states.count("drawn") == 1 and set(states) == {"drawn", "drawn_before"}


@pytest.mark.asyncio
async def test_a_look_is_never_rewritten(shop: Shop, use: Any) -> None:
    await shop.webhook("a", "failed", 0)
    await shop.allow_contact()
    await plan(shop, 30, use())
    for change in ({"cause": "bank_or_app_down"}, {"decided_by": "a_model"}):
        with pytest.raises(DBAPIError):
            async with shop.sessions.begin() as session:
                await session.execute(
                    update(DecisionLook)
                    .where(DecisionLook.account_id == shop.account_id)
                    .values(**change)
                )


@pytest.mark.asyncio
@pytest.mark.parametrize("newer", ["nothing", "payment", "joined_order", "notice"])
async def test_the_job_after_a_decision_never_uses_an_outdated_diagnosis(
    shop: Shop, use: Any, newer: str
) -> None:
    """The way that is left when the look did not work: a stored diagnosis, if it was still true."""
    use()
    await shop.webhook("a", "failed", 0, extra={"method": "netbanking", "bank": "HDFC"})
    await shop.allow_contact()
    purchase = (await shop.purchase()).id
    other = f"order_x_{shop.order_id[-20:]}"
    if newer == "joined_order":
        # It failed before the diagnosis. Only that it belongs to this purchase is news.
        await shop.webhook(
            "x", "failed", 0.5, order_id=other, extra={"error_reason": "insufficient_funds"}
        )
    async with shop.sessions.begin() as session:
        await payment_intelligence.diagnose_and_store(
            session, purchase_id=purchase, as_of=at(1), reader_for=None
        )
    if newer == "payment":
        await shop.webhook("b", "failed", 5, extra={"error_reason": "insufficient_funds"})
    elif newer == "joined_order":
        async with shop.sessions.begin() as session:
            await session.execute(
                update(Purchase)
                .where(Purchase.provider_reference == other)
                .values(joined_into_id=purchase, joined_at=at(5))
            )
    elif newer == "notice":
        await notice(shop, minute=5, begin=int(at(-5).timestamp()))
    await plan(shop, 40, None)
    decision = (await of_case(shop, RecoveryDecisionRecord))[-1]
    assert decision.intervention == "suggest_recovery_link"
    async with shop.sessions.begin() as session:
        assert await record_choice(session, decision.id, at(40)) is True
    (choice,) = await of_purchase(shop, StrategyChoice)
    assert choice.cause == ("wrong_details" if newer == "nothing" else "unclear")


# --- Notices of outages (AR-09). ----------------------------------------------------------------


@pytest.mark.asyncio
async def test_with_the_switch_off_a_notice_is_only_written_down(shop: Shop, use: Any) -> None:
    await notice(shop, minute=28)
    await failed_netbanking(shop)
    await plan(shop, 30, use())
    (look,) = await of_case(shop, DecisionLook)
    (told,) = look.outages
    assert (told["severity"], told["affects"], told["match"]) == (
        "high",
        "netbanking:hdfc",
        "same_instrument",
    )
    assert told["label"].startswith("TEST MODE")
    assert not look.outage_pauses
    (decision,) = await of_case(shop, RecoveryDecisionRecord)
    assert decision.intervention != "pause_recovery"
    assert decision.verified_facts["outages"] == []


@pytest.mark.asyncio
async def test_a_serious_notice_pauses_and_its_end_goes_on(shop: Shop, use: Any) -> None:
    current = use(provider_outage_pause_enabled=True)
    record = await notice(shop, minute=28)
    await failed_netbanking(shop)
    await plan(shop, 30, current)

    (look,), (decision,) = (
        await of_case(shop, DecisionLook),
        await of_case(shop, RecoveryDecisionRecord),
    )
    assert look.outage_pauses and look.strategy == "not_eligible"
    assert await of_purchase(shop, ExperimentAssignment) == [], "nobody is drawn while it waits"
    assert (decision.intervention, decision.hold) == ("pause_recovery", "outage")
    assert f"incident:{record}" in decision.evidence_ids
    (shown,) = decision.verified_facts["outages"]
    assert (shown["source"], shown["severity"]) == ("provider_test_mode", "high")
    assert shown["label"].startswith("TEST MODE")
    assert {item.action_type for item in await of_case(shop, RecoveryAction)} == {"wait"}
    async with shop.sessions() as session:
        case = await session.scalar(
            select(RecoveryCase).where(RecoveryCase.id == decision.recovery_case_id)
        )
    assert case is not None and case.source_incident_id is None, "it is no incident of our own"

    # Without news of it the case is left alone.
    await told_at(shop, record, 28)
    assert not await looked_at_again(shop, at(39))
    # The end. A new decision within the same round, and the plan at the next look at the case.
    await notice(shop, "resolved", 40, end=int(at(40).timestamp()))
    assert await record_changed_cases(shop.sessions, reference_time=at(41)) >= 1
    decisions = await of_case(shop, RecoveryDecisionRecord)
    assert decisions[-1].intervention != "pause_recovery"
    assert decisions[-1].decided_at == at(41)
    await plan(shop, 46, current)
    assert len(await of_purchase(shop, ExperimentAssignment)) == 1
    assert (await of_case(shop, DecisionLook))[-1].strategy == "drawn"


@pytest.mark.asyncio
async def test_a_payment_stored_while_the_round_runs_is_planned_with_its_bank(
    shop: Shop, use: Any
) -> None:
    current = use(provider_outage_pause_enabled=True)
    await notice(shop, minute=28)
    await failed_netbanking(shop)
    stored_at = at(30) + timedelta(milliseconds=50)
    async with shop.sessions.begin() as session:
        await session.execute(
            update(PaymentStateTransition)
            .where(PaymentStateTransition.payment_attempt_id == (await shop.attempt("a")).id)
            .values(processed_at=stored_at)
        )
    # The round began before the payment was stored, and still finds it.
    await plan(shop, 30, current)

    (look,), (decision,) = (
        await of_case(shop, DecisionLook),
        await of_case(shop, RecoveryDecisionRecord),
    )
    assert (look.outage_pauses, look.strategy) == (True, "not_eligible")
    assert decision.intervention == "pause_recovery"
    assert {item.action_type for item in await of_case(shop, RecoveryAction)} == {"wait"}
    assert look.decided_for == stored_at, "no plan is dated before the facts it rests on"


@pytest.mark.asyncio
@pytest.mark.parametrize("way", ["netbanking", "upi"])
async def test_a_payment_first_read_from_the_api_keeps_its_way_to_pay(
    shop: Shop, use: Any, way: str
) -> None:
    """The worker often reads a payment before its event comes. The outage holds it back too."""
    current = use(provider_outage_pause_enabled=True)
    affected, paid_with = {
        "netbanking": ({"bank": "HDFC"}, {"bank": "HDFC"}),
        "upi": ({"vpa_handle": "@okhdfc"}, {"vpa": "someone.private@okhdfc"}),
    }[way]
    await notice(shop, minute=28, method=way, instrument=affected)
    listed = {
        "id": shop.payment_id("a"),
        "amount": AMOUNT,
        "currency": "INR",
        "status": "failed",
        "order_id": shop.order_id,
        "method": way,
        "created_at": int(at(0).timestamp()),
        "error_code": "BAD_REQUEST_ERROR",
        "error_reason": "incorrect_pin",
        **paid_with,
    }
    payment = RazorpayOrderPayment.model_validate(listed)
    assert "someone" not in payment.model_dump_json()
    assert await store_order_payments(shop.sessions, [payment], versions={}, now=at(1)) == 1
    async with shop.sessions.begin() as session:
        # The answer names no shop. It is known from the order that the shop reported.
        await session.execute(
            update(Purchase)
            .where(Purchase.provider_reference == shop.order_id)
            .values(account_id=shop.account_id)
        )
    await shop.allow_contact()
    await plan(shop, 30, current)

    (look,) = await of_case(shop, DecisionLook)
    assert (look.outage_pauses, look.strategy) == (True, "not_eligible")
    (decision,) = await of_case(shop, RecoveryDecisionRecord)
    assert decision.intervention == "pause_recovery"


@pytest.mark.parametrize("odd", [None, "", 7, [], {}, "x" * 500, "@", "nobody", "@okhdfc", "name@"])
def test_an_odd_way_to_pay_never_refuses_a_payment(odd: Any) -> None:
    payment = RazorpayOrderPayment.model_validate(
        {
            "id": "pay_1",
            "amount": 100,
            "currency": "INR",
            "status": "captured",
            "order_id": "order_1",
            "created_at": 1,
            "bank": None if isinstance(odd, str) and len(odd) < 64 else odd,
            "vpa": odd,
        }
    )
    assert (payment.bank, payment.vpa_handle) == (None, None)


@pytest.mark.asyncio
async def test_a_round_that_began_earlier_does_not_undo_a_newer_decision(
    shop: Shop, use: Any
) -> None:
    current = use(provider_outage_pause_enabled=True)
    await told_at(shop, await notice(shop, minute=28), 28)
    await failed_netbanking(shop)
    stored_at = at(30) + timedelta(milliseconds=50)
    attempt_id = (await shop.attempt("a")).id
    async with shop.sessions.begin() as session:
        await session.execute(
            update(PaymentStateTransition)
            .where(PaymentStateTransition.payment_attempt_id == attempt_id)
            .values(processed_at=stored_at)
        )
    await plan(shop, 30, current)
    (paused,) = await of_case(shop, RecoveryDecisionRecord)
    async with shop.sessions.begin() as session:
        await session.execute(
            update(RecoveryCase)
            .where(RecoveryCase.id == paused.recovery_case_id)
            .values(version=RecoveryCase.version + 1)
        )
    # Another worker, whose round began before the payment was stored. Its bank is unknown there.
    await record_changed_cases(shop.sessions, reference_time=at(30), batch_size=100)
    (still,) = await of_case(shop, RecoveryDecisionRecord)
    assert (still.intervention, still.confirmed_count) == ("pause_recovery", paused.confirmed_count)
    # The next round looks at the change.
    await record_changed_cases(shop.sessions, reference_time=at(31), batch_size=100)
    (still,) = await of_case(shop, RecoveryDecisionRecord)
    assert (still.intervention, still.last_confirmed_at) == ("pause_recovery", at(31))


@pytest.mark.asyncio
async def test_the_moment_of_a_plan_counts_an_order_whose_join_is_on_its_way(
    shop: Shop, use: Any
) -> None:
    current = use()
    await failed_netbanking(shop)
    other = f"order_b_{shop.order_id[-20:]}"
    await shop.webhook("b", "failed", 1, order_id=other)
    root, attempt_id = (await shop.purchase()).id, (await shop.attempt("b")).id
    stored_at = at(30) + timedelta(milliseconds=50)
    async with shop.sessions.begin() as session:
        await session.execute(
            update(Purchase).where(Purchase.provider_reference == other).values(joined_into_id=root)
        )
        await session.execute(
            update(PaymentStateTransition)
            .where(PaymentStateTransition.payment_attempt_id == attempt_id)
            .values(processed_at=stored_at)
        )
    await plan(shop, 30, current)
    (look,) = await of_case(shop, DecisionLook)
    assert look.decided_for == stored_at


@pytest.mark.asyncio
async def test_a_notice_changes_a_decision_that_stands_already(shop: Shop, use: Any) -> None:
    current = use(provider_outage_pause_enabled=True)
    await failed_netbanking(shop)
    await plan(shop, 30, current)
    (before,) = await of_case(shop, RecoveryDecisionRecord)
    assert before.intervention == "suggest_recovery_link"
    # Without news nothing is looked at again.
    assert not await looked_at_again(shop, at(30.5))
    record = await notice(shop, minute=31)
    assert await looked_at_again(shop, at(31.5))
    last = (await of_case(shop, RecoveryDecisionRecord))[-1]
    assert last.intervention == "pause_recovery"
    assert f"incident:{record}" in last.evidence_ids

    # A mere repeat is no news.
    await told_at(shop, record, 31)
    await notice(shop, "updated", 36)
    assert not await looked_at_again(shop, at(36.5))
    async with shop.sessions() as session:
        row = await session.get_one(ProviderDowntimeRecord, record)
    assert (row.confirmed_at, row.changed_at) == (at(36), at(31))


async def looked_at_again(shop: Shop, now: datetime) -> bool:
    def seen(rows: list[Any]) -> list[Any]:
        return [(row.id, row.confirmed_count) for row in rows]

    before = seen(await of_case(shop, RecoveryDecisionRecord))
    await record_changed_cases(shop.sessions, reference_time=now, batch_size=100)
    return seen(await of_case(shop, RecoveryDecisionRecord)) != before


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("changes", "matches"),
    [
        ({"severity": "medium"}, True),
        ({"instrument": {"bank": "ICIC"}}, False),
        ({"method": "upi", "instrument": {}}, False),
        # The payment does not say which PSP it used, so nobody is sure.
        ({"instrument": {"bank": "HDFC", "something_new": "x"}}, None),
        ({"status": "scheduled", "scheduled": True, "begin": int(at(20).timestamp())}, False),
    ],
)
async def test_what_does_not_surely_concern_this_payment_stops_nothing(
    shop: Shop, use: Any, changes: dict[str, Any], matches: bool | None
) -> None:
    status = changes.pop("status", "started")
    await notice(shop, status, 28, **changes)
    await failed_netbanking(shop)
    await plan(shop, 30, use(provider_outage_pause_enabled=True))
    (look,), (decision,) = (
        await of_case(shop, DecisionLook),
        await of_case(shop, RecoveryDecisionRecord),
    )
    assert not look.outage_pauses
    assert decision.intervention != "pause_recovery"
    found = [item["match"] for item in look.outages]
    if matches is None:
        assert found == ["not_sure"] and look.outages[0]["missing"]
    else:
        assert found == (["same_instrument"] if matches else [])


@pytest.mark.asyncio
@pytest.mark.parametrize("whose", ["another_shop", "replay"])
async def test_a_notice_for_somebody_else_stops_nothing(shop: Shop, use: Any, whose: str) -> None:
    """The same bank and serious, but told to another shop, or invented for a real payment."""
    record = await (
        notice(shop, minute=28, account_id=f"other_{shop.account_id}")
        if whose == "another_shop"
        else notice(shop, minute=28, origin=NoticeOrigin.REPLAY)
    )
    await failed_netbanking(shop)
    await plan(shop, 30, use(provider_outage_pause_enabled=True))
    (look,) = await of_case(shop, DecisionLook)
    assert (look.outages, look.outage_pauses) == ([], False)
    assert (await of_case(shop, RecoveryDecisionRecord))[-1].intervention != "pause_recovery"
    async with shop.sessions.begin() as session:
        await session.execute(
            delete(ProviderDowntimeRecord).where(ProviderDowntimeRecord.id == record)
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("minute", [30.5, 15.5])
async def test_the_look_says_about_an_outage_what_the_plan_does(
    shop: Shop, use: Any, monkeypatch: pytest.MonkeyPatch, minute: float
) -> None:
    """The look runs a minute after the round began. In between an outage begins, or a notice
    becomes too old. Both ask about the beginning of the round."""
    current = use(provider_outage_pause_enabled=True)
    monkeypatch.setattr(payment_intelligence, "utc_now", lambda: at(31))
    monkeypatch.setattr(decision_intelligence, "utc_now", lambda: at(31))
    await failed_netbanking(shop)
    await notice(shop, minute=minute, begin=int(at(minute).timestamp()))
    await plan(shop, 30, current)
    (look,) = await of_case(shop, DecisionLook)
    paused = (await of_case(shop, RecoveryDecisionRecord))[-1].intervention == "pause_recovery"
    assert look.outage_pauses is paused is (minute < 30)
    assert look.strategy == ("not_eligible" if paused else "drawn")


@pytest.mark.asyncio
async def test_silence_ends_a_pause(shop: Shop, use: Any) -> None:
    current = use(provider_outage_pause_enabled=True)
    await notice(shop, minute=28)
    await failed_netbanking(shop)
    await plan(shop, 30, current)
    # Nobody confirmed it for longer than a notice counts. Nobody told us of an end either.
    await plan(shop, 46, current)
    assert (await of_case(shop, RecoveryDecisionRecord))[-1].intervention != "pause_recovery"


@pytest.mark.asyncio
async def test_a_notice_that_comes_before_the_link_is_made_stops_the_link(
    shop: Shop, use: Any
) -> None:
    """The plan said yes. The outage began afterwards, and the last check sees it."""
    current = use(provider_outage_pause_enabled=True)
    await failed_netbanking(shop)
    await plan(shop, 30, current)
    (link,) = [
        item
        for item in await of_case(shop, RecoveryAction)
        if item.action_type == "create_payment_link"
    ]
    await notice(shop, minute=30.5)
    await shop.send_link(link.id, minute=31)
    assert shop.links.links == {}
    assert (await shop.action(link.id)).status not in {"completed", "succeeded"}


@pytest.mark.parametrize(
    ("changes", "why"),
    [
        ({"razorpay_key_id": SecretStr("rzp_live_key")}, "Test Mode"),
        ({"shadow_diagnosis_enabled": False}, "shadow_diagnosis_enabled"),
        ({"razorpay_key_id": None, "razorpay_key_secret": None}, "Test Mode"),
    ],
)
def test_notices_can_only_pause_in_test_mode(changes: dict[str, Any], why: str) -> None:
    assert Settings(_env_file=None).provider_outage_pause_enabled is False
    usual = {
        "_env_file": None,
        "razorpay_key_id": SecretStr("rzp_test_key"),
        "razorpay_key_secret": SecretStr("test-secret"),
        "shadow_diagnosis_enabled": True,
        "provider_outage_pause_enabled": True,
    }
    assert Settings(**usual).outage_pause_problems() == []
    with pytest.raises(ValidationError, match=why):
        Settings(**usual | changes)
