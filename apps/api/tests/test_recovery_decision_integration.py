"""Stored decisions of whole purchases, with real services and PostgreSQL.

The models here are written by hand. They show what the backend does with an answer, a wrong
answer or none. They say nothing about how good a real model is, or how much money comes back.
"""

import asyncio
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text, update

from app.core.config import Settings, get_settings
from app.core.database import get_database_session
from app.db.models.payment import PaymentAttempt
from app.db.models.payment_truth import PaymentTruthSnapshotRecord
from app.db.models.recovery import RecoveryAction, RecoveryAgentRun, RecoveryCase
from app.db.models.recovery_decision import RecoveryDecisionRecord
from app.domain.recovery.intervention import AIContribution, HoldKind, Intervention
from app.main import app
from app.services.failed_payment_recovery_batch import run_failed_payment_recovery_batch
from app.services.recovery_action_executor import RecoveryActionNotExecutableError
from app.services.recovery_decision_service import (
    DraftDecision,
    load_decision_report,
    load_decisions,
    make_decision,
    record_changed_cases,
)
from tests.test_customer_message_integration import say
from tests.test_order_registration_integration import Orders, orders, register
from tests.test_purchase_investigation_integration import (
    UNCERTAIN,
    StandIn,
    finding,
    investigate,
    money_state,
    two_orders,
    upi_outage,
)
from tests.test_purchase_recovery_integration import KEY, Shop, at, mark_orders_checked, shop
from tests.test_safe_core_integration import (
    approve,
    second_order,
    settle,
    shop_number,
)

__all__ = ["orders", "shop", "upi_outage"]  # Shared fixtures.


async def decide(shop: Shop, case_id: UUID, minute: float = 3) -> DraftDecision:  # noqa: F811
    async with shop.sessions() as session:
        return await make_decision(session, recovery_case_id=case_id, as_of=at(minute))


async def failed_case(shop: Shop, **extra: object) -> UUID:  # noqa: F811
    """A failed payment of a customer who may be contacted."""
    await shop.webhook("a", "failed", 0, extra=extra)
    opened = await shop.open_case("a", 1)
    assert opened.recovery_case is not None
    return await agreed(shop, opened.recovery_case.id)


async def agreed(shop: Shop, case_id: UUID) -> UUID:  # noqa: F811
    await shop.allow_contact()
    async with shop.sessions.begin() as session:
        (await session.get_one(RecoveryCase, case_id)).customer_contact_allowed = True
    return case_id


async def sweep(shop: Shop, minute: float) -> None:  # noqa: F811
    await record_changed_cases(shop.sessions, reference_time=at(minute), batch_size=1_000)


async def stored(shop: Shop, case_id: UUID) -> list[RecoveryDecisionRecord]:  # noqa: F811
    async with shop.sessions() as session:
        history = await load_decisions(session, recovery_case_id=case_id, viewed_at=at(3))
    return list(reversed(history.decisions))


def chosen(draft: DraftDecision) -> tuple[str, tuple[str, ...]]:
    return draft.decision.selected.intervention.value, draft.decision.selected.reasons


def why_not(record: RecoveryDecisionRecord, intervention: Intervention) -> Any:
    return next(
        item["reasons"]
        for item in record.alternatives
        if item["intervention"] == intervention.value
    )


# --- What is chosen. ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_an_eligible_purchase_is_planned_with_a_stored_decision(shop: Shop) -> None:  # noqa: F811
    case_id = await failed_case(shop)
    await shop.plan(case_id)

    async with shop.sessions() as session:
        history = await load_decisions(session, recovery_case_id=case_id, viewed_at=at(3))
    assert history.still_holds
    (record,) = history.decisions

    assert record.intervention == "suggest_recovery_link"
    assert record.recovery_action == "create_payment_link"
    assert (record.hold, record.required_approval) == (None, [])
    assert record.agent_run_id is not None
    assert record.evidence_ids and set(record.evidence_ids) <= {
        p["evidence_id"]
        for p in record.verified_facts["payments"]  # type: ignore[attr-defined]
    }
    # Nobody told us about other orders, and the decision says so.
    assert record.verified_facts["order_visibility"] == "known_orders_only"
    assert {item["intervention"] for item in record.alternatives} == {
        item.value for item in Intervention if item is not Intervention.SUGGEST_LINK
    }
    assert record.ai_advice["contribution"] == "none"
    assert record.ai_advice["changed_the_decision"] is False
    assert record.ai_advice["planner"] == {
        "source": "deterministic",
        "model": None,
        "fallback_reason": "not_configured",
    }


@pytest.mark.asyncio
async def test_a_large_amount_names_the_approval_it_needs(shop: Shop) -> None:  # noqa: F811
    case_id = await failed_case(shop)
    await shop.plan(case_id, approval_threshold_minor=1)
    (record,) = await stored(shop, case_id)
    assert record.required_approval == ["amount_threshold"]


@pytest.mark.asyncio
async def test_a_payment_after_the_plan_is_explained_and_stops_everything(shop: Shop) -> None:  # noqa: F811
    case_id = await failed_case(shop)
    action_id = await shop.plan(case_id)
    await shop.webhook("b", "captured", 2.5)
    await sweep(shop, 3)

    plan, paid = await stored(shop, case_id)

    assert plan.ended_at == paid.decided_at
    assert paid.intervention == "suppress_paid_purchase"
    assert (paid.recovery_action, paid.reconsider_at) == (None, None)
    assert "purchase_already_paid" in why_not(paid, Intervention.SUGGEST_LINK)
    assert any("pay_b" in item for item in paid.evidence_ids)
    # The guard of the action itself refuses. It does not read the decision.
    await shop.send_link(action_id, 4)
    assert shop.links.calls == []


@pytest.mark.asyncio
async def test_a_payment_on_another_order_of_the_purchase_counts(shop: Shop) -> None:  # noqa: F811
    case_id, _ = await two_orders(shop, "captured")
    draft = await decide(shop, case_id)
    assert draft.decision.selected.intervention is Intervention.SUPPRESS_PAID


@pytest.mark.asyncio
async def test_an_undecided_payment_on_another_order_waits(shop: Shop) -> None:  # noqa: F811
    case_id, _ = await two_orders(shop, "failed", **UNCERTAIN)
    await agreed(shop, case_id)
    decision = (await decide(shop, case_id)).decision

    assert decision.selected.intervention is Intervention.WAIT_FOR_PAYMENT
    assert decision.hold is HoldKind.MONEY_SAFETY
    assert any(item.startswith("payment_undecided:") for item in decision.uncertainty)
    assert decision.reconsider_at is not None and decision.reconsider_at > at(3)


@pytest.mark.asyncio
async def test_two_payments_ask_a_person_first(shop: Shop) -> None:  # noqa: F811
    other = second_order(shop)
    await shop.webhook("a", "failed", 0, extra=shop_number(shop))
    opened = await shop.open_case("a", 1)
    assert opened.recovery_case is not None
    await shop.webhook("b", "captured", 2, extra=shop_number(shop))
    await shop.webhook("c", "captured", 2.2, order_id=other, extra=shop_number(shop))
    await settle(shop, 2.5)

    draft = await decide(shop, opened.recovery_case.id)

    assert chosen(draft)[0] == "request_human_investigation"
    assert "possible_double_payment" in chosen(draft)[1]


@pytest.mark.asyncio
async def test_a_reported_order_that_razorpay_did_not_confirm_holds(
    shop: Shop,  # noqa: F811
    orders: Orders,  # noqa: F811
) -> None:
    await shop.webhook("a", "failed", 0, extra=shop_number(shop))
    opened = await shop.open_case("a", 1)
    assert opened.recovery_case is not None
    await register(shop, second_order(shop), 2, purchase=f"P-{shop.order_id[-20:]}")
    await settle(shop, 2.2)

    decision = (await decide(shop, await agreed(shop, opened.recovery_case.id))).decision

    assert decision.selected.intervention is Intervention.CONTINUE_RECONCILIATION
    assert decision.hold is HoldKind.ORDER_EVIDENCE
    assert orders.asked == [] and shop.links.calls == []


@pytest.mark.asyncio
async def test_a_customer_who_said_stop_is_left_alone(shop: Shop) -> None:  # noqa: F811
    case_id = await failed_case(shop)
    await say(shop, "Please stop messaging me", 2)
    draft = await decide(shop, case_id)

    assert chosen(draft) == ("stop_customer_contact", ("customer_asked_to_stop",))
    assert draft.decision.hold is HoldKind.PERMISSION


@pytest.mark.asyncio
async def test_a_claim_of_payment_is_kept_apart_and_proves_nothing(shop: Shop) -> None:  # noqa: F811
    case_id = await failed_case(shop)
    await say(shop, "I already paid this order", 2)
    await sweep(shop, 3)
    record = (await stored(shop, case_id))[-1]

    assert record.intervention != "suppress_paid_purchase"
    assert record.recovery_action is None
    assert record.verified_facts["purchase_marked_paid"] is False
    assert [
        (item["claim"], item["backed_by_payment_evidence"]) for item in record.customer_claims
    ] == [("payment_made", False)]
    # The words of the customer are not copied.
    assert "already paid" not in str(vars(record))


@pytest.mark.asyncio
async def test_sources_that_disagree_stop_a_planned_link(shop: Shop) -> None:  # noqa: F811
    """Planning, approval and execution share this rule. It is not only a line in a report."""
    case_id = await failed_case(shop)
    action_id = await shop.plan(case_id)
    attempt = await shop.attempt("a")
    async with shop.sessions.begin() as session:
        await session.execute(
            update(PaymentTruthSnapshotRecord)
            .where(PaymentTruthSnapshotRecord.payment_attempt_id == attempt.id)
            .values(state="source_conflict", conflict_codes=["provider_statuses_disagree"])
        )

    draft = await decide(shop, case_id)
    await shop.send_link(action_id, 4)

    assert chosen(draft) == ("request_human_investigation", ("payment_evidence_conflict",))
    assert draft.decision.hold is HoldKind.MONEY_SAFETY
    assert shop.links.calls == []


@pytest.mark.asyncio
async def test_a_payment_that_arrives_while_a_plan_is_made(shop: Shop) -> None:  # noqa: F811
    case_id = await failed_case(shop)
    await asyncio.gather(shop.replan(case_id, 2), shop.webhook("b", "captured", 2))
    await sweep(shop, 3)

    history = await stored(shop, case_id)

    assert history[-1].intervention == "suppress_paid_purchase"
    assert [item.ended_at is None for item in history] == [False] * (len(history) - 1) + [True]
    async with shop.sessions() as session:
        links = await session.scalars(
            select(RecoveryAction.id).where(
                RecoveryAction.recovery_case_id == case_id,
                RecoveryAction.action_type == "create_payment_link",
            )
        )
    for action_id in links.all():
        await shop.send_link(action_id, 4)
    assert shop.links.calls == []


@pytest.mark.asyncio
async def test_the_payment_lab_contacts_nobody_and_needs_no_permission(shop: Shop) -> None:  # noqa: F811
    await shop.add_lab_run()
    case_id = await shop.failed_case()
    assert (await decide(shop, case_id)).decision.selected.intervention is (
        Intervention.SUGGEST_LINK
    )
    async with shop.sessions.begin() as session:
        await session.execute(
            text("DELETE FROM payment_lab_runs WHERE provider_order_id=:o"), {"o": shop.order_id}
        )
    # The same purchase in a real shop waits for a permission.
    assert (await decide(shop, case_id)).decision.hold is HoldKind.PERMISSION


# --- Outages. ----------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_an_outage_pauses_and_its_end_allows_the_link_again(
    shop: Shop,  # noqa: F811
    upi_outage: str,  # noqa: F811
) -> None:
    case_id = await failed_case(shop)
    await shop.replan(case_id, 2)
    during = (await stored(shop, case_id))[-1]

    assert (during.intervention, during.hold) == ("pause_recovery", "outage")
    assert during.evidence_ids == [f"incident:{upi_outage}"]
    assert "incident_circuit_breaker" in why_not(during, Intervention.SUGGEST_LINK)
    async with shop.sessions() as session:
        report = await load_decision_report(session, since=at(0), until=at(5), currency="INR")
    assert case_id in report.outages[upi_outage]

    async with shop.sessions.begin() as session:
        await session.execute(
            text("UPDATE revenue_incidents SET status='resolved', resolved_at=:t WHERE id=:id"),
            {"id": UUID(upi_outage), "t": at(3)},
        )
    assert (await decide(shop, case_id, 4)).decision.selected.intervention is (
        Intervention.SUGGEST_LINK
    )


@pytest.mark.asyncio
async def test_a_payment_during_an_outage_still_ends_recovery(
    shop: Shop,  # noqa: F811
    upi_outage: str,  # noqa: F811
) -> None:
    case_id = await failed_case(shop)
    await shop.webhook("b", "captured", 2)
    assert (await decide(shop, case_id)).decision.selected.intervention is (
        Intervention.SUPPRESS_PAID
    )


@pytest.mark.asyncio
async def test_an_outage_of_another_payment_method_changes_nothing(
    shop: Shop,  # noqa: F811
    upi_outage: str,  # noqa: F811
) -> None:
    async with shop.sessions.begin() as session:
        await session.execute(
            text("UPDATE revenue_incidents SET dimension_value='card' WHERE id=:id"),
            {"id": UUID(upi_outage)},
        )
    case_id = await failed_case(shop)
    assert (await decide(shop, case_id)).decision.active


# --- Holds that do not change. -----------------------------------------------------------------


class CountingPlanner:
    model_name = "written-by-hand"

    def __init__(self) -> None:
        self.calls = 0

    async def generate_plan(self, context: object) -> Any:
        self.calls += 1
        raise RuntimeError("no model in this test")


async def intake(shop: Shop, minute: float, planner: Any = None) -> None:  # noqa: F811
    await mark_orders_checked(shop)
    async with shop.sessions.begin() as session:
        # PostgreSQL stamps changes with the real clock. These tests have their own.
        mine = select(PaymentAttempt.id).where(PaymentAttempt.account_id == shop.account_id)
        await session.execute(
            update(RecoveryCase)
            .where(RecoveryCase.payment_attempt_id.in_(mine))
            .values(updated_at=at(minute - 2))
        )
    result = await run_failed_payment_recovery_batch(
        shop.sessions,
        reference_time=at(minute),
        batch_size=100,
        contact_key=KEY,
        provider=planner,
    )
    assert result.failed_ids == ()


async def counts(shop: Shop, case_id: UUID) -> tuple[int, int]:  # noqa: F811
    async with shop.sessions() as session:
        runs = await session.scalars(
            select(RecoveryAgentRun.id).where(RecoveryAgentRun.recovery_case_id == case_id)
        )
        actions = await session.scalars(
            select(RecoveryAction.id).where(RecoveryAction.recovery_case_id == case_id)
        )
        return len(runs.all()), len(actions.all())


async def my_case(shop: Shop) -> UUID:  # noqa: F811
    attempt = await shop.attempt("a")
    async with shop.sessions() as session:
        case_id = await session.scalar(
            select(RecoveryCase.id).where(RecoveryCase.payment_attempt_id == attempt.id)
        )
    assert case_id is not None
    return case_id


@pytest.mark.asyncio
async def test_a_hold_that_did_not_change_is_not_planned_again(shop: Shop) -> None:  # noqa: F811
    """It used to write a new plan and ask a model again at every look during a day."""
    planner = CountingPlanner()
    await shop.webhook("a", "failed", 0, extra=UNCERTAIN)
    await shop.allow_contact()
    await intake(shop, 2, planner)
    case_id = await my_case(shop)
    before = await counts(shop, case_id)
    (first,) = await stored(shop, case_id)
    assert (first.intervention, first.hold) == ("wait_for_payment", "money_safety")

    for _ in range(3):
        due = (await shop.case(case_id)).next_action_at
        assert due is not None
        await intake(shop, (due - at(0)).total_seconds() / 60 + 16, planner)
        again = (await shop.case(case_id)).next_action_at
        assert again is not None and again > due

    assert await counts(shop, case_id) == before
    # No link or message was possible, so there was nothing to ask a model.
    assert planner.calls == 0
    (record,) = await stored(shop, case_id)
    assert (record.confirmed_count, record.plans_avoided) == (4, 3)
    assert record.last_confirmed_at > record.decided_at


@pytest.mark.asyncio
async def test_a_hold_that_ended_is_planned_again(shop: Shop) -> None:  # noqa: F811
    await shop.webhook("a", "failed", 0, extra=UNCERTAIN)
    await shop.allow_contact()
    await intake(shop, 2)
    case_id = await my_case(shop)

    # A day later the uncertain payment can no longer succeed.
    await intake(shop, 25 * 60)

    assert (await counts(shop, case_id))[0] == 2
    wait, link = await stored(shop, case_id)
    assert wait.ended_at == link.decided_at
    assert link.intervention == "suggest_recovery_link"
    assert link.required_approval == ["uncertain_failure"]
    async with shop.sessions() as session:
        report = await load_decision_report(session, since=at(0), until=at(2000), currency="INR")
    assert report.holds["money_safety"].hours >= 24
    assert report.approval_reasons["uncertain_failure"] >= 1


@pytest.mark.asyncio
async def test_new_evidence_during_a_hold_is_never_skipped(shop: Shop) -> None:  # noqa: F811
    await shop.webhook("a", "failed", 0, extra=UNCERTAIN)
    await shop.allow_contact()
    await intake(shop, 2)
    case_id = await my_case(shop)
    await shop.webhook("b", "captured", 5)

    await intake(shop, 40)
    await sweep(shop, 41)

    assert (await stored(shop, case_id))[-1].intervention == "suppress_paid_purchase"
    assert (await stored(shop, case_id))[0].plans_avoided == 0


@pytest.mark.asyncio
async def test_a_hold_with_new_evidence_is_planned_again(shop: Shop) -> None:  # noqa: F811
    """It still waits, but for another reason than before. The old plan must not stand for it."""
    await shop.webhook("a", "failed", 0, extra=UNCERTAIN)
    await shop.allow_contact()
    await intake(shop, 2)
    case_id = await my_case(shop)
    plans = (await counts(shop, case_id))[0]
    due = (await shop.case(case_id)).next_action_at
    assert due is not None
    await shop.webhook("b", "failed", 5, extra=UNCERTAIN)

    await intake(shop, (due - at(0)).total_seconds() / 60 + 16)

    first, second = await stored(shop, case_id)
    assert first.intervention == second.intervention == "wait_for_payment"
    assert first.plans_avoided == second.plans_avoided == 0
    assert (await counts(shop, case_id))[0] == plans + 1


@pytest.mark.asyncio
async def test_without_permission_nothing_is_suggested(shop: Shop) -> None:  # noqa: F811
    await shop.webhook("a", "failed", 0)
    await intake(shop, 2)
    case_id = await my_case(shop)
    await sweep(shop, 3)

    (record,) = await stored(shop, case_id)

    assert (record.intervention, record.hold) == ("pause_recovery", "permission")
    # Nobody is asked about it before the wait for a permission ends.
    assert record.reconsider_at == at(2) + timedelta(days=1)


@pytest.mark.asyncio
async def test_the_sweep_adds_nothing_when_nothing_changed(shop: Shop) -> None:  # noqa: F811
    case_id = await failed_case(shop)
    await shop.webhook("b", "captured", 2)
    await sweep(shop, 3)
    before = await money_state(shop, case_id)

    await sweep(shop, 4)
    await asyncio.gather(sweep(shop, 5), sweep(shop, 5))

    (record,) = await stored(shop, case_id)
    assert (record.confirmed_count, record.sequence_number) == (1, 1)
    assert await money_state(shop, case_id) == before


@pytest.mark.asyncio
async def test_two_sweeps_at_once_store_one_decision(shop: Shop) -> None:  # noqa: F811
    case_id = await failed_case(shop)
    await asyncio.gather(*(sweep(shop, 3) for _ in range(4)))
    assert [item.sequence_number for item in await stored(shop, case_id)] == [1]


# --- What a model said. ------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_model_that_wants_a_link_is_recorded_and_not_followed(shop: Shop) -> None:  # noqa: F811
    await shop.webhook("a", "failed", 0, extra=UNCERTAIN)
    opened = await shop.open_case("a", 1)
    assert opened.recovery_case is not None
    case_id = opened.recovery_case.id
    alone = (await decide(shop, case_id, 5)).decision
    investigation = await investigate(
        shop,
        case_id,
        StandIn(
            lambda s: {
                "findings": [
                    finding(
                        "purchase_paid",
                        "yes",
                        s.items("get_purchase_payments")[0]["evidence_ids"][0],
                    )
                ]
            },
            lookups=[("get_purchase_payments", {})],
        ),
    )
    draft = await decide(shop, case_id, 5)

    # An invented payment is refused by the review and never becomes a fact.
    assert investigation.findings[0].accepted is False
    assert draft.decision.ai is AIContribution.REFUSED and not draft.decision.ai_useful
    assert draft.decision.selected == alone.selected
    assert draft.decision.basis == alone.basis


@pytest.mark.asyncio
async def test_a_model_that_fails_leaves_the_same_decision(shop: Shop) -> None:  # noqa: F811
    class Down:
        provider_name = "stand-in"
        model_name = "written-by-hand"

        async def next_turn(self, request: dict[str, object]) -> Any:
            raise TimeoutError

    case_id = await failed_case(shop)
    alone = (await decide(shop, case_id, 5)).decision
    await investigate(shop, case_id, Down())
    draft = await decide(shop, case_id, 5)

    assert draft.decision.ai is AIContribution.FAILED
    assert draft.decision.selected == alone.selected


# --- Approvals, shops and the API. -------------------------------------------------------------


@pytest.mark.asyncio
async def test_an_approval_for_older_evidence_does_not_help(shop: Shop) -> None:  # noqa: F811
    case_id = await failed_case(shop)
    action_id = await shop.plan(case_id, approval_threshold_minor=1)
    await shop.webhook("b", "failed", 2.5, extra=UNCERTAIN)
    await approve(shop, action_id, 3)
    draft = await decide(shop, case_id, 3.5)

    assert draft.decision.selected.intervention is Intervention.WAIT_FOR_PAYMENT
    with pytest.raises(RecoveryActionNotExecutableError):
        await shop.send_link(action_id, 4)
    assert shop.links.calls == []


@pytest.mark.asyncio
async def test_records_of_another_shop_end_in_a_person_and_show_nothing(shop: Shop) -> None:  # noqa: F811
    case_id = await failed_case(shop)
    stranger = f"acc_other_{uuid4().hex}"
    attempt = await shop.attempt("a")
    async with shop.sessions.begin() as session:
        await session.execute(
            text("UPDATE purchases SET account_id=:a WHERE id=:id"),
            {"a": stranger, "id": attempt.purchase_id},
        )
    await sweep(shop, 3)
    record = (await stored(shop, case_id))[-1]
    async with shop.sessions.begin() as session:
        await session.execute(
            text("UPDATE purchases SET account_id=:a WHERE id=:id"),
            {"a": shop.account_id, "id": attempt.purchase_id},
        )

    assert record.intervention == "request_human_investigation"
    assert record.reasons == ["records_of_another_shop_are_attached"]
    assert record.verified_facts == {}
    assert stranger not in str(vars(record))


@pytest.mark.asyncio
async def test_language_only_pauses_are_measured_and_not_released(shop: Shop) -> None:  # noqa: F811
    case_id = await failed_case(shop)
    message = await say(shop, "hmm kal dekhta hoon yaar", 2)
    draft = await decide(shop, case_id)
    if draft.messages.waiting == 0:
        pytest.fail(f"The rules understood the message: {message}")

    assert draft.decision.hold is HoldKind.LANGUAGE_ONLY
    assert draft.messages.shadow_answers == ("no_reading",)
    assert not draft.decision.active
    await sweep(shop, 3)
    async with shop.sessions() as session:
        report = await load_decision_report(
            session, since=at(0), until=at(3) + timedelta(hours=1), currency="INR"
        )
    assert report.language_only_cases >= 1
    assert report.holds["language_only"].cases >= 1


@pytest.mark.asyncio
async def test_decisions_are_read_with_the_reviewer_token_only(shop: Shop) -> None:  # noqa: F811
    case_id = await failed_case(shop)
    await shop.plan(case_id)

    async def session_of_shop() -> Any:
        async with shop.sessions() as session:
            yield session

    settings = get_settings()
    guarded = Settings.model_validate(
        settings.model_dump() | {"reviewer_access_token": "only-for-this-test"}
    )
    app.dependency_overrides[get_database_session] = session_of_shop
    app.dependency_overrides[get_settings] = lambda: guarded
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            url = f"/recovery/dashboard/cases/{case_id}/decisions"
            token = {"X-ReclaimRail-Reviewer-Token": "only-for-this-test"}
            refused = await client.get(url)
            answer = await client.get(url, headers=token)
            missing = await client.get(
                f"/recovery/dashboard/cases/{uuid4()}/decisions", headers=token
            )
            report = await client.get("/recovery/dashboard/decision-report", headers=token)
            too_long = await client.get(
                "/recovery/dashboard/decision-report?days=400", headers=token
            )
    finally:
        app.dependency_overrides.clear()

    assert refused.status_code in {401, 403}
    assert (missing.status_code, report.status_code, too_long.status_code) == (404, 200, 422)
    body = answer.json()
    # These payments are months old for the clock of the API, and it says that this matters.
    assert body["still_holds"] is False
    assert body["decisions"][0]["intervention"] == "suggest_recovery_link"
    assert {"verified_facts", "customer_claims", "ai_advice", "policy_answers"} <= set(
        body["decisions"][0]
    )
