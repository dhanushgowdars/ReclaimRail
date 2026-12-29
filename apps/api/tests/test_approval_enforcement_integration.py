"""The need for a person at the moment of a request, on both routes, and nothing in circles.

``test_unclear_failure_after_planning_integration`` holds the main cases. Here are joined orders,
a failure in the middle of a request, tries after an error, the amount, and what is stored.
"""

from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from sqlalchemy import func, select

from app.db.models.recovery import (
    RecoveryAgentRun,
    RecoveryAuditEvent,
)
from app.integrations.razorpay.payment_links import (
    RazorpayPaymentLink,
    RazorpayPaymentLinkProviderError,
    RazorpayPaymentLinkRequest,
)
from app.services.purchase_service import attach_registered_order
from app.services.recovery_action_batch import run_recovery_action_batch
from app.services.recovery_approval_service import RecoveryApprovalDecision
from app.services.recovery_compensation_service import RecoveryCompensationDisposition
from app.services.recovery_invariant_monitor import find_invariant_violations
from tests.test_original_order_recovery_integration import world as world
from tests.test_purchase_recovery_integration import AMOUNT, at
from tests.test_purchase_recovery_integration import shop as shop
from tests.test_recovery_reminder_integration import Razorpay
from tests.test_safe_core_integration import (
    UNCERTAIN,
    decide,
    second_order,
    settle,
)
from tests.test_unclear_failure_after_planning_integration import (
    CLEAR,
    DAY,
    EVERY_AMOUNT_IS_LARGE,
    LINK,
    NO_LIMIT_REACHED,
    ORIGINAL_ORDER,
    Recovery,
)
from tests.test_unclear_failure_after_planning_integration import by_link as by_link
from tests.test_unclear_failure_after_planning_integration import recovery as recovery

pytestmark = pytest.mark.asyncio

APPROVE, REJECT = RecoveryApprovalDecision.APPROVE, RecoveryApprovalDecision.REJECT


async def worker(recovery: Recovery, minute: float, *, limit: int) -> None:
    await run_recovery_action_batch(
        recovery.shop.sessions,
        provider=recovery.shop.links.provider,
        reference_time=at(minute),
        original_order=recovery.world.rules if recovery.route == ORIGINAL_ORDER else None,
        approval_threshold_minor=limit,
    )


async def events(recovery: Recovery, event_type: str) -> list[dict[str, Any]]:
    async with recovery.shop.sessions() as session:
        return list(
            await session.scalars(
                select(RecoveryAuditEvent.event_data)
                .where(
                    RecoveryAuditEvent.recovery_case_id == await recovery.case_id(),
                    RecoveryAuditEvent.event_type == event_type,
                )
                .order_by(RecoveryAuditEvent.sequence_number)
            )
        )


async def plans(recovery: Recovery) -> int:
    async with recovery.shop.sessions() as session:
        return int(
            await session.scalar(
                select(func.count())
                .select_from(RecoveryAgentRun)
                .where(RecoveryAgentRun.recovery_case_id == await recovery.case_id())
            )
            or 0
        )


async def alarms(recovery: Recovery, minute: float) -> list[str]:
    async with recovery.shop.sessions() as session:
        return [
            item.code
            for item in await find_invariant_violations(session, checked_at=at(minute))
            if item.account_id == recovery.shop.account_id
        ]


# --- What is stored. ----------------------------------------------------------------------------


async def test_a_returned_step_says_why_and_its_case_asks_one_person(recovery: Recovery) -> None:
    await recovery.plan_without_a_person()
    await recovery.fails_again("b", 2.5, UNCERTAIN)
    await recovery.worker(DAY + 10)

    (step,) = await recovery.steps()
    assert (step.status, step.completed_at) == ("cancelled", at(DAY + 10))
    assert (step.last_error, step.execute_after) == (
        "returned_for_approval: uncertain_failure",
        None,
    )
    (boundary,) = [
        check for check in step.policy_check_results if check["code"] == "human_approval_boundary"
    ]
    assert (boundary["result"], boundary["actual_value"]) == (
        "requires_review",
        "Required: uncertain_failure",
    )
    case = await recovery.shop.case(await recovery.case_id())
    assert (case.status, case.next_action_at) == ("waiting", at(DAY + 10))
    (event,) = await events(recovery, "action.returned_for_approval")
    # The message of the plan ends with its link. An address has no message step.
    assert len(event.pop("cancelled_with_it")) == int(recovery.route == LINK)
    assert event == {
        "action_type": step.action_type,
        "reasons": ["uncertain_failure"],
        "amount_minor": AMOUNT,
        "approval_threshold_minor": NO_LIMIT_REACHED,
        "uncertain_failure_until": at(DAY + 2.5).isoformat(),
        "earlier_requests": 0,
        "a_link_may_exist": False,
        "planned_again": True,
    }

    await recovery.nothing_may_leave_before_a_person_answers(DAY + 15)
    assert (await recovery.shop.case(case.id)).status == "awaiting_approval"


async def test_the_event_of_a_request_names_the_yes_it_rests_on(recovery: Recovery) -> None:
    await recovery.plan_without_a_person()
    await recovery.fails_again("b", 2.5, UNCERTAIN)
    await recovery.worker(5)
    await recovery.planner(DAY + 5)
    await recovery.answer(APPROVE, DAY + 6)
    await recovery.worker(DAY + 7)

    started = "payment_link.started" if recovery.route == LINK else "pay_address.made"
    (event,) = await events(recovery, f"action.{started}")
    (approval,) = await recovery.approvals()
    assert event["person_needed_for"] == ["uncertain_failure"]
    assert event["approval_id"] == str(approval.id)
    assert event["approval_threshold_minor"] == NO_LIMIT_REACHED
    assert await alarms(recovery, DAY + 60) == []


# --- The amount. --------------------------------------------------------------------------------


async def test_the_amount_is_judged_again_with_the_setting_of_the_moment(
    recovery: Recovery,
) -> None:
    """The shop lowered its limit after the plan. The step must not run by the old one."""
    await recovery.plan_without_a_person()

    await worker(recovery, 3, limit=EVERY_AMOUNT_IS_LARGE)

    assert await recovery.ways_to_pay() == 0
    await recovery.planner(10, limit=EVERY_AMOUNT_IS_LARGE)
    (question,) = await recovery.approvals()
    assert (question.status, question.request_reason) == ("pending", "amount_threshold")
    await recovery.answer(APPROVE, 11)
    await worker(recovery, 12, limit=EVERY_AMOUNT_IS_LARGE)
    assert await recovery.ways_to_pay() == 1
    assert len(await recovery.approvals()) == 1


async def test_two_sides_that_disagree_end_with_a_person_and_not_in_circles(
    recovery: Recovery,
) -> None:
    """The planner runs with another limit than the worker, for example during a new release."""
    await recovery.plan_without_a_person()

    for minute in range(10, 400, 10):
        await worker(recovery, minute, limit=EVERY_AMOUNT_IS_LARGE)
        await recovery.planner(minute + 5)

    assert await recovery.ways_to_pay() == 0
    assert (recovery.shop.links.calls, await plans(recovery)) == ([], 3)
    case = await recovery.shop.case(await recovery.case_id())
    assert (case.status, case.next_action_at) == ("escalated", None)
    returned = await events(recovery, "action.returned_for_approval")
    assert [event["planned_again"] for event in returned] == [True, True, False]


async def test_many_rounds_add_no_request_no_plan_and_no_question(recovery: Recovery) -> None:
    await recovery.plan_without_a_person()
    await recovery.fails_again("b", 2.5, UNCERTAIN)
    await recovery.worker(DAY + 10)
    await recovery.planner(DAY + 15)
    planned = await plans(recovery)

    for minute in range(DAY + 16, 2 * DAY + 10, 60):
        await recovery.worker(minute)
        await recovery.planner(minute + 1)

    await recovery.question()
    assert (len(await recovery.approvals()), await plans(recovery)) == (1, planned)
    assert (recovery.shop.links.calls, await recovery.ways_to_pay()) == ([], 0)


async def test_a_question_nobody_answers_ends_the_case_as_before(recovery: Recovery) -> None:
    await recovery.plan_without_a_person()
    await recovery.fails_again("b", 2.5, UNCERTAIN)
    await recovery.worker(DAY + 10)
    await recovery.planner(DAY + 15)

    for minute in (2 * DAY + 16, 2 * DAY + 20, 3 * DAY):
        await recovery.worker(minute)
        await recovery.planner(minute + 1)

    assert [item.status for item in await recovery.approvals()] == ["expired"]
    case = await recovery.shop.case(await recovery.case_id())
    assert (case.status, case.close_reason) == ("cancelled", "approval_expired_without_execution")
    assert await recovery.ways_to_pay() == 0


# --- Another order of the same purchase. --------------------------------------------------------


async def joined_after_the_plan(recovery: Recovery, extra: dict[str, object]) -> None:
    """The second payment failed on an order that nobody knew to belong to this purchase."""
    shop = recovery.shop
    await recovery.plan_without_a_person()
    await shop.webhook("b", "failed", 2.5, order_id=second_order(shop), extra=extra)
    first, second = await shop.attempt("a"), await shop.attempt("b")
    assert first.purchase_id != second.purchase_id
    # Now the shop reports both orders under one number of its own.
    async with shop.sessions.begin() as session:
        for order_id in (shop.order_id, second_order(shop)):
            _, problem = await attach_registered_order(
                session,
                provider="razorpay",
                order_id=order_id,
                account_id=shop.account_id,
                merchant_reference=f"P-{shop.order_id[-20:]}",
                amount_minor=AMOUNT,
                currency="INR",
                observed_at=at(5),
            )
            assert problem is None
    await settle(shop, 6)
    first, second = await shop.attempt("a"), await shop.attempt("b")
    assert first.purchase_id == second.purchase_id


async def test_an_unclear_failure_that_joins_the_purchase_needs_a_person(
    recovery: Recovery,
) -> None:
    await joined_after_the_plan(recovery, dict(UNCERTAIN))

    await recovery.worker(DAY + 10)

    assert await recovery.ways_to_pay() == 0
    await recovery.planner(DAY + 15)
    await recovery.worker(DAY + 16)
    await recovery.question()
    assert await recovery.ways_to_pay() == 0


async def test_a_clear_failure_that_joins_the_purchase_needs_nobody(by_link: Recovery) -> None:
    await joined_after_the_plan(by_link, dict(CLEAR))

    await by_link.worker(DAY + 10)

    assert (await by_link.ways_to_pay(), await by_link.approvals()) == (1, [])


# --- In the middle of a request, and after an error. --------------------------------------------


@pytest.mark.parametrize("answer_is_lost", [False, True], ids=["answered", "the answer is lost"])
async def test_a_failure_during_the_request_holds_the_message_and_not_the_link(
    by_link: Recovery, monkeypatch: pytest.MonkeyPatch, answer_is_lost: bool
) -> None:
    """The check was right when it was made, so the link stays. Nobody hears of it before the
    wait is over, and by then it has run out."""
    shop, razorpay = by_link.shop, Razorpay(by_link.shop)
    create = shop.links.create_payment_link

    async def fails_meanwhile(request: RazorpayPaymentLinkRequest) -> RazorpayPaymentLink:
        await by_link.fails_again("b", 3.1, UNCERTAIN)
        return await create(request)

    await by_link.plan_without_a_person()
    shop.links.lose_next_create_answer = answer_is_lost
    monkeypatch.setattr(shop.links, "create_payment_link", fails_meanwhile)
    await by_link.worker(3)
    for minute in (4, 8, 20):
        await by_link.worker(minute)
        await razorpay.messages(minute + 0.5)

    (step,) = await by_link.steps()
    assert step.status == "succeeded"
    assert (shop.links.calls.count("create"), len(shop.links.links)) == (1, 1)
    for minute in (60, 370, DAY - 10):
        await by_link.planner(minute)
        await razorpay.messages(minute + 1)
    assert razorpay.sent == []
    assert await alarms(by_link, DAY) == []


def refused(status: int | None) -> Callable[[object], Awaitable[None]]:
    async def call(_: object) -> None:
        raise RazorpayPaymentLinkProviderError("no", retryable=True, status_code=status)

    return call


@pytest.mark.parametrize("status", [None, 500, 503], ids=["timeout", "500", "503"])
async def test_after_a_server_error_a_person_is_asked_before_the_next_try(
    by_link: Recovery, monkeypatch: pytest.MonkeyPatch, status: int | None
) -> None:
    shop = by_link.shop
    await by_link.plan_without_a_person()
    with monkeypatch.context() as patch:
        patch.setattr(shop.links, "create_payment_link", refused(status))
        await by_link.worker(3)
    await by_link.fails_again("b", 3.5, UNCERTAIN)
    for minute in (4, 10, 30, 90):
        await by_link.worker(minute)
    (step,) = await by_link.steps()
    await decide(shop, step.id, "confirm_no_link", DAY + 20)

    for minute in (DAY + 21, DAY + 30, DAY + 40, DAY + 50):
        await by_link.worker(minute)
        await by_link.planner(minute + 2)

    await by_link.question()
    assert (shop.links.calls, await by_link.ways_to_pay()) == (["find"] * 3, 0)
    (event,) = await events(by_link, "action.returned_for_approval")
    assert (event["earlier_requests"], event["a_link_may_exist"]) == (1, True)


async def test_an_error_while_looking_first_is_no_way_around_the_person(
    by_link: Recovery, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The second try looks for a link before it makes one, and that look fails."""
    shop = by_link.shop
    await by_link.plan_without_a_person()
    with monkeypatch.context() as patch:
        patch.setattr(shop.links, "create_payment_link", refused(429))
        await by_link.worker(3)
    shop.links.search_fails = True
    await by_link.worker(20)
    shop.links.search_fails = False
    (step,) = await by_link.steps()
    assert (step.status, step.execution_attempt_count) == ("failed", 2)
    await by_link.fails_again("b", 21, UNCERTAIN)

    await by_link.worker(DAY + 30)

    assert await by_link.ways_to_pay() == 0
    await by_link.nothing_may_leave_before_a_person_answers(DAY + 35)


# --- A link that nobody can see. ----------------------------------------------------------------


async def a_hidden_link_and_a_question(recovery: Recovery) -> None:
    shop = recovery.shop
    await recovery.plan_without_a_person()
    shop.links.lose_next_create_answer = shop.links.search_is_blind = True
    await recovery.worker(3)
    await recovery.fails_again("b", 3.5, UNCERTAIN)
    for minute in (4, 10, 30, 90):
        await recovery.worker(minute)
    (step,) = await recovery.steps()
    await decide(shop, step.id, "confirm_no_link", DAY + 20)
    await recovery.worker(DAY + 21)
    await recovery.planner(DAY + 25)
    await recovery.question()
    assert [link["status"] for link in shop.links.links.values()] == ["created"]
    shop.links.search_is_blind = False


async def test_a_late_payment_still_finds_the_hidden_link_of_a_returned_step(
    by_link: Recovery,
) -> None:
    await a_hidden_link_and_a_question(by_link)

    await by_link.shop.webhook("b", "captured", DAY + 30)
    case_id = await by_link.case_id()
    assert await by_link.shop.guard_finds(case_id, DAY + 31)
    guarded = await by_link.shop.guard(case_id, DAY + 31)

    assert guarded is RecoveryCompensationDisposition.CANCELLED
    assert [link["status"] for link in by_link.shop.links.links.values()] == ["cancelled"]
    assert [item.status for item in await by_link.approvals()] == ["invalidated"]


@pytest.mark.parametrize("refuses", [True, False], ids=["a no", "no answer"])
async def test_without_a_yes_the_hidden_link_is_looked_for_and_withdrawn(
    by_link: Recovery, refuses: bool
) -> None:
    await a_hidden_link_and_a_question(by_link)
    minute = DAY + 30 if refuses else 2 * DAY + 30
    if refuses:
        await by_link.answer(REJECT, minute)
    else:
        await by_link.worker(minute)

    case_id = await by_link.case_id()
    assert await by_link.shop.guard_finds(case_id, minute + 1)
    guarded = await by_link.shop.guard(case_id, minute + 1)

    assert guarded is RecoveryCompensationDisposition.CANCELLED
    assert [link["status"] for link in by_link.shop.links.links.values()] == ["cancelled"]
    assert (await by_link.shop.case(case_id)).status == "cancelled"
    assert by_link.shop.links.calls.count("create") == 1


async def test_the_search_for_a_link_that_never_was_ends(by_link: Recovery) -> None:
    await a_hidden_link_and_a_question(by_link)
    by_link.shop.links.links.clear()
    await by_link.answer(REJECT, DAY + 30)
    case_id = await by_link.case_id()

    looks = 0
    for minute in range(DAY + 31, 4 * DAY, 10):
        if not await by_link.shop.guard_finds(case_id, minute):
            continue
        await by_link.shop.guard(case_id, minute)
        looks += 1

    assert 1 <= looks <= 4
    assert (await by_link.shop.case(case_id)).status == "cancelled"


async def test_only_the_newest_try_speaks_for_one_reference(by_link: Recovery) -> None:
    """After a yes the new step takes over the old reference. While its request may be on its way,
    the guard waits for it instead of trusting the old, given-up step."""
    shop = by_link.shop
    await a_hidden_link_and_a_question(by_link)
    await by_link.answer(APPROVE, DAY + 30)
    shop.links.links.clear()
    guarded: list[RecoveryCompensationDisposition] = []
    create = shop.links.create_payment_link

    async def paid_meanwhile(request: RazorpayPaymentLinkRequest) -> RazorpayPaymentLink:
        await shop.webhook("b", "captured", DAY + 31)
        guarded.append(await shop.guard(await by_link.case_id(), DAY + 31.1))
        return await create(request)

    shop.links.create_payment_link = paid_meanwhile  # type: ignore[method-assign]
    await by_link.worker(DAY + 31)

    assert guarded == [RecoveryCompensationDisposition.DEFERRED]
    last = await shop.guard(await by_link.case_id(), DAY + 40)
    assert last is RecoveryCompensationDisposition.CANCELLED
    assert [link["status"] for link in shop.links.links.values()] == ["cancelled"]
