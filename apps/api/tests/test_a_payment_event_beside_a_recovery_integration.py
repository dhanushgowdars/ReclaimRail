"""News about a payment comes in the same moment in which its recovery is worked on (T-180, b).

The news ends the plan of the recovery, so it needs the approval, the action and the case beside
the payment. It took the payment first, and everybody else takes it last, so PostgreSQL ended one of
them. Here the real services meet between the locks, each of them first once. Real PostgreSQL,
invented payments, no call to Razorpay.
"""

import asyncio
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from typing import Any, cast
from uuid import UUID

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models.original_order import RecoveryCredit
from app.db.models.payment import PaymentAttempt, PaymentStateTransition
from app.db.models.payment_truth import PaymentTruthSnapshotRecord
from app.db.models.recovery import RecoveryAction, RecoveryApproval
from app.integrations.razorpay.payment_links import RazorpayPaymentLink
from app.services.payment_truth_reconciliation import _reconcile_one
from app.services.recovery_action_executor import (
    RecoveryActionNotDueError,
    RecoveryActionNotExecutableError,
)
from app.services.recovery_approval_service import RecoveryApprovalConflictError
from app.services.recovery_audit_store import verify_persisted_recovery_audit_chain
from tests.test_a_join_beside_a_waiting_case_integration import order_to_be_joined
from tests.test_a_join_beside_the_ledger_worker_integration import (
    LOCKS_ACTION_OR_CASE,
    Meeting,
    join,
    nothing_is_left_open,
    stopping,
    until_blocked_by,
)
from tests.test_payment_check_schedule_integration import listed
from tests.test_purchase_recovery_integration import (
    FakeOrders,
    FakePaymentLinks,
    Shop,
    at,
    mark_orders_checked,
    shop,
)
from tests.test_safe_core_integration import approve, ledger, waiting_for_approval

__all__ = ["shop", "stopping"]
pytestmark = pytest.mark.asyncio
Sessions = async_sessionmaker[AsyncSession]
LOCKS_A_PAYMENT = re.compile(r"FROM payment_attempts\b.*\bFOR UPDATE", re.S)
LOCKS_A_CASE = re.compile(r"FROM recovery_cases\b.*\bFOR UPDATE", re.S)
LOCKS_AN_APPROVAL = re.compile(r"FROM recovery_approvals\b.*\bFOR UPDATE", re.S)
NEVER = re.compile(r"(?!)")


async def ask_razorpay(shop: Shop, name: str = "a", minute: float = 3) -> str:
    """The check of one payment. Razorpay says that it is paid."""
    attempt = await shop.attempt(name)
    async with shop.sessions() as session:
        return await _reconcile_one(
            session,
            attempt_id=attempt.id,
            provider=cast(Any, FakeOrders((listed(shop, name, "captured"),))),
            reference_time=at(minute),
        )


async def meet(
    shop: Shop, meeting: Meeting, holder: Awaitable[Any], waiter: Awaitable[Any]
) -> tuple[Any, Any]:
    """The first one holds a lock when the other one begins. Then both go on, to their ends."""
    one = asyncio.ensure_future(holder)
    await asyncio.wait_for(meeting.holds.wait(), 20)
    two = asyncio.ensure_future(waiter)
    try:
        await until_blocked_by(shop, meeting.pid, two)
    finally:
        meeting.go_on.set()
        done = await asyncio.wait_for(asyncio.gather(one, two, return_exceptions=True), 30)
    await nothing_is_left_open(shop)
    return done[0], done[1]


@dataclass(frozen=True)
class Stored:
    state: str
    transitions: int
    truths: list[int]
    payments: int
    credits: int
    links: int
    live_actions: list[str]


async def stored(shop: Shop, case_id: UUID, name: str = "a") -> Stored:
    attempt, case = await shop.attempt(name), await shop.case(case_id)
    async with shop.sessions() as session:
        chain = await verify_persisted_recovery_audit_chain(session, recovery_case_id=case_id)
        assert chain.valid
        actions = await session.scalars(
            select(RecoveryAction).where(RecoveryAction.recovery_case_id == case_id)
        )
        # A yes of a person never outlives the plan it was given for.
        open_yes = await session.scalar(
            select(func.count())
            .select_from(RecoveryApproval)
            .join(RecoveryAction, RecoveryAction.id == RecoveryApproval.recovery_action_id)
            .where(
                RecoveryApproval.recovery_case_id == case_id,
                RecoveryApproval.status.in_(("pending", "approved")),
                RecoveryAction.status == "cancelled",
            )
        )
        assert open_yes == 0
        of_payment = PaymentStateTransition.payment_attempt_id == attempt.id
        return Stored(
            state=attempt.current_state,
            transitions=await session.scalar(select(func.count()).where(of_payment)) or 0,
            truths=sorted(
                await session.scalars(
                    select(PaymentTruthSnapshotRecord.version).where(
                        PaymentTruthSnapshotRecord.payment_attempt_id == attempt.id
                    )
                )
            ),
            payments=await session.scalar(
                select(func.count()).where(
                    PaymentAttempt.provider_payment_id.contains(shop.order_id[-20:])
                )
            )
            or 0,
            credits=await session.scalar(
                select(func.count()).where(RecoveryCredit.purchase_id == case.purchase_id)
            )
            or 0,
            links=len(shop.links.links),
            live_actions=sorted(
                item.action_type
                for item in actions
                if item.status not in ("cancelled", "stopped", "blocked", "succeeded")
            ),
        )


class NoLinkYet(FakePaymentLinks):
    """Razorpay, which calls us back the moment it has made the link."""

    made: Callable[[], None]

    async def create_payment_link(self, request: Any) -> RazorpayPaymentLink:
        link = await super().create_payment_link(request)
        self.made()
        return link


OTHERS = ("a join", "a plan", "a link", "a link is made", "an approval")
MEETINGS = [
    *((other, news, "the other") for other in OTHERS for news in ("a signed event", "a question")),
    *((other, news, "the news") for other in OTHERS for news in ("a signed event", "an answer")),
    # The question holds only the payment, for a moment. The making of a link does not need it.
    *((other, "a question", "the news") for other in ("a join", "a plan", "a link")),
]


@pytest.mark.parametrize(("other", "news", "first"), MEETINGS)
async def test_news_and_a_recovery_never_end_each_other(
    shop: Shop,
    stopping: tuple[Meeting, Sessions],
    other: str,
    news: str,
    first: str,
) -> None:
    meeting, sessions = stopping
    order_id: UUID | None = None
    if other == "an approval":
        case_id, action_id = await waiting_for_approval(shop)
    else:
        case_id = await shop.failed_case()
        action_id = await shop.plan(case_id) if other != "a plan" else case_id
    if other == "a join":
        order_id = await order_to_be_joined(shop, 2.2)
    await mark_orders_checked(shop)
    stopped = replace(shop, sessions=sessions)

    async def tell(shop: Shop) -> object:
        if news == "a signed event":
            return await shop.webhook("a", "captured", 3)
        return await ask_razorpay(shop)

    async def work(shop: Shop) -> object:
        if other == "a join":
            assert order_id is not None
            return await join(shop.sessions, order_id)
        if other == "a plan":
            return await shop.replan(case_id, 3)
        if other == "an approval":
            return await approve(shop, action_id, 3)
        return await shop.send_link(action_id, 3)

    if first == "the other":
        meeting.at = LOCKS_AN_APPROVAL if other == "an approval" else LOCKS_ACTION_OR_CASE
    elif news == "an answer":
        # A case without a plan has no action that could be locked.
        meeting.at = LOCKS_A_CASE if other == "a plan" else LOCKS_ACTION_OR_CASE
    else:
        meeting.at = LOCKS_A_PAYMENT
    if other == "a link is made":
        # The link exists at Razorpay, and only its answer is not stored yet.
        links = NoLinkYet()
        stopped, shop = replace(stopped, links=links), replace(shop, links=links)
        if first == "the other":
            links.made = lambda: setattr(meeting, "at", LOCKS_ACTION_OR_CASE)
            meeting.at = NEVER
            worked, told = await meet(shop, meeting, work(stopped), tell(shop))
        else:
            answer = asyncio.Event()
            real = links.create_payment_link

            async def slow(request: Any) -> RazorpayPaymentLink:
                link = await real(request)
                answer.set()
                await asyncio.wait_for(meeting.holds.wait(), 20)
                return link

            links.made = lambda: None
            links.create_payment_link = slow  # type: ignore[method-assign]
            making = asyncio.ensure_future(work(shop))
            await asyncio.wait_for(answer.wait(), 20)
            told, worked = await meet(shop, meeting, tell(stopped), making)
    elif first == "the news":
        told, worked = await meet(shop, meeting, tell(stopped), work(shop))
    else:
        worked, told = await meet(shop, meeting, work(stopped), tell(shop))

    assert not isinstance(told, BaseException), told
    if isinstance(worked, BaseException):
        # The one who came second saw the success, or that Razorpay is being asked right now.
        assert first == "the news"
        assert isinstance(
            worked,
            RecoveryActionNotExecutableError
            | RecoveryActionNotDueError
            | RecoveryApprovalConflictError,
        ), worked

    after = await stored(shop, case_id)
    assert (after.state, after.transitions, after.truths) == ("captured", 2, [1, 2])
    assert (after.payments, after.credits) == (1, 0)
    assert len(after.live_actions) <= 1
    # A link leaves only if its step came first. After the news none does.
    came_first = other == "a link is made" or (other == "a link" and first == "the other")
    assert after.links == came_first
    if came_first:
        # The link is taken back by the guard, once, as after every late success.
        assert await shop.guard_finds(case_id, 5)
        await shop.guard(case_id, 5)
        assert shop.links.calls.count("cancel") == 1
        assert [link["status"] for link in shop.links.links.values()] == ["cancelled"]
    assert shop.links.calls.count("create") == came_first
    assert "recovered" not in await ledger(shop)

    # The same news again changes nothing.
    assert await ask_razorpay(shop, minute=8) in ("projected", "unchanged")
    again = await stored(shop, case_id)
    assert (again.state, again.payments, again.credits) == ("captured", 1, 0)
    assert again.links == came_first
    if other == "a link" and not came_first:
        with pytest.raises(RecoveryActionNotExecutableError):
            await shop.send_link(action_id, 9)
    assert len(shop.links.links) == came_first
