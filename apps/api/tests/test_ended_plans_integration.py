"""A step that goes back takes its plan with it, and a yes about a message is bound to its facts.

One purchase gets one first message (invariant 28), also with two workers at once. A yes holds for
the facts the person saw, for a message as for a link (invariants 12 and 13). Whoever has to
decide sees what about, and is told in the same way as about a link.
"""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from sqlalchemy import func, select, text, update

from app.api.routes.recovery_approvals import build_approval_response
from app.db.models.recovery import RecoveryAction
from app.domain.recovery.original_order import PageAnswer
from app.integrations.razorpay.payment_link_notifications import (
    RazorpayPaymentLinkNotificationError,
)
from app.services.approval_notice_service import load_question
from app.services.exception_queue_service import ShadowAnswersInMemory, look_at_waiting_steps
from app.services.recovery_approval_service import RecoveryApprovalDecision, WithoutAYes
from app.services.recovery_compensation_service import RecoveryCompensationDisposition
from app.services.recovery_decision_service import make_decision
from tests.test_approval_enforcement_integration import alarms, events, worker
from tests.test_original_order_recovery_integration import World
from tests.test_original_order_recovery_integration import world as world
from tests.test_purchase_recovery_integration import AMOUNT, at
from tests.test_purchase_recovery_integration import shop as shop
from tests.test_recovery_reminder_integration import WorkerDied
from tests.test_recovery_reminder_integration import answer as customer_answers
from tests.test_safe_core_integration import UNCERTAIN, decide
from tests.test_unclear_failure_after_planning_integration import (
    CLEAR,
    DAY,
    EVERY_AMOUNT_IS_LARGE,
    LINK,
    ORIGINAL_ORDER,
    Recovery,
)
from tests.test_unclear_failure_after_planning_integration import by_link as by_link
from tests.test_unclear_failure_after_the_link_integration import NEXT_MORNING, LongLink
from tests.test_unclear_failure_after_the_link_integration import long_link as long_link

pytestmark = pytest.mark.asyncio

APPROVE = RecoveryApprovalDecision.APPROVE
WAITS = ("allowed", "scheduled", "approval_required")


async def link_after_a_return(recovery: LongLink) -> None:
    """The first plan went back, a person said yes to the second, and its link exists."""
    await recovery.plan_without_a_person()
    await recovery.fails_again("b", 2.5, UNCERTAIN)
    await recovery.worker(DAY + 5)
    await recovery.planner(DAY + 7)
    await recovery.answer(APPROVE, DAY + 8)
    await recovery.worker(DAY + 9)
    assert len(recovery.shop.links.links) == 1


async def two_plans_of_an_older_version(recovery: LongLink) -> None:
    """Rows from before this correction: both plans have a message that is allowed."""
    await link_after_a_return(recovery)
    async with recovery.shop.sessions.begin() as session:
        await session.execute(
            update(RecoveryAction)
            .where(
                RecoveryAction.recovery_case_id == await recovery.case_id(),
                RecoveryAction.action_type == "send_recovery_message",
            )
            .values(status="allowed", completed_at=None, last_error=None)
        )
    assert len(await waiting_messages(recovery)) == 2


async def waiting_messages(recovery: LongLink) -> list[RecoveryAction]:
    return [step for step in await recovery.message_steps() if step.status in WAITS]


# --- One first message. -------------------------------------------------------------------------


@pytest.mark.parametrize("workers", [1, 2, 2, 2, 2, 2, 4])
async def test_after_a_return_the_customer_gets_one_first_message(
    long_link: LongLink, workers: int
) -> None:
    await link_after_a_return(long_link)
    assert len(await waiting_messages(long_link)) == 1

    await asyncio.gather(*(long_link.messages(DAY + 10) for _ in range(workers)))

    assert len(long_link.razorpay.sent) == 1
    for minute in (DAY + 100, DAY + 260, NEXT_MORNING + 5, NEXT_MORNING + 60, NEXT_MORNING + 600):
        await long_link.every_worker(minute)
    # The one reminder, and nothing else.
    assert len(long_link.razorpay.sent) == 2


@pytest.mark.parametrize("workers", [2, 2, 2])
async def test_a_leftover_message_of_an_older_version_never_runs_beside_another(
    long_link: LongLink, workers: int
) -> None:
    await two_plans_of_an_older_version(long_link)

    await asyncio.gather(*(long_link.messages(DAY + 10) for _ in range(workers)))
    await long_link.messages(DAY + 11)

    assert len(long_link.razorpay.sent) == 1


async def test_a_leftover_message_does_not_keep_a_held_case_from_its_question(
    long_link: LongLink,
) -> None:
    """The hold ends one message. The other could never start, and hid that a plan is missing."""
    await two_plans_of_an_older_version(long_link)
    await long_link.fails_again("c", DAY + 9.5, UNCERTAIN)
    await long_link.messages(DAY + 10)
    assert await waiting_messages(long_link) == []

    for minute in range(DAY + 30, 3 * DAY, 60):
        await long_link.every_worker(minute)

    assert long_link.razorpay.sent == []
    await long_link.question()


async def test_a_lost_answer_about_the_message_is_not_repaired_with_a_second_one(
    long_link: LongLink,
) -> None:
    await link_after_a_return(long_link)
    long_link.razorpay.send_problem = RazorpayPaymentLinkNotificationError("lost", retryable=False)
    await long_link.razorpay.messages(DAY + 10)
    long_link.razorpay.send_problem = None

    for minute in (DAY + 11, DAY + 20, DAY + 300):
        await long_link.razorpay.messages(minute)

    assert len(long_link.razorpay.sent) == 1


async def test_a_worker_that_dies_while_sending_leaves_no_second_message(
    long_link: LongLink,
) -> None:
    await link_after_a_return(long_link)
    long_link.razorpay.send_problem = WorkerDied()
    with pytest.raises(WorkerDied):
        await long_link.razorpay.messages(DAY + 10)
    long_link.razorpay.send_problem = None

    for minute in (DAY + 10.5, DAY + 20, DAY + 300):
        await long_link.razorpay.messages(minute)

    assert len(long_link.razorpay.sent) == 1


async def test_a_yes_that_does_not_hold_ends_the_message_of_its_plan(long_link: LongLink) -> None:
    assert await long_link.planner(2, limit=EVERY_AMOUNT_IS_LARGE)
    await long_link.answer(APPROVE, 3)
    await long_link.fails_again("b", 4, CLEAR)

    await worker(long_link, 5, limit=EVERY_AMOUNT_IS_LARGE)
    await long_link.planner(10, limit=EVERY_AMOUNT_IS_LARGE)

    assert len(await waiting_messages(long_link)) == 1
    (event,) = await events(long_link, "approval.invalidated")
    assert len(event["cancelled_with_it"]) == 1


async def test_a_step_that_must_wait_ends_the_message_of_its_plan(long_link: LongLink) -> None:
    await long_link.plan_without_a_person()
    await long_link.fails_again("b", 2.5, UNCERTAIN)
    await long_link.worker(5)
    assert (await long_link.steps())[0].status == "blocked"

    assert await waiting_messages(long_link) == []


@pytest.mark.parametrize("workers", [1, 2, 2, 2])
async def test_after_a_return_the_shop_is_told_once_about_one_address(
    world: World, workers: int
) -> None:
    recovery = Recovery(world, ORIGINAL_ORDER)
    await recovery.plan_without_a_person()
    await recovery.fails_again("b", 2.5, UNCERTAIN)
    world.razorpay.payments["b"] = "failed"
    await recovery.worker(DAY + 5)
    await recovery.planner(DAY + 7)
    await recovery.answer(APPROVE, DAY + 8)
    await asyncio.gather(*(recovery.worker(DAY + 9) for _ in range(workers)))

    results = await asyncio.gather(*(world.deliver(DAY + 10) for _ in range(workers)))

    assert await recovery.ways_to_pay() == 1
    assert (sum(result.confirmed for result in results), len(world.server.messages)) == (1, 1)


async def test_a_message_of_a_returned_link_plan_is_not_sent_after_an_address(
    world: World,
) -> None:
    """The order can be used by the time of the second plan. Later a link follows after all."""
    recovery = LongLink(world, LINK)
    await recovery.plan_without_a_person()
    await recovery.fails_again("b", 2.5, UNCERTAIN)
    world.razorpay.payments["b"] = "failed"
    await recovery.worker(DAY + 5)
    recovery.route = ORIGINAL_ORDER
    await recovery.planner(DAY + 7)
    await recovery.answer(APPROVE, DAY + 8)
    await Recovery.worker(recovery, DAY + 9)
    assert (await world.deliver(DAY + 10)).confirmed == 1

    assert await waiting_messages(recovery) == []


# --- A yes about a message is bound to its facts. -----------------------------------------------


async def yes_to_the_message(recovery: LongLink) -> None:
    await recovery.link_exists()
    await recovery.fails_again("b", 4, UNCERTAIN)
    await recovery.every_worker(DAY + 12)
    await recovery.every_worker(DAY + 14)
    await recovery.question()
    await recovery.answer(APPROVE, DAY + 16)


async def another_clear_failure(recovery: LongLink) -> None:
    await recovery.fails_again("c", DAY + 17, CLEAR)


async def another_unclear_failure(recovery: LongLink) -> None:
    await recovery.fails_again("c", DAY + 17, UNCERTAIN)


async def a_refund(recovery: LongLink) -> None:
    async with recovery.shop.sessions.begin() as session:
        await session.execute(
            text(
                "UPDATE payment_attempts SET amount_refunded_minor = 1 "
                "WHERE provider_payment_id = :payment"
            ),
            {"payment": recovery.shop.payment_id("a")},
        )


Change = Callable[[LongLink], Awaitable[None]]
CHANGES: dict[str, Change] = {
    "another clear failure": another_clear_failure,
    "a refund": a_refund,
}


@pytest.mark.parametrize("change", CHANGES.values(), ids=CHANGES)
@pytest.mark.parametrize("late", [False, True], ids=["before it is prepared", "before it leaves"])
async def test_a_yes_to_a_message_ends_when_its_facts_change(
    long_link: LongLink, change: Change, late: bool
) -> None:
    await yes_to_the_message(long_link)
    if late:
        # Razorpay is asked between the two checks.
        long_link.razorpay.before_contact = lambda: change(long_link)
    else:
        await change(long_link)

    await long_link.razorpay.messages(DAY + 18)

    assert long_link.razorpay.sent == []
    (old,) = await long_link.approvals()
    assert old.status == "invalidated"
    assert old.invalidation_reason in {"facts_changed", "payment_evidence_changed"}
    await long_link.every_worker(DAY + 30)
    await long_link.every_worker(DAY + 32)
    assert long_link.razorpay.sent == []
    assert [item.status for item in await long_link.approvals()] == ["invalidated", "pending"]


async def test_a_yes_to_a_message_that_goes_back_is_not_left_open(long_link: LongLink) -> None:
    await yes_to_the_message(long_link)
    await another_unclear_failure(long_link)

    for minute in (DAY + 18, DAY + 40, 2 * DAY + 20, 2 * DAY + 30):
        await long_link.every_worker(minute)

    assert long_link.razorpay.sent == []
    assert [item.status for item in await long_link.approvals()] == ["invalidated", "pending"]


async def test_a_yes_to_a_message_expires(long_link: LongLink) -> None:
    await yes_to_the_message(long_link)

    await long_link.messages(2 * DAY + 20)

    assert long_link.razorpay.sent == []
    (old,) = await long_link.approvals()
    assert (old.status, old.invalidation_reason) == ("invalidated", "approval_expired")


async def test_a_yes_to_a_message_ends_when_the_customer_says_stop(long_link: LongLink) -> None:
    await yes_to_the_message(long_link)
    await customer_answers(
        long_link.shop, await long_link.case_id(), granted=False, minute=DAY + 17
    )

    for minute in (DAY + 18, DAY + 40):
        await long_link.every_worker(minute)

    assert long_link.razorpay.sent == []
    assert [item.status for item in await long_link.approvals()] == ["invalidated"]


# --- Who decides sees what about, and hears of it. ----------------------------------------------


async def test_a_question_about_a_message_reaches_the_person_like_one_about_a_link(
    long_link: LongLink,
) -> None:
    await long_link.link_exists()
    await long_link.fails_again("b", 4, UNCERTAIN)
    await long_link.every_worker(DAY + 12)
    async with long_link.shop.sessions() as session:
        draft = await make_decision(
            session, recovery_case_id=await long_link.case_id(), as_of=at(DAY + 13)
        )
    assert draft.decision.recovery_action == "send_recovery_message"
    assert draft.decision.required_approval == ("uncertain_failure",)
    await long_link.every_worker(DAY + 14)
    approval = await long_link.question()

    response = build_approval_response(approval)
    assert response.action_type == "send_recovery_message"
    assert response.without_a_yes is WithoutAYes.LINK_IS_WITHDRAWN
    assert (response.amount_minor, response.threshold_minor) == (AMOUNT, None)
    async with long_link.shop.sessions() as session:
        question = await load_question(session, approval_id=approval.id, now=at(DAY + 15))
        queue = await look_at_waiting_steps(
            session, store=ShadowAnswersInMemory(), now=at(DAY + 15), at_most=1_000
        )
    assert question is not None and question.can_be_answered(at(DAY + 15))
    assert (question.amount_minor, question.today_reasons) == (AMOUNT, ("uncertain_failure",))
    assert question.subject.action_type == "send_recovery_message"
    assert [answer.approval_id for answer in queue.answers].count(approval.id) == 1

    await long_link.answer(APPROVE, DAY + 16)
    async with long_link.shop.sessions() as session:
        draft = await make_decision(
            session, recovery_case_id=await long_link.case_id(), as_of=at(DAY + 17)
        )
    assert draft.decision.required_approval == ()


async def test_a_message_nobody_must_decide_about_is_not_in_the_queue(long_link: LongLink) -> None:
    await long_link.link_exists()
    (message,) = await waiting_messages(long_link)

    async with long_link.shop.sessions() as session:
        queue = await look_at_waiting_steps(
            session, store=ShadowAnswersInMemory(), now=at(4), at_most=1_000
        )

    assert message.id not in {answer.action_id for answer in queue.answers}


async def test_a_question_about_a_new_link_says_so(by_link: Recovery) -> None:
    assert await by_link.planner(2, limit=EVERY_AMOUNT_IS_LARGE)
    (approval,) = await by_link.approvals()

    response = build_approval_response(approval)

    assert response.action_type == "create_payment_link"
    assert response.without_a_yes is WithoutAYes.NOTHING_IS_ASKED


# --- An earlier address. ------------------------------------------------------------------------


@pytest.mark.parametrize("unclear", [True, False], ids=["unclear", "clear"])
async def test_a_message_after_an_earlier_address_does_not_get_stuck(
    world: World, unclear: bool
) -> None:
    """The shop told the customer about an address. It ended, a link followed, and a payment
    failed before its message left. The earlier contact must not hide the case from planning."""
    recovery = LongLink(world, ORIGINAL_ORDER)
    await recovery.plan_without_a_person()
    await Recovery.worker(recovery, 3)
    assert (await world.deliver(4)).confirmed == 1
    end = ((await world.address()).expires_at - at(0)).total_seconds() / 60
    await world.look(end + 1)
    recovery.route = LINK
    start = end + 300
    for turn in range(6):
        await recovery.planner(start + turn * 20)
        await recovery.worker(start + turn * 20 + 1)
    assert len(recovery.shop.links.links) == 1
    await recovery.fails_again("b", start + 121, UNCERTAIN if unclear else CLEAR)

    for turn in range(16):
        await recovery.every_worker(start + 126 + turn * 100)

    if unclear:
        assert recovery.razorpay.sent == []
        await recovery.question()
    else:
        assert len(recovery.razorpay.sent) >= 1
        assert await recovery.approvals() == []


# --- A hidden link beside an address. -----------------------------------------------------------


@pytest.mark.parametrize("exists", [True, False], ids=["it exists", "it never was"])
async def test_a_payment_on_the_address_looks_for_the_hidden_link(
    by_link: Recovery, exists: bool
) -> None:
    recovery, shop, world = by_link, by_link.shop, by_link.world
    await recovery.plan_without_a_person()
    shop.links.lose_next_create_answer = shop.links.search_is_blind = True
    await recovery.worker(3)
    await recovery.fails_again("b", 3.5, UNCERTAIN)
    for minute in (4, 10, 30, 90):
        await recovery.worker(minute)
    (step,) = await recovery.steps()
    await decide(shop, step.id, "confirm_no_link", DAY + 20)
    await recovery.worker(DAY + 21)
    # From here the original order can be used.
    recovery.route = ORIGINAL_ORDER
    await recovery.planner(DAY + 25)
    await recovery.answer(APPROVE, DAY + 26)
    await recovery.worker(DAY + 27)
    shop.links.search_is_blind = False
    if not exists:
        shop.links.links.clear()
    world.razorpay.payments["b"] = "failed"
    assert (await world.deliver(DAY + 28)).confirmed == 1
    assert (await world.open(DAY + 29)).answer is PageAnswer.OPEN
    await world.report("p", DAY + 30)
    await shop.webhook("p", "captured", DAY + 30)
    await world.settle(DAY + 31)
    case_id = await recovery.case_id()

    assert await shop.guard_finds(case_id, DAY + 32)
    guarded = await shop.guard(case_id, DAY + 32)

    # A link that nobody finds must have run out by now, so one look is enough.
    assert guarded is RecoveryCompensationDisposition.CANCELLED
    assert [link["status"] for link in shop.links.links.values()] == ["cancelled"] * int(exists)
    assert not await shop.guard_finds(case_id, DAY + 33)
    # The payment is credited in both cases, once.
    await world.settle(DAY + 34)
    await world.settle(DAY + 35)
    async with shop.sessions() as session:
        credits = await session.scalar(
            select(func.count())
            .select_from(text("recovery_credits"))
            .where(text("recovery_case_id = :case_id").bindparams(case_id=case_id))
        )
    assert credits == 1


# --- Everything at once. ------------------------------------------------------------------------


@pytest.mark.parametrize("round_", range(3))
async def test_message_workers_planner_and_person_at_once(long_link: LongLink, round_: int) -> None:
    await link_after_a_return(long_link)
    errors: list[str] = []

    async def go(work: Awaitable[Any]) -> None:
        try:
            await work
        except Exception as error:
            errors.append(f"{type(error).__name__}: {error}")

    for minute in (DAY + 10, DAY + 40, DAY + 90, NEXT_MORNING + 5):
        await asyncio.gather(
            go(long_link.messages(minute)),
            go(long_link.messages(minute)),
            go(long_link.worker(minute)),
            go(long_link.planner(minute)),
        )

    assert not [error for error in errors if "eadlock" in error], errors
    assert len(long_link.razorpay.sent) == 1
    assert await alarms(long_link, NEXT_MORNING + 10) == []
    assert {item.status for item in await long_link.approvals()} == {"approved"}
