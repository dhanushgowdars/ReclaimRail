"""An unclear failure after the link or the address exists needs a person before we ask again.

A message and a reminder ask for the same money as the link they carry. The rule is the same:
wait, then a person decides (invariant 30). A link may live longer than the wait: up to a week by
its setting, or because Razorpay told us about the failure a day late.

The real planner and workers against PostgreSQL. Razorpay and the shop are stand-ins in memory.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import select

from app.db.models.recovery import RecoveryAction, RecoveryAuditEvent, RecoveryCase
from app.domain.recovery.original_order import PageAnswer
from app.services.recovery_action_batch import run_recovery_action_batch
from app.services.recovery_approval_service import (
    RecoveryApprovalConflictError,
    RecoveryApprovalDecision,
    decide_recovery_approval,
)
from app.services.recovery_compensation_service import RecoveryCompensationDisposition
from tests.test_original_order_recovery_integration import World
from tests.test_original_order_recovery_integration import world as world
from tests.test_purchase_recovery_integration import AMOUNT, at
from tests.test_purchase_recovery_integration import shop as shop
from tests.test_recovery_reminder_integration import MORNING, Razorpay
from tests.test_safe_core_integration import UNCERTAIN, WEAK_EVIDENCE
from tests.test_unclear_failure_after_planning_integration import (
    CLEAR,
    DAY,
    LINK,
    UNCLEAR,
    Recovery,
)

pytestmark = pytest.mark.asyncio

APPROVE, REJECT = RecoveryApprovalDecision.APPROVE, RecoveryApprovalDecision.REJECT
# The first morning after the wait for a failure of the first evening.
NEXT_MORNING = MORNING + DAY


@dataclass
class LongLink(Recovery):
    """One purchase whose link lives for three days, with the workers that write to the customer."""

    razorpay: Razorpay = field(init=False)
    lifetime: timedelta = timedelta(days=3)

    def __post_init__(self) -> None:
        self.razorpay = Razorpay(self.shop)

    async def worker(self, minute: float) -> None:
        await run_recovery_action_batch(
            self.shop.sessions,
            provider=self.shop.links.provider,
            reference_time=at(minute),
            payment_link_lifetime=self.lifetime,
        )

    async def messages(self, minute: float) -> None:
        assert (await self.razorpay.messages(minute)).failures == ()

    async def every_worker(self, minute: float) -> None:
        await self.planner(minute)
        await self.worker(minute + 0.1)
        await self.messages(minute + 0.2)
        await self.razorpay.reminders(minute + 0.3)

    async def link_exists(self) -> None:
        await self.plan_without_a_person()
        await self.worker(3)
        assert len(self.shop.links.links) == 1

    async def case(self) -> RecoveryCase:
        return await self.shop.case(await self.case_id())

    async def message_steps(self) -> list[RecoveryAction]:
        async with self.shop.sessions() as session:
            return list(
                await session.scalars(
                    select(RecoveryAction)
                    .where(
                        RecoveryAction.recovery_case_id == await self.case_id(),
                        RecoveryAction.action_type == "send_recovery_message",
                    )
                    .order_by(RecoveryAction.created_at)
                )
            )

    async def events(self) -> list[str]:
        async with self.shop.sessions() as session:
            return list(
                await session.scalars(
                    select(RecoveryAuditEvent.event_type).where(
                        RecoveryAuditEvent.recovery_case_id == await self.case_id()
                    )
                )
            )


@pytest.fixture
def long_link(world: World) -> LongLink:
    return LongLink(world, LINK)


# --- The first message. -------------------------------------------------------------------------


@pytest.mark.parametrize("extra", UNCLEAR.values(), ids=UNCLEAR)
@pytest.mark.parametrize("first_try", [5, DAY + 10], ids=["during the wait", "after the wait"])
async def test_the_first_message_waits_and_then_a_person_decides(
    long_link: LongLink, first_try: float, extra: Mapping[str, object]
) -> None:
    await long_link.link_exists()
    await long_link.fails_again("b", 4, extra)

    await long_link.messages(first_try)
    for minute in (DAY + 12, DAY + 20, NEXT_MORNING):
        await long_link.every_worker(minute)

    assert long_link.razorpay.sent == []
    question = await long_link.question()
    assert (question.amount_minor, question.threshold_minor) == (AMOUNT, None)
    assert len(await long_link.approvals()) == 1
    assert (await long_link.case()).status == "awaiting_approval"


async def test_a_yes_sends_the_message_once_and_asks_nothing_more(long_link: LongLink) -> None:
    await long_link.link_exists()
    await long_link.fails_again("b", 4, UNCERTAIN)
    await long_link.every_worker(DAY + 12)
    await long_link.every_worker(DAY + 14)
    await long_link.answer(APPROVE, DAY + 16)

    for minute in (DAY + 17, DAY + 20, DAY + 25, NEXT_MORNING + 5):
        await long_link.every_worker(minute)

    # The message and its one reminder, both about the link the person said yes to.
    (link_id,) = long_link.shop.links.links
    assert long_link.razorpay.sent == [link_id, link_id]
    assert [item.status for item in await long_link.approvals()] == ["approved"]
    assert long_link.shop.links.calls.count("create") == 1


@pytest.mark.parametrize("refused", [True, False], ids=["a no", "no answer"])
async def test_without_a_yes_the_open_link_is_withdrawn(long_link: LongLink, refused: bool) -> None:
    await long_link.link_exists()
    await long_link.fails_again("b", 4, UNCERTAIN)
    await long_link.every_worker(DAY + 12)
    await long_link.every_worker(DAY + 14)
    if refused:
        await long_link.answer(REJECT, DAY + 16)
        look_at = DAY + 17
    else:
        look_at = 2 * DAY + 20
        await long_link.worker(look_at)

    guarded = await long_link.shop.guard(await long_link.case_id(), look_at + 1)

    assert guarded is RecoveryCompensationDisposition.CANCELLED
    assert [link["status"] for link in long_link.shop.links.links.values()] == ["cancelled"]
    for minute in (look_at + 2, look_at + 20):
        await long_link.every_worker(minute)
    assert long_link.razorpay.sent == []
    assert (await long_link.case()).status == "cancelled"
    assert [item.status for item in await long_link.approvals()] == [
        "rejected" if refused else "expired"
    ]


async def test_clear_failures_after_the_link_need_nobody(long_link: LongLink) -> None:
    await long_link.link_exists()
    await long_link.fails_again("b", 4, CLEAR)

    await long_link.every_worker(DAY + 10)

    assert len(long_link.razorpay.sent) == 1
    assert await long_link.approvals() == []


async def test_a_yes_to_the_link_covers_its_messages(long_link: LongLink) -> None:
    """The person knew of the unclear failure when they allowed the link. One question is enough."""
    await long_link.plan_without_a_person()
    await long_link.fails_again("b", 2.5, UNCERTAIN)
    await long_link.every_worker(DAY + 5)
    await long_link.every_worker(DAY + 7)
    await long_link.answer(APPROVE, DAY + 8)

    for minute in (DAY + 9, DAY + 12, NEXT_MORNING + 5):
        await long_link.every_worker(minute)

    assert len(long_link.razorpay.sent) == 2
    assert [item.status for item in await long_link.approvals()] == ["approved"]


async def test_a_yes_to_the_link_does_not_cover_a_later_unclear_failure(
    long_link: LongLink,
) -> None:
    await long_link.plan_without_a_person()
    await long_link.fails_again("b", 2.5, UNCERTAIN)
    await long_link.worker(5)
    await long_link.planner(DAY + 5)
    await long_link.answer(APPROVE, DAY + 6)
    await long_link.worker(DAY + 7)
    await long_link.fails_again("c", DAY + 8, UNCERTAIN)

    for minute in (DAY + 9, 2 * DAY + 10, 2 * DAY + 12):
        await long_link.every_worker(minute)

    assert long_link.razorpay.sent == []
    assert [item.status for item in await long_link.approvals()] == ["approved", "pending"]
    await long_link.question()


async def test_a_failure_we_hear_of_late_needs_a_person_with_the_usual_lifetime(
    world: World,
) -> None:
    """The bank gave up an hour before the link was made. Razorpay told us only afterwards."""
    recovery = LongLink(world, LINK, lifetime=timedelta(hours=24))
    await recovery.link_exists()
    await recovery.fails_again("b", -60, UNCERTAIN)

    await recovery.every_worker(DAY - 50)
    await recovery.every_worker(DAY - 48)

    assert recovery.razorpay.sent == []
    await recovery.question()


async def test_a_question_about_a_message_ends_with_the_payment_on_the_link(
    long_link: LongLink,
) -> None:
    """The customer may pay the open link while the person thinks. An answer changes nothing."""
    shop = long_link.shop
    await long_link.link_exists()
    await long_link.fails_again("b", 4, UNCERTAIN)
    await long_link.every_worker(DAY + 12)
    await long_link.every_worker(DAY + 14)
    question = await long_link.question()
    (link_step,) = await long_link.steps()
    shop.links.pay(shop.payment_id("paid"))
    assert await shop.reconcile(await long_link.case_id(), link_step.id, DAY + 15) == "recovered"

    for decision in (APPROVE, REJECT):
        try:
            async with shop.sessions.begin() as session:
                await decide_recovery_approval(
                    session,
                    approval_id=question.id,
                    decision=decision,
                    reviewer_id="reviewer-1",
                    reason="Looked at both payments",
                    expected_version=question.version,
                    decided_at=at(DAY + 16),
                )
        except RecoveryApprovalConflictError:
            assert decision is REJECT
        assert (await long_link.case()).status == "recovered"
    for minute in (DAY + 17, DAY + 30):
        await long_link.every_worker(minute)

    assert long_link.razorpay.sent == []
    assert (await long_link.case()).status == "recovered"
    assert [item.status for item in await long_link.approvals()] == ["invalidated"]


# --- The reminder. ------------------------------------------------------------------------------


@pytest.mark.parametrize("extra", WEAK_EVIDENCE.values(), ids=WEAK_EVIDENCE)
async def test_no_reminder_after_an_unclear_failure_nobody_decided_about(
    long_link: LongLink, extra: Mapping[str, object]
) -> None:
    await long_link.link_exists()
    await long_link.messages(3.5)
    assert len(long_link.razorpay.sent) == 1
    await long_link.fails_again("b", 4, extra)

    for minute in (MORNING, DAY + 10, NEXT_MORNING, NEXT_MORNING + 60):
        await long_link.every_worker(minute)

    assert len(long_link.razorpay.sent) == 1
    case = await long_link.case()
    assert (case.reminder_status, case.reminder_reason) == ("skipped", "unclear_payment_failure")
    assert "reminder.skipped" in await long_link.events()


async def test_a_clear_failure_does_not_stop_the_reminder(long_link: LongLink) -> None:
    await long_link.link_exists()
    await long_link.messages(3.5)
    await long_link.fails_again("b", 4, CLEAR)

    await long_link.every_worker(MORNING)

    assert len(long_link.razorpay.sent) == 2


# --- The address on the original order. ---------------------------------------------------------


async def test_an_open_address_closes_when_nobody_decided_about_a_late_failure(
    world: World,
) -> None:
    """An address lives for a day at most, so only a failure we hear of late can pass the wait."""
    world.rules = replace(world.rules, lifetime=timedelta(hours=24))
    await world.intake(2)
    await world.execute(3)
    assert (await world.deliver(4)).confirmed == 1
    assert (await world.open(5)).answer is PageAnswer.OPEN
    await world.shop.webhook("b", "failed", -60, extra=dict(UNCERTAIN))
    world.razorpay.payments["b"] = "failed"
    assert (await world.open(6)).answer is PageAnswer.WAIT

    page = await world.open(DAY - 50)

    assert page.answer is PageAnswer.CLOSED
    assert (await world.address()).close_reason == "needs_person"
    assert (await world.shop.case(await world.case_id())).status == "escalated"


async def test_the_shop_is_not_told_about_an_address_nobody_decided_about(world: World) -> None:
    world.rules = replace(world.rules, lifetime=timedelta(hours=24))
    await world.intake(2)
    await world.execute(3)
    await world.shop.webhook("b", "failed", -60, extra=dict(UNCERTAIN))
    world.razorpay.payments["b"] = "failed"

    await world.deliver(DAY - 50)

    assert world.server.messages == []
    assert (await world.shop.case(await world.case_id())).status == "escalated"


async def test_a_yes_to_the_address_keeps_it_open(world: World) -> None:
    recovery = Recovery(world, "the original order")
    await recovery.plan_without_a_person()
    await recovery.fails_again("b", 2.5, UNCERTAIN)
    world.razorpay.payments["b"] = "failed"
    await recovery.worker(5)
    await recovery.planner(DAY + 5)
    await recovery.answer(APPROVE, DAY + 6)
    await recovery.worker(DAY + 7)

    assert (await world.deliver(DAY + 8)).confirmed == 1
    page: Any = await world.open(DAY + 9)
    assert page.answer is PageAnswer.OPEN
