"""Approvals, crashes, limits, joined orders and the ledger, against PostgreSQL.

Razorpay is an in-memory stand-in here, so nothing below is evidence about how
Razorpay itself behaves.
"""

import asyncio
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.exc import IntegrityError

from app.db.models.purchase import Purchase
from app.db.models.recovery import (
    RecoveryAction,
    RecoveryApproval,
    RecoveryAuditEvent,
    RecoveryCase,
)
from app.db.models.recovery_stop import RecoveryStop
from app.integrations.razorpay.orders import RazorpayOrderProvider
from app.services import recovery_outcome_batch
from app.services.failed_payment_recovery_batch import discover_plannable_case_ids
from app.services.payment_truth_reconciliation import _reconcile_one
from app.services.recovery_action_batch import run_recovery_action_batch
from app.services.recovery_action_executor import (
    RecoveryActionExecutionDisposition,
    RecoveryActionNotExecutableError,
    RecoveryActionProviderFailure,
    UnconfirmedLinkDecision,
    complete_recovery_payment_link_action,
    decide_unconfirmed_payment_link,
    prepare_recovery_payment_link_action,
    search_unconfirmed_payment_link,
)
from app.services.recovery_approval_service import (
    RecoveryApprovalConflictError,
    RecoveryApprovalDecision,
    RecoveryApprovalDecisionDisposition,
    decide_recovery_approval,
)
from app.services.recovery_audit_store import verify_persisted_recovery_audit_chain
from app.services.recovery_case_service import (
    RecoveryCaseCreationDisposition,
    RecoveryCaseIneligibilityReason,
)
from app.services.recovery_compensation_batch import settle_purchase_joins
from app.services.recovery_compensation_service import RecoveryCompensationDisposition
from app.services.recovery_dashboard_service import (
    LedgerEntryType,
    list_ledger_purchases,
    load_recovery_dashboard_summary,
)
from app.services.recovery_invariant_monitor import (
    find_invariant_violations,
    monitor_recovery_invariants,
)
from app.services.recovery_outcome_batch import (
    record_double_payments,
    settle_recovery_refunds,
)
from app.services.recovery_purchase_view import load_recovery_purchase_view
from app.services.recovery_stop_service import (
    RecoveryStopConflictError,
    activate_recovery_stop,
    release_recovery_stop,
)
from tests.test_purchase_recovery_integration import (
    AMOUNT,
    FakeOrders,
    FakePaymentLinks,
    Shop,
    at,
    order_payments,
    run_intake,
    shop,
)

__all__ = ["shop"]  # The fixture is shared with the first purchase tests.

UNCERTAIN = {"error_code": "GATEWAY_ERROR", "error_reason": "payment_timed_out"}
Disposition = RecoveryActionExecutionDisposition


async def approval_of(shop: Shop, action_id: UUID) -> RecoveryApproval:
    async with shop.sessions() as session:
        return (
            await session.scalars(
                select(RecoveryApproval).where(RecoveryApproval.recovery_action_id == action_id)
            )
        ).one()


async def approve(
    shop: Shop, action_id: UUID, minute: float
) -> RecoveryApprovalDecisionDisposition:
    approval = await approval_of(shop, action_id)
    async with shop.sessions.begin() as session:
        result = await decide_recovery_approval(
            session,
            approval_id=approval.id,
            decision=RecoveryApprovalDecision.APPROVE,
            reviewer_id="reviewer-1",
            reason="Checked the order",
            expected_version=approval.version,
            decided_at=at(minute),
        )
    return result.disposition


async def waiting_for_approval(shop: Shop) -> tuple[UUID, UUID]:
    case_id = await shop.failed_case()
    return case_id, await shop.plan(case_id, approval_threshold_minor=1)


async def outcome_of_sending(shop: Shop, action_id: UUID, minute: float) -> Disposition:
    return cast(Any, await shop.send_link(action_id, minute)).disposition


async def events_of(shop: Shop, case_id: UUID) -> list[str]:
    async with shop.sessions() as session:
        return list(
            await session.scalars(
                select(RecoveryAuditEvent.event_type)
                .where(RecoveryAuditEvent.recovery_case_id == case_id)
                .order_by(RecoveryAuditEvent.sequence_number)
            )
        )


# --- 1.6 An approval is valid only for the facts the person saw. ---------------------


@pytest.mark.asyncio
async def test_unchanged_facts_keep_the_approval_and_send_one_link(shop: Shop) -> None:
    _, action_id = await waiting_for_approval(shop)

    assert await approve(shop, action_id, 3) is RecoveryApprovalDecisionDisposition.DECIDED
    assert await outcome_of_sending(shop, action_id, 4) is Disposition.SUCCEEDED

    approval = await approval_of(shop, action_id)
    assert (approval.status, approval.decided_by) == ("approved", "reviewer-1")
    assert approval.decision_reason == "Checked the order"
    assert approval.approved_facts is not None
    assert approval.approved_facts["action.amount_minor"] == AMOUNT
    assert len(shop.links.links) == 1


async def another_payment_failed(shop: Shop, case_id: UUID, action_id: UUID) -> None:
    await shop.webhook("b", "failed", 2.5)


async def consent_changed(shop: Shop, case_id: UUID, action_id: UUID) -> None:
    async with shop.sessions.begin() as session:
        await session.execute(
            update(RecoveryCase)
            .where(RecoveryCase.id == case_id)
            .values(customer_contact_allowed=True)
        )


async def action_changed(shop: Shop, case_id: UUID, action_id: UUID) -> None:
    async with shop.sessions.begin() as session:
        await session.execute(
            update(RecoveryAction).where(RecoveryAction.id == action_id).values(amount_minor=100)
        )


async def purchase_changed(shop: Shop, case_id: UUID, action_id: UUID) -> None:
    async with shop.sessions.begin() as session:
        await session.execute(
            update(RecoveryCase).where(RecoveryCase.id == case_id).values(recovery_attempt_count=1)
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("approved_first", [False, True])
@pytest.mark.parametrize(
    ("change", "fact"),
    [
        (another_payment_failed, "payment."),
        (consent_changed, "case.contact_consent"),
        (action_changed, "action.amount_minor"),
        (purchase_changed, "purchase.recovery_attempts"),
    ],
)
async def test_any_changed_fact_cancels_the_approval(
    shop: Shop, change: Callable[..., Any], fact: str, approved_first: bool
) -> None:
    case_id, action_id = await waiting_for_approval(shop)
    if approved_first:
        assert await approve(shop, action_id, 2.2) is RecoveryApprovalDecisionDisposition.DECIDED
    await change(shop, case_id, action_id)

    if approved_first:
        assert await outcome_of_sending(shop, action_id, 4) in {
            Disposition.APPROVAL_INVALIDATED,
            # A wrong amount is refused by the rules before approval is even looked at.
            Disposition.POLICY_BLOCKED,
        }
    else:
        assert await approve(shop, action_id, 4) is RecoveryApprovalDecisionDisposition.INVALIDATED

    assert shop.links.calls == []
    approval = await approval_of(shop, action_id)
    assert approval.status == "invalidated"
    if approval.invalidation_reason == "facts_changed":
        assert any(item["fact"].startswith(fact) for item in approval.invalidation_changes)
        assert (await shop.action(action_id)).status == "cancelled"
        assert "approval.invalidated" in await events_of(shop, case_id)
    case = await shop.case(case_id)
    assert case.status in {"waiting", "escalated"}


@pytest.mark.asyncio
async def test_new_evidence_about_the_payment_cancels_the_request_and_replans(shop: Shop) -> None:
    case_id, action_id = await waiting_for_approval(shop)

    await shop.webhook("a", "failed", 2.6)

    approval = await approval_of(shop, action_id)
    assert (approval.status, approval.invalidation_reason) == (
        "invalidated",
        "payment_evidence_changed",
    )
    case = await shop.case(case_id)
    assert (case.status, case.next_action_at) == ("waiting", at(2.6))
    with pytest.raises(RecoveryApprovalConflictError):
        await approve(shop, action_id, 3)


@pytest.mark.asyncio
async def test_a_used_approval_stays_on_the_record(shop: Shop) -> None:
    """New evidence arrives after the link was sent. The approval was still given."""
    _, action_id = await waiting_for_approval(shop)
    await approve(shop, action_id, 2.2)
    await shop.send_link(action_id, 2.3)

    await shop.webhook("a", "failed", 2.6)

    assert (await approval_of(shop, action_id)).status == "approved"


@pytest.mark.asyncio
async def test_an_approval_expires(shop: Shop) -> None:
    case_id, action_id = await waiting_for_approval(shop)
    assert await approve(shop, action_id, 3) is RecoveryApprovalDecisionDisposition.DECIDED
    valid_until = (await approval_of(shop, action_id)).expires_at
    late = (valid_until - at(0)).total_seconds() / 60

    assert await outcome_of_sending(shop, action_id, late) is Disposition.APPROVAL_INVALIDATED

    assert (await approval_of(shop, action_id)).invalidation_reason == "approval_expired"
    assert (await shop.case(case_id)).status == "waiting"
    assert shop.links.calls == []


@pytest.mark.asyncio
async def test_an_approval_without_recorded_facts_cannot_be_used(shop: Shop) -> None:
    _, action_id = await waiting_for_approval(shop)
    async with shop.sessions.begin() as session:
        await session.execute(
            update(RecoveryApproval)
            .where(RecoveryApproval.recovery_action_id == action_id)
            .values(approved_facts=None, facts_sha256=None)
        )

    assert await approve(shop, action_id, 3) is RecoveryApprovalDecisionDisposition.INVALIDATED
    assert (await approval_of(shop, action_id)).invalidation_reason == "facts_not_recorded"


@pytest.mark.asyncio
@pytest.mark.parametrize("approved_first", [False, True])
async def test_a_person_cannot_override_a_paid_purchase(shop: Shop, approved_first: bool) -> None:
    _, action_id = await waiting_for_approval(shop)
    if approved_first:
        await approve(shop, action_id, 2.2)
    await shop.webhook("b", "captured", 2.5)

    if approved_first:
        assert await outcome_of_sending(shop, action_id, 4) is Disposition.POLICY_STOPPED
    else:
        assert await approve(shop, action_id, 4) is RecoveryApprovalDecisionDisposition.INVALIDATED

    assert (await approval_of(shop, action_id)).status == "invalidated"
    assert shop.links.calls == []


@pytest.mark.asyncio
async def test_payment_and_approval_at_the_same_moment_never_send_a_link(shop: Shop) -> None:
    _, action_id = await waiting_for_approval(shop)

    await asyncio.gather(
        approve(shop, action_id, 3),
        shop.webhook("b", "captured", 3),
        return_exceptions=True,
    )
    try:
        disposition = await outcome_of_sending(shop, action_id, 4)
    except RecoveryActionNotExecutableError:
        disposition = Disposition.POLICY_STOPPED

    assert disposition is not Disposition.SUCCEEDED
    assert shop.links.calls == []


# --- 1.7 A lost answer is looked up, never answered with a second link. --------------


async def lose_answer(shop: Shop, *, link_was_created: bool) -> tuple[UUID, UUID]:
    case_id = await shop.failed_case()
    action_id = await shop.plan(case_id)
    if link_was_created:
        shop.links.lose_next_create_answer = True
    else:
        shop.links.lose_next_create_request = True
    with pytest.raises(RecoveryActionProviderFailure):
        await shop.send_link(action_id)
    return case_id, action_id


async def run_worker(shop: Shop, minute: float) -> None:
    await run_recovery_action_batch(
        shop.sessions,
        provider=shop.links.provider,
        reference_time=at(minute),
        batch_size=100,
    )


@pytest.mark.asyncio
async def test_link_behind_a_lost_answer_is_found_and_used(shop: Shop) -> None:
    case_id, action_id = await lose_answer(shop, link_was_created=True)
    assert (await shop.action(action_id)).status == "needs_check"

    await run_worker(shop, 3.1)  # too early
    assert shop.links.calls == ["create"]
    await run_worker(shop, 4)

    action = await shop.action(action_id)
    (link_id,) = shop.links.links
    assert (action.status, action.provider_action_id) == ("succeeded", link_id)
    assert (await shop.case(case_id)).active_payment_link_id == link_id
    assert shop.links.calls == ["create", "find"]


@pytest.mark.asyncio
async def test_link_that_is_never_found_waits_for_a_person(shop: Shop) -> None:
    case_id, action_id = await lose_answer(shop, link_was_created=False)

    for minute in range(4, 120):
        await run_worker(shop, minute)

    assert shop.links.calls == ["create", "find", "find", "find"]
    case, action = await shop.case(case_id), await shop.action(action_id)
    assert (case.status, action.status) == ("escalated", "needs_check")
    # The slot stays taken, so a new failure cannot start a second recovery.
    await shop.webhook("b", "failed", 130)
    again = await shop.open_case("b", 131)
    assert again.disposition is RecoveryCaseCreationDisposition.EXISTING
    with pytest.raises(RecoveryActionNotExecutableError):
        await shop.send_link(action_id, 140)


async def decide(shop: Shop, action_id: UUID, decision: str, minute: float) -> None:
    async with shop.sessions.begin() as session:
        await decide_unconfirmed_payment_link(
            session,
            action_id=action_id,
            decision=UnconfirmedLinkDecision(decision),
            operator_id="operator-1",
            reason="Looked in the Razorpay dashboard",
            decided_at=at(minute),
        )


@pytest.mark.asyncio
async def test_person_confirms_there_is_no_link_and_the_same_reference_is_reused(
    shop: Shop,
) -> None:
    case_id, action_id = await lose_answer(shop, link_was_created=False)
    with pytest.raises(RecoveryActionNotExecutableError):
        await decide(shop, action_id, "confirm_no_link", 3.2)
    for minute in (4, 10, 30):
        await run_worker(shop, minute)

    await decide(shop, action_id, "confirm_no_link", 40)
    await run_worker(shop, 41)

    assert (await shop.action(action_id)).status == "succeeded"
    assert len(shop.links.links) == 1
    assert shop.links.calls[-2:] == ["find", "create"]
    assert "action.payment_link.confirm_no_link" in await events_of(shop, case_id)


@pytest.mark.asyncio
async def test_person_is_wrong_and_razorpay_still_refuses_a_second_link(shop: Shop) -> None:
    """The link exists but no search shows it. The reused reference is the last guard."""
    _, action_id = await lose_answer(shop, link_was_created=True)
    shop.links.search_is_blind = True
    for minute in (4, 10, 30):
        await run_worker(shop, minute)
    await decide(shop, action_id, "confirm_no_link", 40)

    await run_worker(shop, 41)

    assert len(shop.links.links) == 1
    assert (await shop.action(action_id)).status == "needs_check"
    shop.links.search_is_blind = False
    await run_worker(shop, 43)
    assert (await shop.action(action_id)).status == "succeeded"


@pytest.mark.asyncio
@pytest.mark.parametrize("appears", [True, False])
async def test_a_hidden_link_is_looked_for_until_it_must_have_expired(
    shop: Shop, appears: bool
) -> None:
    """The customer paid another way, but a link nobody can see could still be paid."""
    case_id, action_id = await lose_answer(shop, link_was_created=True)
    shop.links.search_is_blind = True
    for minute in (4, 10, 30):
        await run_worker(shop, minute)
    await shop.webhook("b", "captured", 40)
    assert await shop.guard(case_id, 41) is RecoveryCompensationDisposition.DEFERRED
    assert not await shop.guard_finds(case_id, 60)
    assert await shop.guard_finds(case_id, 101)

    if appears:
        shop.links.search_is_blind = False
        assert await shop.guard(case_id, 101) is RecoveryCompensationDisposition.CANCELLED
        assert [link["status"] for link in shop.links.links.values()] == ["cancelled"]
        return
    minute = 101.0
    while await shop.guard(case_id, minute) is RecoveryCompensationDisposition.DEFERRED:
        due = (await shop.case(case_id)).next_action_at
        assert due is not None
        minute = (due - at(0)).total_seconds() / 60
    # Sent at minute 3 with a lifetime of 24 hours.
    assert minute >= 24 * 60
    assert (await shop.case(case_id)).status == "cancelled"
    assert (await shop.action(action_id)).status == "cancelled"


@pytest.mark.asyncio
async def test_a_later_recovery_cannot_open_a_second_link_beside_a_hidden_one(shop: Shop) -> None:
    """Everyone agreed there was no link, and a new recovery started. All were wrong."""
    _, action_id = await lose_answer(shop, link_was_created=True)
    shop.links.search_is_blind = True
    for minute in (4, 10, 30):
        await run_worker(shop, minute)
    async with shop.sessions.begin() as session:
        await decide_unconfirmed_payment_link(
            session,
            action_id=action_id,
            decision=UnconfirmedLinkDecision.CONFIRM_NO_LINK,
            operator_id="operator-1",
            reason="Nothing in the dashboard",
            decided_at=at(40),
            maximum_attempts=1,
        )
    shop.links.search_is_blind = False
    await shop.webhook("b", "failed", 60)
    opened = await shop.open_case("b", 61)
    assert opened.disposition is RecoveryCaseCreationDisposition.CREATED
    assert opened.recovery_case is not None

    second = await shop.plan(opened.recovery_case.id, 62)
    await run_worker(shop, 63)
    await run_worker(shop, 65)

    assert second != action_id
    (link_id,) = shop.links.links
    action = await shop.action(second)
    assert (action.status, action.provider_action_id) == ("succeeded", link_id)
    assert action.link_reference_action_id == action_id


@pytest.mark.asyncio
async def test_failed_searches_are_not_counted_as_empty(shop: Shop) -> None:
    case_id, action_id = await lose_answer(shop, link_was_created=True)
    shop.links.search_fails = True
    for minute in range(4, 400, 6):
        await run_worker(shop, minute)

    assert (await shop.action(action_id)).provider_lookup_count == 0
    assert (await shop.case(case_id)).status == "escalated"
    with pytest.raises(RecoveryActionNotExecutableError):
        await decide(shop, action_id, "confirm_no_link", 401)

    shop.links.search_fails = False
    await decide(shop, action_id, "search_again", 402)
    await run_worker(shop, 402)
    assert (await shop.action(action_id)).status == "succeeded"


@pytest.mark.asyncio
@pytest.mark.parametrize("crash", ["before_request", "after_request", "after_answer"])
async def test_worker_crash_at_every_step_leaves_one_link(shop: Shop, crash: str) -> None:
    case_id = await shop.failed_case()
    action_id = await shop.plan(case_id)
    async with shop.sessions.begin() as session:
        preparation = await prepare_recovery_payment_link_action(
            session, action_id=action_id, executed_at=at(3)
        )
    prepared = preparation.prepared
    assert prepared is not None
    if crash != "before_request":
        link = await shop.links.create_payment_link(prepared.request)
    if crash == "after_answer":
        with pytest.raises(RuntimeError):
            async with shop.sessions.begin() as session:
                await complete_recovery_payment_link_action(
                    session,
                    prepared=prepared,
                    payment_link=link,
                    recovered_existing_link=False,
                    completed_at=at(3.1),
                )
                raise RuntimeError("process killed before commit")

    for minute in range(4, 60):
        await run_worker(shop, minute)

    if crash == "before_request":
        assert "create" not in shop.links.calls
        assert (await shop.case(case_id)).status == "escalated"
    else:
        assert shop.links.calls.count("create") == 1
        assert (await shop.action(action_id)).status == "succeeded"
        assert (await shop.case(case_id)).recovery_attempt_count == 1


@pytest.mark.asyncio
async def test_two_workers_count_one_search_once(shop: Shop) -> None:
    _, action_id = await lose_answer(shop, link_was_created=False)

    await asyncio.gather(
        *(
            search_unconfirmed_payment_link(
                shop.sessions,
                action_id=action_id,
                provider=shop.links.provider,
                searched_at=at(4),
            )
            for _ in range(4)
        ),
        return_exceptions=True,
    )

    assert (await shop.action(action_id)).provider_lookup_count == 1


@pytest.mark.asyncio
async def test_customer_pays_while_the_link_is_unconfirmed(shop: Shop) -> None:
    case_id, action_id = await lose_answer(shop, link_was_created=True)
    await shop.webhook("b", "captured", 3.2)

    # The search and the guard may meet the link in either order.
    await run_worker(shop, 4)
    assert await shop.guard(case_id, 5) is RecoveryCompensationDisposition.CANCELLED

    (link,) = shop.links.links.values()
    assert link["status"] == "cancelled"
    assert (await shop.action(action_id)).provider_action_id == link["id"]


# --- 1.8 Limits belong to the purchase, and every refusal has a fixed code. ----------


async def close_case(shop: Shop, case_id: UUID, **values: object) -> None:
    async with shop.sessions.begin() as session:
        await session.execute(
            update(RecoveryCase)
            .where(RecoveryCase.id == case_id)
            .values(
                status="cancelled",
                closed_at=at(5),
                close_reason="payment_link_expired_without_recovery",
                active_payment_link_id=None,
                **values,
            )
        )


def guardrails(plan: Any) -> set[str]:
    return {code for action in plan.actions for code in action.policy_guardrails}


@pytest.mark.asyncio
async def test_attempts_are_counted_across_all_cases_of_a_purchase(shop: Shop) -> None:
    first = await shop.failed_case()
    await close_case(shop, first, recovery_attempt_count=3)
    await shop.webhook("b", "failed", 6)
    second = await shop.open_case("b", 7)
    assert second.recovery_case is not None

    async with shop.sessions() as session:
        view = await load_recovery_purchase_view(
            session, recovery_case_id=second.recovery_case.id, viewed_at=at(8)
        )
    assert view.recovery_attempts_used == 3
    assert view.stop_reasons == ("max_attempts_reached",)

    plan = await shop.replan(second.recovery_case.id, 8)

    assert "create_payment_link" not in {
        action.action_type for action in plan.actions if action.status == "allowed"
    }


@pytest.mark.asyncio
async def test_uncertain_failure_waits_and_then_needs_a_person(shop: Shop) -> None:
    await shop.webhook("a", "failed", 0, extra=UNCERTAIN)
    opened = await shop.open_case("a", 1)
    assert opened.recovery_case is not None
    case_id = opened.recovery_case.id

    seen: list[datetime] = []
    minute = 2.0
    while minute < 24 * 60:
        plan = await shop.replan(case_id, minute)
        assert all(action.action_type != "create_payment_link" for action in plan.actions)
        due = (await shop.case(case_id)).next_action_at
        assert due is not None and due > at(minute)
        seen.append(due)
        minute = (due - at(0)).total_seconds() / 60

    assert [moment - at(0) for moment in seen] == [
        timedelta(minutes=10),
        timedelta(hours=1),
        timedelta(hours=6),
        timedelta(hours=24),
    ]
    plan = await shop.replan(case_id, 24 * 60 + 1)
    (action,) = [a for a in plan.actions if a.action_type == "create_payment_link"]
    assert action.status == "approval_required"
    assert "uncertain_failure" in str((await approval_of(shop, action.id)).request_context)


# A person must be asked, and only after the wait. Each kind of weak evidence on its own.
WEAK_EVIDENCE = {
    "generic decline": {"error_reason": "payment_declined"},
    "generic failure": {"error_reason": "payment_failed"},
    "reason missing": {"error_reason": None},
    "code and reason missing": {"error_code": None, "error_reason": None},
    "unknown reason": {"error_reason": "a_reason_razorpay_adds_later"},
    "unknown code and reason": {"error_code": "NEW_ERROR", "error_reason": "something_new"},
    "the code contradicts who refused": {
        "error_code": "GATEWAY_ERROR",
        "error_reason": "payment_declined",
        "error_source": "customer",
        "method": "card",
    },
    "the bank refused, but the payment is still open": {
        "error_reason": "deemed_transaction",
        "error_source": "issuer_bank",
        "method": "card",
    },
}


@pytest.mark.parametrize("extra", WEAK_EVIDENCE.values(), ids=WEAK_EVIDENCE)
@pytest.mark.asyncio
async def test_weak_failure_evidence_never_leads_to_an_immediate_link(
    shop: Shop, extra: dict[str, object]
) -> None:
    await shop.webhook("a", "failed", 0, extra=extra)
    opened = await shop.open_case("a", 1)
    assert opened.recovery_case is not None
    case_id = opened.recovery_case.id

    for minute in (2, 61, 24 * 60 - 1):
        plan = await shop.replan(case_id, minute)
        assert all(action.action_type != "create_payment_link" for action in plan.actions)

    plan = await shop.replan(case_id, 24 * 60 + 1)
    (action,) = [a for a in plan.actions if a.action_type == "create_payment_link"]
    assert action.status == "approval_required"
    assert shop.links.calls == []


@pytest.mark.parametrize("extra", WEAK_EVIDENCE.values(), ids=WEAK_EVIDENCE)
@pytest.mark.asyncio
async def test_a_weak_second_failure_stops_a_link_that_was_already_planned(
    shop: Shop, extra: dict[str, object]
) -> None:
    action_id = await shop.plan(await shop.failed_case())
    await shop.webhook("b", "failed", 2.5, extra=extra)

    assert await outcome_of_sending(shop, action_id, 3) is Disposition.POLICY_BLOCKED
    assert shop.links.calls == []
    assert (await shop.action(action_id)).policy_guardrails == ["uncertain_failure_hold"]


@pytest.mark.asyncio
async def test_uncertain_second_failure_holds_back_a_planned_link(shop: Shop) -> None:
    case_id = await shop.failed_case()
    action_id = await shop.plan(case_id)
    await shop.webhook("b", "failed", 2.5, extra=UNCERTAIN)

    assert await outcome_of_sending(shop, action_id, 3) is Disposition.POLICY_BLOCKED

    assert shop.links.calls == []
    assert (await shop.action(action_id)).policy_guardrails == ["uncertain_failure_hold"]
    case = await shop.case(case_id)
    assert case.status == "waiting"
    assert case.next_action_at is not None


async def stop(shop: Shop, account_id: str | None, minute: float) -> UUID:
    async with shop.sessions.begin() as session:
        return (
            await activate_recovery_stop(
                session,
                account_id=account_id,
                reason=f"Test stop {shop.account_id}",
                activated_by="operator-1",
                activated_at=at(minute),
            )
        ).id


@pytest.mark.asyncio
async def test_account_stop_blocks_new_links_until_released(shop: Shop) -> None:
    case_id = await shop.failed_case()
    action_id = await shop.plan(case_id)
    stop_id = await stop(shop, shop.account_id, 2.5)
    with pytest.raises(RecoveryStopConflictError):
        await stop(shop, shop.account_id, 2.6)

    assert await outcome_of_sending(shop, action_id, 3) is Disposition.POLICY_BLOCKED
    assert (await shop.action(action_id)).policy_guardrails == ["emergency_stop_account"]
    blocked = await shop.replan(case_id, 20)
    assert all(action.action_type != "create_payment_link" for action in blocked.actions)

    async with shop.sessions.begin() as session:
        await release_recovery_stop(
            session, stop_id=stop_id, reason="Fixed", released_by="operator-2", released_at=at(21)
        )
    due = (await shop.case(case_id)).next_action_at
    assert due is not None
    async with shop.sessions.begin() as session:
        await session.execute(
            update(RecoveryCase).where(RecoveryCase.id == case_id).values(updated_at=at(20))
        )
    async with shop.sessions() as session:
        assert case_id in await discover_plannable_case_ids(
            session, reference_time=due + timedelta(minutes=2), batch_size=100
        )
    freed = await shop.replan(case_id, 40)
    (action,) = [a for a in freed.actions if a.action_type == "create_payment_link"]
    assert await outcome_of_sending(shop, action.id, 41) is Disposition.SUCCEEDED


@pytest.mark.asyncio
async def test_a_stop_for_another_account_changes_nothing(shop: Shop) -> None:
    case_id = await shop.failed_case()
    action_id = await shop.plan(case_id)
    other = await stop(shop, f"other_{shop.account_id}", 2.5)

    assert await outcome_of_sending(shop, action_id, 3) is Disposition.SUCCEEDED
    async with shop.sessions() as session:
        assert (await session.get_one(RecoveryStop, other)).released_at is None


@pytest.mark.asyncio
async def test_links_are_still_withdrawn_during_a_stop(shop: Shop) -> None:
    case_id, _ = await shop.case_with_link()
    await stop(shop, shop.account_id, 3.5)
    await shop.webhook("b", "captured", 4)

    assert await shop.guard(case_id, 5) is RecoveryCompensationDisposition.CANCELLED


@pytest.mark.asyncio
async def test_a_stop_blocks_approval_but_keeps_the_request(shop: Shop) -> None:
    _, action_id = await waiting_for_approval(shop)
    await stop(shop, shop.account_id, 2.5)

    with pytest.raises(RecoveryApprovalConflictError, match="emergency_stop_account"):
        await approve(shop, action_id, 3)
    assert (await approval_of(shop, action_id)).status == "pending"


# --- Several Razorpay orders, one shop purchase. --------------------------------------


def second_order(shop: Shop) -> str:
    return f"order_second_{shop.order_id[-20:]}"


def shop_number(shop: Shop, **extra: object) -> dict[str, object]:
    return {"notes": {"purchase_id": f"P-{shop.order_id[-20:]}", "email": "a@example.com"}} | extra


async def root_of(shop: Shop, name: str) -> Purchase:
    attempt = await shop.attempt(name)
    async with shop.sessions() as session:
        return await session.get_one(Purchase, attempt.purchase_id)


async def settle(shop: Shop, minute: float) -> None:
    await settle_purchase_joins(shop.sessions, reference_time=at(minute))


@pytest.mark.asyncio
async def test_two_orders_of_one_purchase_share_one_case(shop: Shop) -> None:
    await shop.webhook("a", "failed", 0, extra=shop_number(shop))
    await shop.webhook("b", "failed", 0.5, order_id=second_order(shop), extra=shop_number(shop))

    first, second = await shop.open_case("a", 1), await shop.open_case("b", 1)

    assert first.disposition is RecoveryCaseCreationDisposition.CREATED
    assert second.disposition is RecoveryCaseCreationDisposition.EXISTING
    root = await root_of(shop, "a")
    assert root.reference_type == "merchant"
    assert root.id == (await root_of(shop, "b")).id


@pytest.mark.asyncio
async def test_a_second_order_with_a_new_amount_still_pays_for_the_purchase(shop: Shop) -> None:
    """The shop gave a discount and made a new order. The customer must not be asked again."""
    await shop.webhook("a", "failed", 0, extra=shop_number(shop))
    opened = await shop.open_case("a", 1)
    assert opened.recovery_case is not None
    case_id = opened.recovery_case.id
    await shop.send_link(await shop.plan(case_id))

    discounted = shop_number(shop) | {"amount": AMOUNT - 50_000}
    await shop.webhook("b", "captured", 4, order_id=second_order(shop), extra=discounted)

    assert (await shop.attempt("b")).amount_minor == AMOUNT - 50_000
    assert (await root_of(shop, "a")).status == "paid"
    assert await shop.guard_finds(case_id, 5)
    assert await shop.guard(case_id, 5) is RecoveryCompensationDisposition.CANCELLED


@pytest.mark.asyncio
async def test_payment_on_the_second_order_withdraws_the_link_of_the_first(shop: Shop) -> None:
    await shop.webhook("a", "failed", 0, extra=shop_number(shop))
    opened = await shop.open_case("a", 1)
    assert opened.recovery_case is not None
    case_id = opened.recovery_case.id
    await shop.send_link(await shop.plan(case_id))

    await shop.webhook("b", "captured", 4, order_id=second_order(shop), extra=shop_number(shop))

    assert await shop.guard_finds(case_id, 4)
    assert await shop.guard(case_id, 5) is RecoveryCompensationDisposition.CANCELLED


@pytest.mark.asyncio
async def test_first_failures_of_two_orders_at_once_make_one_purchase(shop: Shop) -> None:
    await asyncio.gather(
        shop.webhook("a", "failed", 0, extra=shop_number(shop)),
        shop.webhook("b", "failed", 0, order_id=second_order(shop), extra=shop_number(shop)),
    )
    results = await asyncio.gather(shop.open_case("a", 1), shop.open_case("b", 1))

    assert len({r.recovery_case.id for r in results if r.recovery_case}) == 1


async def two_separate_recoveries(shop: Shop) -> tuple[UUID, UUID]:
    """Both orders got their own link before we learned they are one purchase."""
    cases = []
    for name, order in (("a", None), ("b", second_order(shop))):
        await shop.webhook(name, "failed", 0, order_id=order)
        opened = await shop.open_case(name, 1)
        assert opened.recovery_case is not None
        await shop.send_link(await shop.plan(opened.recovery_case.id))
        cases.append(opened.recovery_case.id)
    return cases[0], cases[1]


@pytest.mark.asyncio
@pytest.mark.parametrize("flagged", [True, False])
async def test_two_paid_links_are_a_double_payment_and_only_unflagged_ones_an_alarm(
    shop: Shop, flagged: bool
) -> None:
    cases = await two_separate_recoveries(shop)
    links = sorted(shop.links.links.values(), key=lambda link: str(link["reference_id"]))
    for number, link in enumerate(links):
        link |= {
            "status": "paid",
            "amount_paid": AMOUNT,
            "payments": [{"payment_id": shop.payment_id(f"link{number}"), "status": "captured"}],
        }
    for case_id in cases:
        async with shop.sessions() as session:
            action_id = await session.scalar(
                select(RecoveryAction.id).where(
                    RecoveryAction.recovery_case_id == case_id,
                    RecoveryAction.action_type == "create_payment_link",
                )
            )
        assert action_id is not None
        assert await shop.reconcile(case_id, action_id, 4) == "recovered"
    await learn_shop_number(shop, "a", 5)
    await learn_shop_number(shop, "b", 5)
    await settle(shop, 6)

    root = await root_of(shop, "a")
    assert root.possible_double_payment_at is not None
    if not flagged:
        async with shop.sessions.begin() as session:
            await session.execute(
                update(Purchase)
                .where(Purchase.id == root.id)
                .values(possible_double_payment_at=None, possible_double_payment_id=None)
            )
    async with shop.sessions() as session:
        found = {
            item.code
            for item in await find_invariant_violations(session, checked_at=at(7))
            if item.account_id == shop.account_id
        }
    assert found == (set() if flagged else {"purchase_recovered_twice"})


async def learn_shop_number(shop: Shop, name: str, minute: float) -> FakeOrders:
    """The provider check reads the order and finds the shop's number in its notes."""
    provider = order_payments(shop, [("a", "failed", 0)] if name == "a" else [])
    orders = cast(FakeOrders, provider)
    orders.notes = {"purchase_id": f"P-{shop.order_id[-20:]}"}
    attempt = await shop.attempt(name)
    async with shop.sessions() as session:
        await _reconcile_one(
            session, attempt_id=attempt.id, provider=provider, reference_time=at(minute)
        )
        await session.commit()
    return orders


@pytest.mark.asyncio
async def test_two_recoveries_become_one_when_the_orders_are_joined(shop: Shop) -> None:
    first, second = await two_separate_recoveries(shop)
    assert len(shop.links.links) == 2
    await learn_shop_number(shop, "a", 5)
    await learn_shop_number(shop, "b", 5)

    # Until the rows are merged, neither purchase may start anything new.
    async with shop.sessions() as session:
        view = await load_recovery_purchase_view(session, recovery_case_id=second, viewed_at=at(5))
    assert view.join_pending
    await settle(shop, 6)

    withdrawn = [c for c in (first, second) if (await shop.case(c)).link_withdrawal_reason]
    assert len(withdrawn) == 1
    assert await shop.guard_finds(withdrawn[0], 6)
    assert await shop.guard(withdrawn[0], 6) is RecoveryCompensationDisposition.CANCELLED
    assert sorted(link["status"] for link in shop.links.links.values()) == ["cancelled", "created"]
    closed = await shop.case(withdrawn[0])
    assert (closed.status, closed.close_reason) == ("cancelled", "purchase_joined_another")
    assert not await shop.guard_finds(withdrawn[0], 60)
    async with shop.sessions() as session:
        assert not [
            v
            for v in await find_invariant_violations(session, checked_at=at(7))
            if v.account_id == shop.account_id
        ]


@pytest.mark.asyncio
async def test_order_paid_before_joining_stops_the_other_recovery(shop: Shop) -> None:
    first, second = await two_separate_recoveries(shop)
    await shop.webhook("c", "captured", 4, order_id=second_order(shop))
    await learn_shop_number(shop, "a", 5)
    await learn_shop_number(shop, "b", 5)
    await settle(shop, 6)

    for case_id in (first, second):
        assert await shop.guard_finds(case_id, 6)
        assert await shop.guard(case_id, 6) is RecoveryCompensationDisposition.CANCELLED
    assert {link["status"] for link in shop.links.links.values()} == {"cancelled"}
    assert (await root_of(shop, "a")).status == "paid"


@pytest.mark.asyncio
async def test_payment_on_an_older_link_withdraws_the_newer_link(shop: Shop) -> None:
    first, first_action = await shop.case_with_link()
    await close_case(shop, first)
    await shop.webhook("b", "failed", 6)
    opened = await shop.open_case("b", 7)
    assert opened.recovery_case is not None
    second = opened.recovery_case.id
    await shop.send_link(await shop.plan(second, 60), 61)

    link = shop.links.links[str((await shop.action(first_action)).provider_action_id)]
    link |= {
        "status": "paid",
        "amount_paid": AMOUNT,
        "payments": [{"payment_id": shop.payment_id("link"), "status": "captured"}],
    }
    await shop.reconcile(first, first_action, 62)

    root = await shop.purchase()
    assert (root.paid_source, root.paid_recovery_case_id) == ("recovery_link", first)
    assert await shop.guard_finds(second, 62)
    assert await shop.guard(second, 63) is RecoveryCompensationDisposition.CANCELLED


@pytest.mark.asyncio
async def test_both_orders_paid_is_shown_as_possible_double_payment(shop: Shop) -> None:
    await shop.webhook("a", "captured", 0)
    await shop.webhook("b", "captured", 0, order_id=second_order(shop))
    await learn_shop_number(shop, "a", 5)
    await learn_shop_number(shop, "b", 5)
    await settle(shop, 6)

    root = await root_of(shop, "a")
    assert {root.paid_provider_payment_id, root.possible_double_payment_id} == {
        shop.payment_id("a"),
        shop.payment_id("b"),
    }


@pytest.mark.asyncio
async def test_no_case_opens_while_a_join_is_pending(shop: Shop) -> None:
    await two_separate_recoveries(shop)
    await learn_shop_number(shop, "b", 5)
    await shop.webhook("d", "failed", 5.5, order_id=second_order(shop))
    async with shop.sessions.begin() as session:
        await session.execute(
            update(RecoveryCase)
            .where(RecoveryCase.payment_attempt_id == (await shop.attempt("b")).id)
            .values(status="exhausted", closed_at=at(5), active_payment_link_id=None)
        )

    result = await shop.open_case("d", 6)

    assert result.ineligibility_reasons == (RecoveryCaseIneligibilityReason.PURCHASE_JOIN_PENDING,)


@pytest.mark.asyncio
async def test_the_same_number_at_another_account_is_another_purchase(shop: Shop) -> None:
    await shop.webhook("a", "failed", 0, extra=shop_number(shop))
    mine, shop.account_id = shop.account_id, f"{shop.account_id}_x"
    try:
        await shop.webhook("b", "failed", 0, order_id=second_order(shop), extra=shop_number(shop))
        assert (await root_of(shop, "a")).id != (await root_of(shop, "b")).id
    finally:
        await shop.cleanup()
        shop.account_id = mine


@pytest.mark.asyncio
async def test_failed_payment_on_the_link_order_belongs_to_the_purchase(shop: Shop) -> None:
    """Razorpay may give a link its own order. We learn its number from the link."""
    case_id, action_id = await shop.case_with_link()
    link_order = f"order_link_{shop.order_id[-20:]}"
    (link,) = shop.links.links.values()
    link["order_id"] = link_order
    await shop.reconcile(case_id, action_id, 4)

    await shop.webhook("link", "failed", 5, order_id=link_order, extra=UNCERTAIN)

    assert (await shop.attempt("link")).purchase_id == (await shop.purchase()).id
    result = await shop.open_case("link", 6)
    assert result.disposition is RecoveryCaseCreationDisposition.EXISTING
    async with shop.sessions() as session:
        view = await load_recovery_purchase_view(session, recovery_case_id=case_id, viewed_at=at(6))
    assert "uncertain_failure_hold" in view.stop_reasons
    assert [a.made_on_recovery_link for a in view.attempts] == [False, True]
    assert view.order_count == 1


@pytest.mark.asyncio
async def test_receipt_is_not_a_purchase_number_unless_the_shop_says_so(shop: Shop) -> None:
    await shop.webhook("a", "failed", 0)
    attempt = await shop.attempt("a")
    provider = cast(FakeOrders, order_payments(shop, []))
    for minute in (5, 10):
        async with shop.sessions() as session:
            await _reconcile_one(
                session,
                attempt_id=attempt.id,
                provider=cast(RazorpayOrderProvider, provider),
                reference_time=at(minute),
            )
            await session.commit()

    purchase = await shop.purchase()
    assert purchase.joined_into_id is None
    assert purchase.merchant_reference_checked_at == at(5)
    assert provider.order_reads == 1


# --- Recovery outside the Payment Lab. ------------------------------------------------


@pytest.mark.asyncio
async def test_general_intake_waits_until_the_order_was_checked(shop: Shop) -> None:
    await shop.webhook("a", "failed", 0)
    assert await run_intake(shop, 2, orders_checked=False) == ()

    await learn_shop_number(shop, "a", 3)
    assert len(await run_intake(shop, 5, orders_checked=False)) == 1


@pytest.mark.asyncio
async def test_failure_on_a_known_link_order_opens_no_second_recovery(shop: Shop) -> None:
    case_id, action_id = await shop.case_with_link()
    link_order = f"order_link_{shop.order_id[-20:]}"
    (link,) = shop.links.links.values()
    link["order_id"] = link_order
    await shop.reconcile(case_id, action_id, 4)
    # Neither our note nor our description: only the order number gives it away.
    await shop.webhook("link", "failed", 5, order_id=link_order)

    assert await run_intake(shop, 10) == (case_id,)


# --- 1.9 The ledger counts purchases, and claims only what Razorpay confirmed. --------


async def ledger(shop: Shop) -> dict[str, int]:
    """This shop's amounts per total."""
    amounts: dict[str, int] = {}
    async with shop.sessions() as session:
        mine = set(
            await session.scalars(
                select(Purchase.id).where(Purchase.provider_reference.contains(shop.order_id[-20:]))
            )
        )
        for entry in LedgerEntryType:
            rows = [
                row
                for row in await list_ledger_purchases(
                    session, currency="INR", entry=entry, limit=1000
                )
                if row.purchase_id in mine
            ]
            assert len(rows) <= 1, "a purchase was counted twice"
            if rows:
                amounts[entry.value] = rows[0].amount_minor
    return amounts


@pytest.mark.asyncio
async def test_ledger_follows_a_purchase_from_risk_to_recovery_and_refund(shop: Shop) -> None:
    case_id, action_id = await shop.case_with_link()
    assert await ledger(shop) == {"at_risk": AMOUNT}

    shop.links.pay(shop.payment_id("link"))
    assert await shop.reconcile(case_id, action_id, 5) == "recovered"
    assert await ledger(shop) == {"recovered": AMOUNT}

    await shop.webhook(
        "link",
        "captured",
        6,
        order_id=f"order_link_{shop.order_id[-20:]}",
        extra={"amount_refunded": 100_000},
    )
    await settle_recovery_refunds(shop.sessions, reference_time=at(7), batch_size=100)
    assert await ledger(shop) == {"recovered": AMOUNT - 100_000}
    assert await settle_recovery_refunds(shop.sessions, reference_time=at(8), batch_size=100) == 0

    await shop.webhook("link", "refunded", 9, order_id=f"order_link_{shop.order_id[-20:]}")
    await settle_recovery_refunds(shop.sessions, reference_time=at(10), batch_size=100)
    assert await ledger(shop) == {}
    assert (await events_of(shop, case_id)).count("outcome.recovery_refunded") == 2


@pytest.mark.asyncio
async def test_a_refund_is_settled_after_the_paid_order_was_joined(shop: Shop) -> None:
    case_id, action_id = await shop.case_with_link()
    shop.links.pay(shop.payment_id("link"))
    assert await shop.reconcile(case_id, action_id, 5) == "recovered"
    await learn_shop_number(shop, "a", 6)
    await settle(shop, 6)

    # The order row still names the payment, and so does the shop's purchase.
    async with shop.sessions() as session:
        paid = await session.scalars(
            select(Purchase).where(Purchase.paid_recovery_case_id == case_id)
        )
        assert len(paid.all()) == 2

    order_id = f"order_link_{shop.order_id[-20:]}"
    await shop.webhook("link", "refunded", 7, order_id=order_id)
    assert await settle_recovery_refunds(shop.sessions, reference_time=at(8), batch_size=100) == 1
    assert (await events_of(shop, case_id)).count("outcome.recovery_refunded") == 1


@pytest.mark.asyncio
async def test_original_payment_counts_as_a_withdrawn_link_and_no_recovery(shop: Shop) -> None:
    case_id, action_id = await shop.case_with_link()
    await shop.webhook("b", "captured", 4)
    await shop.guard(case_id, 5)
    await shop.reconcile(case_id, action_id, 6)

    assert await ledger(shop) == {"link_withdrawn": AMOUNT}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("refunded", "expected"),
    [("b", {"recovered": AMOUNT}), ("link", {})],
)
async def test_nothing_is_claimed_until_a_double_payment_is_settled(
    shop: Shop, refunded: str, expected: dict[str, int]
) -> None:
    case_id, action_id = await shop.case_with_link()
    shop.links.pay(shop.payment_id("link"))
    await shop.reconcile(case_id, action_id, 4)
    link_order = f"order_link_{shop.order_id[-20:]}"
    await shop.webhook("link", "captured", 4.5, order_id=link_order)
    await shop.webhook("b", "captured", 5)
    assert await ledger(shop) == {"possible_double_payment": AMOUNT}

    await shop.webhook(refunded, "refunded", 6, order_id=link_order if refunded == "link" else None)
    await settle_recovery_refunds(shop.sessions, reference_time=at(7), batch_size=100)

    assert await ledger(shop) == expected


@pytest.mark.asyncio
async def test_the_case_history_tells_the_whole_story_of_a_double_payment(shop: Shop) -> None:
    """Both simulated double payments: the link is paid, hours later the original succeeds."""
    case_id, action_id = await shop.case_with_link()
    shop.links.pay(shop.payment_id("link"))
    await shop.reconcile(case_id, action_id, 4)
    link_order = f"order_link_{shop.order_id[-20:]}"
    await shop.webhook("link", "captured", 4.5, order_id=link_order)

    async def work(minute: float) -> int:
        return await record_double_payments(
            shop.sessions, reference_time=at(minute), batch_size=100
        )

    assert await work(5) == 0  # One payment is a recovery, not a double payment.
    asked = list(shop.links.calls)

    await shop.webhook("a", "captured", 285)
    assert await work(286) == 1
    assert await work(287) == 0

    # Our link was already paid, so there is nothing left to withdraw.
    assert await shop.guard_finds(case_id, 288) is False
    assert shop.links.calls == asked

    await shop.webhook("a", "refunded", 330)
    assert await work(331) == 1
    assert await work(332) == 0

    assert (await events_of(shop, case_id))[-2:] == [
        "purchase.double_payment_found",
        "purchase.double_payment_returned",
    ]
    async with shop.sessions() as session:
        found, returned = (
            await session.scalars(
                select(RecoveryAuditEvent)
                .where(
                    RecoveryAuditEvent.recovery_case_id == case_id,
                    RecoveryAuditEvent.event_type.like("purchase.double_payment%"),
                )
                .order_by(RecoveryAuditEvent.sequence_number)
            )
        ).all()
        assert (
            await verify_persisted_recovery_audit_chain(session, recovery_case_id=case_id)
        ).valid
    assert found.event_data["first_payment_id"] == shop.payment_id("link")
    assert found.event_data["second_payment_id"] == shop.payment_id("a")
    assert found.event_data["returned_payment_ids"] == []
    assert returned.event_data["returned_payment_ids"] == [shop.payment_id("a")]
    assert await ledger(shop) == {"recovered": AMOUNT}


@pytest.mark.asyncio
async def test_joined_recoveries_are_counted_once(shop: Shop) -> None:
    first, second = await two_separate_recoveries(shop)
    await learn_shop_number(shop, "a", 5)
    await learn_shop_number(shop, "b", 5)
    await settle(shop, 6)
    withdrawn = first if (await shop.case(first)).link_withdrawal_reason else second
    kept = second if withdrawn == first else first
    await shop.guard(withdrawn, 6)
    assert await ledger(shop) == {"at_risk": AMOUNT}

    async with shop.sessions() as session:
        actions = {
            action.recovery_case_id: action
            for action in await session.scalars(
                select(RecoveryAction).where(
                    RecoveryAction.recovery_case_id.in_((first, second)),
                    RecoveryAction.action_type == "create_payment_link",
                )
            )
        }
    link = shop.links.links[str(actions[kept].provider_action_id)]
    link |= {
        "status": "paid",
        "amount_paid": AMOUNT,
        "payments": [{"payment_id": shop.payment_id("link"), "status": "captured"}],
    }
    assert await shop.reconcile(kept, actions[kept].id, 8) == "recovered"
    await shop.reconcile(withdrawn, actions[withdrawn].id, 9)

    assert await ledger(shop) == {"recovered": AMOUNT}


@pytest.mark.asyncio
async def test_dashboard_totals_equal_the_purchases_behind_them(shop: Shop) -> None:
    await shop.case_with_link()
    async with shop.sessions() as session:
        await session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
        summary = await load_recovery_dashboard_summary(session, currency="INR")
        rows = {
            entry: await list_ledger_purchases(session, currency="INR", entry=entry, limit=10_000)
            for entry in LedgerEntryType
        }

    totals = {entry: sum(row.amount_minor for row in found) for entry, found in rows.items()}
    assert summary.revenue_at_risk_minor == totals[LedgerEntryType.AT_RISK] > 0
    assert summary.verified_recovered_minor == totals[LedgerEntryType.RECOVERED]
    assert summary.duplicate_collection_prevented_minor == totals[LedgerEntryType.LINK_WITHDRAWN]
    assert summary.active_case_count == len(rows[LedgerEntryType.AT_RISK])


# --- Impossible states stop recovery. --------------------------------------------------


@pytest.mark.asyncio
async def test_database_refuses_two_open_recoveries_for_one_purchase(shop: Shop) -> None:
    first, second = await two_separate_recoveries(shop)
    with pytest.raises(IntegrityError):
        async with shop.sessions.begin() as session:
            await session.execute(
                update(RecoveryCase)
                .where(RecoveryCase.id == second)
                .values(purchase_id=(await shop.case(first)).purchase_id)
            )


@pytest.mark.asyncio
async def test_an_impossible_state_stops_recovery_for_that_shop(shop: Shop) -> None:
    case_id, action_id = await shop.case_with_link()
    async with shop.sessions.begin() as session:
        await session.execute(
            update(RecoveryAction)
            .where(RecoveryAction.id == action_id)
            .values(created_at=at(2), provider_action_status="created")
        )
    # As if someone closed the case by hand and left the link payable.
    await close_case(shop, case_id)

    for minute in (6, 7):
        found = await monitor_recovery_invariants(shop.sessions, checked_at=at(minute))
        mine = [v for v in found if v.account_id == shop.account_id]
        assert [(v.code, v.subject_id) for v in mine] == [("closed_case_has_open_link", case_id)]

    async with shop.sessions() as session:
        (active,) = (
            await session.scalars(
                select(RecoveryStop).where(RecoveryStop.account_id == shop.account_id)
            )
        ).all()
    assert active.activated_by == "invariant-monitor"
    assert "closed_case_has_open_link" in active.reason
    await shop.webhook("b", "failed", 8)
    opened = await shop.open_case("b", 9)
    assert opened.recovery_case is not None
    plan = await shop.replan(opened.recovery_case.id, 10)
    assert all(action.action_type != "create_payment_link" for action in plan.actions)


@pytest.mark.asyncio
async def test_personal_notes_are_never_stored_from_api_reads(shop: Shop) -> None:
    order = await FakeOrders(
        (), notes={"purchase_id": " P 1 ", "email": "a@example.com"}
    ).fetch_order(shop.order_id)
    assert order.notes == {"purchase_id": "P 1"}


@pytest.mark.asyncio
async def test_a_faulty_row_of_the_ledger_holds_back_no_other_and_hides_nothing(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = replace(
        shop,
        account_id=f"acc_other_{uuid4().hex}",
        order_id=f"order_{uuid4().hex}",
        links=FakePaymentLinks(),
    )
    try:
        cases = []
        for one in (shop, other):
            case_id, action_id = await one.case_with_link()
            one.links.pay(one.payment_id("link"))
            assert await one.reconcile(case_id, action_id, 5) == "recovered"
            await one.webhook("link", "refunded", 7, order_id=f"order_link_{one.order_id[-20:]}")
            cases.append(case_id)
        good = recovery_outcome_batch.persist_recovery_outcome_proof
        failed: list[UUID] = []

        async def fails_first(session: Any, *, proof: Any, **rest: Any) -> Any:
            if not failed or proof.recovery_case_id in failed:
                failed.append(proof.recovery_case_id)
                raise RuntimeError("this row cannot be written")
            return await good(session, proof=proof, **rest)

        monkeypatch.setattr(recovery_outcome_batch, "persist_recovery_outcome_proof", fails_first)
        result = await recovery_outcome_batch.run_recovery_outcome_batch(
            shop.sessions, provider=shop.links.provider, reference_time=at(8), batch_size=0
        )
        # The error is reported, and the row after it is written all the same.
        assert isinstance(result.ledger_error, ExceptionGroup)
        written = [
            (await events_of(shop, case_id)).count("outcome.recovery_refunded") for case_id in cases
        ]
        assert sorted(written) == [0, 1] and written[cases.index(failed[0])] == 0
    finally:
        await other.cleanup()
