"""Two orders are joined in the same moment in which a round looks at a waiting case (T-180).

Both need the case and its wait. The join takes the wait and then the case. The round took the
case and then waited for the wait, so PostgreSQL ended one of them. Here the real services meet
between the two locks, each of them first once. Real PostgreSQL, invented payments, no call to
Razorpay.
"""

import asyncio
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, nullcontext
from datetime import datetime
from uuid import UUID

import pytest
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models.incident import RevenueIncident
from app.db.models.payment import PaymentAttempt
from app.db.models.purchase import Purchase
from app.db.models.recovery import RecoveryAction, RecoveryApproval, RecoveryCase
from app.services.failed_payment_recovery_batch import (
    FailedPaymentRecoveryBatchResult,
    run_failed_payment_recovery_batch,
)
from app.services.purchase_service import attach_registered_order
from app.services.recovery_audit_store import verify_persisted_recovery_audit_chain
from tests.test_a_join_beside_the_ledger_worker_integration import (
    Meeting,
    join,
    nothing_is_left_open,
    stopping,
    until_blocked_by,
)
from tests.test_purchase_investigation_integration import UNCERTAIN, start_upi_outage
from tests.test_purchase_recovery_integration import AMOUNT, KEY, Shop, at, shop
from tests.test_recovery_decision_integration import counts, intake, my_case
from tests.test_safe_core_integration import ledger

__all__ = ["shop", "stopping"]
pytestmark = pytest.mark.asyncio
CLAIMS_A_CASE = re.compile(r"FROM recovery_cases\b.*\bFOR UPDATE SKIP LOCKED", re.S)


@asynccontextmanager
async def outage(shop: Shop) -> AsyncIterator[None]:
    """Payments by UPI fail for everybody, and go on failing during the whole test."""
    incident_id = await start_upi_outage(shop)
    async with shop.sessions.begin() as session:
        await session.execute(
            update(RevenueIncident)
            .where(RevenueIncident.id == incident_id)
            .values(last_detected_at=at(600), current_window_end=at(600))
        )
    try:
        yield
    finally:
        async with shop.sessions.begin() as session:
            await session.execute(delete(RevenueIncident).where(RevenueIncident.id == incident_id))


async def due_minute(shop: Shop, case_id: UUID) -> float:
    due = (await shop.case(case_id)).next_action_at
    assert due is not None
    return (due - at(0)).total_seconds() / 60 + 1


async def order_to_be_joined(shop: Shop, minute: float) -> UUID:
    """The shop says which purchase the order is for. The join itself has not run yet."""
    async with shop.sessions.begin() as session:
        order, problem = await attach_registered_order(
            session,
            provider="razorpay",
            order_id=shop.order_id,
            account_id=shop.account_id,
            merchant_reference="A-1042",
            amount_minor=AMOUNT,
            currency="INR",
            observed_at=at(minute),
        )
        assert problem is None
    assert (order.joined_into_id is not None, order.joined_at) == (True, None)
    return order.id


async def look_again(
    sessions: async_sessionmaker[AsyncSession], case_id: UUID, minute: float
) -> FailedPaymentRecoveryBatchResult:
    async with sessions.begin() as session:
        # PostgreSQL stamps changes with the real clock. These tests have their own.
        await session.execute(
            update(RecoveryCase).where(RecoveryCase.id == case_id).values(updated_at=at(minute - 2))
        )
    return await run_failed_payment_recovery_batch(
        sessions, reference_time=at(minute), batch_size=100, contact_key=KEY
    )


async def waits_of(shop: Shop, case_id: UUID) -> dict[UUID, datetime | None]:
    """Every action of the case with its time. Here they all only wait."""
    async with shop.sessions() as session:
        actions = list(
            await session.scalars(
                select(RecoveryAction).where(RecoveryAction.recovery_case_id == case_id)
            )
        )
    assert {(item.action_type, item.status) for item in actions} == {("wait", "scheduled")}
    return {item.id: item.execute_after for item in actions}


@pytest.mark.parametrize("reason", ["an outage", "an unclear failure"])
@pytest.mark.parametrize("first", ["the join", "the round"])
async def test_a_join_and_a_round_never_end_each_other(
    shop: Shop,
    stopping: tuple[Meeting, async_sessionmaker[AsyncSession]],
    reason: str,
    first: str,
) -> None:
    unclear = reason == "an unclear failure"
    async with nullcontext() if unclear else outage(shop):
        await shop.webhook("a", "failed", 0, extra=UNCERTAIN if unclear else {})
        await shop.allow_contact()
        await intake(shop, 2)
        case_id = await my_case(shop)
        order_id = await order_to_be_joined(shop, 3)
        if unclear:
            # The reason to wait is another one now. Planned once more, it stays the same.
            await intake(shop, await due_minute(shop, case_id))
        minute = await due_minute(shop, case_id)
        plans, waits = await counts(shop, case_id), await waits_of(shop, case_id)
        meeting, sessions = stopping
        if first == "the round":
            meeting.at = CLAIMS_A_CASE

        # The first one holds a lock when the other one begins, and then both go on.
        joins = join(sessions if first == "the join" else shop.sessions, order_id)
        looks = look_again(shop.sessions if first == "the join" else sessions, case_id, minute)
        one = asyncio.ensure_future(joins if first == "the join" else looks)
        await asyncio.wait_for(meeting.holds.wait(), 20)
        two = asyncio.ensure_future(looks if first == "the join" else joins)
        try:
            if first == "the round":
                await until_blocked_by(shop, meeting.pid, two)
            else:
                # The round does not wait for the join. Before T-180 it did, with the case in hand.
                await until_blocked_by(shop, meeting.pid, two, or_done=True)
        finally:
            meeting.go_on.set()
            done = await asyncio.wait_for(asyncio.gather(one, two, return_exceptions=True), 30)
        for ended in done:
            if isinstance(ended, BaseException):
                raise ended
        joined, looked = done if first == "the join" else reversed(done)

        # The join is complete. The round left the case alone and changed nothing in it.
        assert joined == ()
        assert isinstance(looked, FailedPaymentRecoveryBatchResult)
        assert case_id not in {*looked.planned_case_ids, *looked.failed_ids}
        await nothing_is_left_open(shop)
        assert (await counts(shop, case_id), await waits_of(shop, case_id)) == (plans, waits)
        async with shop.sessions() as session:
            order = await session.get_one(Purchase, order_id)
            left = select(func.count()).where(PaymentAttempt.purchase_id == order_id)
            assert await session.scalar(left) == 0
        case = await shop.case(case_id)
        assert (order.joined_at, case.purchase_id) == (at(41), order.joined_into_id)
        assert (case.status, case.link_withdrawal_reason) == ("waiting", None)

        # The next round finds the case still due and does what this one would have done.
        await look_again(shop.sessions, case_id, minute + 1)
        case, later = await shop.case(case_id), await waits_of(shop, case_id)
        assert case.status == "waiting"
        assert case.next_action_at == max(item for item in later.values() if item is not None)
        assert case.next_action_at > at(minute + 1)
        # With the outage the same wait goes on. The join was a reason of the other one, so that
        # case is planned once more.
        assert await counts(shop, case_id) == (plans[0] + unclear, plans[1] + unclear)
        assert set(waits) <= set(later)
        async with shop.sessions() as session:
            assert (
                await verify_persisted_recovery_audit_chain(session, recovery_case_id=case_id)
            ).valid
            asked = select(func.count()).where(RecoveryApproval.recovery_case_id == case_id)
            assert await session.scalar(asked) == 0
        assert (shop.links.calls, await ledger(shop)) == ([], {"at_risk": AMOUNT})
