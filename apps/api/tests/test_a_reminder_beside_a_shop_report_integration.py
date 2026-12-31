"""A reminder is written down in the same moment in which a report of the shop is looked at (T-180).

A look at a report takes every action of the case and then the case. The reminder took the case,
and its new row then needed the first message. So PostgreSQL ended one of them. Here the real
services meet between the two locks, each of them first once. Real PostgreSQL, invented payments,
no call to Razorpay, and no message leaves.
"""

import asyncio
import re
from dataclasses import replace
from uuid import uuid4

import pytest
from sqlalchemy import func, inspect, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models.recovery import RecoveryAction, RecoveryAuditEvent
from app.services.link_withdrawal import ENDED_BY_SHOP_REASON
from app.services.purchase_ending_effects import WithdrawResult, withdraw_reported_recoveries
from app.services.recovery_audit_store import verify_persisted_recovery_audit_chain
from app.services.recovery_reminder_service import RecoveryReminderBatchResult
from tests.test_a_join_beside_the_ledger_worker_integration import (
    Meeting,
    nothing_is_left_open,
    stopping,
    until_blocked_by,
)
from tests.test_ended_and_held_recoveries_integration import tell, with_open_link
from tests.test_order_registration_integration import Orders, orders
from tests.test_purchase_recovery_integration import AMOUNT, Shop, at, shop
from tests.test_recovery_reminder_integration import Razorpay, state
from tests.test_safe_core_integration import ledger

__all__ = ["orders", "shop", "stopping"]
pytestmark = pytest.mark.asyncio
# The reminder has judged everything and is about to write its row.
WRITES_THE_REMINDER = re.compile(r"SELECT max\(recovery_actions\.sequence_number\)")
SAME_AMOUNT = {"amount_minor": AMOUNT, "currency": "INR"}


@pytest.mark.parametrize("said", ["the same amount", "cancelled"])
@pytest.mark.parametrize("first", ["the reminder", "the report"])
async def test_a_reminder_and_a_report_never_end_each_other(
    shop: Shop,
    orders: Orders,
    stopping: tuple[Meeting, async_sessionmaker[AsyncSession]],
    first: str,
    said: str,
) -> None:
    case_id = await with_open_link(shop, orders)
    razorpay = Razorpay(shop)
    await razorpay.messages(4)
    assert (len(razorpay.sent), await state(shop, case_id)) == (1, ("waiting", None))
    due = (await shop.case(case_id)).reminder_due_at
    assert due is not None
    minute = (due - at(0)).total_seconds() / 60
    meeting, sessions = stopping

    async def report() -> None:
        if said == "cancelled":
            await tell(shop, "cancelled", minute)
        else:
            await tell(shop, "amount_changed", minute, **SAME_AMOUNT)

    if first == "the reminder":
        meeting.at = WRITES_THE_REMINDER
        reminder = asyncio.ensure_future(
            Razorpay(replace(shop, sessions=sessions), sent=razorpay.sent).reminders(minute)
        )
        await asyncio.wait_for(meeting.holds.wait(), 20)
        await report()
        look = asyncio.ensure_future(withdraw_reported_recoveries(shop.sessions, now=at(minute)))
        waits = look
    else:
        await report()
        look = asyncio.ensure_future(withdraw_reported_recoveries(sessions, now=at(minute)))
        await asyncio.wait_for(meeting.holds.wait(), 20)
        reminder = asyncio.ensure_future(razorpay.reminders(minute))
        waits = reminder
    try:
        await until_blocked_by(shop, meeting.pid, waits, or_done=True)
    finally:
        meeting.go_on.set()
        reminded, looked = await asyncio.wait_for(
            asyncio.gather(reminder, look, return_exceptions=True), 30
        )
    for ended in (reminded, looked):
        if isinstance(ended, BaseException):
            raise ended

    # A look counts an error instead of raising it.
    cancelled, reminder_left = said == "cancelled", first == "the reminder" or said != "cancelled"
    assert looked == WithdrawResult(looked_at=1, withdrawn=int(cancelled), failed=0)
    assert isinstance(reminded, RecoveryReminderBatchResult)
    assert (reminded.sent, reminded.failed_case_ids) == (int(reminder_left), [])
    await nothing_is_left_open(shop)

    # A second round of both sends nothing and withdraws nothing again.
    assert (await razorpay.reminders(minute + 1)).sent == 0
    again = await withdraw_reported_recoveries(shop.sessions, now=at(minute + 1))
    assert (again.withdrawn, again.failed) == (0, 0)
    (link_id,) = shop.links.links
    assert razorpay.sent == [link_id] * (1 + reminder_left)
    case = await shop.case(case_id)
    assert case.link_withdrawal_reason == (ENDED_BY_SHOP_REASON if cancelled else None)
    assert case.active_payment_link_id == link_id
    assert case.reminder_status == ("sent" if reminder_left else "skipped")
    async with shop.sessions() as session:
        reminders = await session.scalars(
            select(RecoveryAction.status).where(
                RecoveryAction.recovery_case_id == case_id,
                RecoveryAction.reminder_of_action_id.is_not(None),
            )
        )
        assert reminders.all() == ["succeeded"] * reminder_left
        told = select(func.count()).where(
            RecoveryAuditEvent.recovery_case_id == case_id,
            RecoveryAuditEvent.event_type == "recovery.purchase_ending.reported",
        )
        assert await session.scalar(told) == int(cancelled)
        assert (
            await verify_persisted_recovery_audit_chain(session, recovery_case_id=case_id)
        ).valid
    # What the shop ended is no money that could still come.
    assert await ledger(shop) == ({} if cancelled else {"at_risk": AMOUNT})


async def test_a_first_message_that_changed_meanwhile_is_left_to_the_next_round(
    shop: Shop, orders: Orders
) -> None:
    """The reminder has to know which message to lock before it holds anything."""
    case_id = await with_open_link(shop, orders)
    razorpay = Razorpay(shop)
    await razorpay.messages(4)
    due = (await shop.case(case_id)).reminder_due_at
    assert due is not None
    minute = (due - at(0)).total_seconds() / 60
    async with shop.sessions() as session:
        first = await session.scalar(
            select(RecoveryAction).where(
                RecoveryAction.recovery_case_id == case_id,
                RecoveryAction.action_type == "send_recovery_message",
            )
        )
        assert first is not None
    names = [item.key for item in inspect(RecoveryAction).column_attrs]
    changed = {"id": uuid4(), "sequence_number": 9, "idempotency_key": uuid4().hex}
    later = {name: getattr(first, name) for name in names} | changed | {"completed_at": at(5)}

    # With the old order the reminder would hold the case and wait for us, and we for the case.
    async with asyncio.timeout(30), shop.sessions() as holder:
        await holder.get_one(RecoveryAction, first.id, with_for_update=True)
        pid = await holder.scalar(select(func.pg_backend_pid()))
        assert pid is not None
        reminder = asyncio.ensure_future(razorpay.reminders(minute))
        await until_blocked_by(shop, pid, reminder)
        async with shop.sessions.begin() as session:
            session.add(RecoveryAction(**later))
        await holder.rollback()
        assert (await asyncio.wait_for(reminder, 20)).sent == 0
    assert (len(razorpay.sent), await state(shop, case_id)) == (1, ("waiting", None))

    # It looks again with the message that counts now. Two were sent, so there is no third one.
    looked = await razorpay.reminders(minute + 1)
    assert (looked.checked, looked.skipped, looked.failed_case_ids) == (1, 1, [])
    assert (len(razorpay.sent), await state(shop, case_id)) == (
        1,
        ("skipped", "contact_limit_reached"),
    )
