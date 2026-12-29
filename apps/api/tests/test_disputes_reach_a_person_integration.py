"""A dispute reaches a person at the next round of the planner, also when the case waits.

T-108. Nothing new is sent and no new link or address is made. A Payment Link that the customer has
already stays payable, and a payment on it still counts.
The real batches against PostgreSQL. Razorpay is a stand-in in memory.
"""

import asyncio
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import func, select, update

from app.db.models.original_order import RecoveryCredit, ResumeSession
from app.db.models.payment_lab import PaymentLabRun
from app.db.models.purchase import Purchase
from app.db.models.recovery import RecoveryAction, RecoveryAgentRun, RecoveryCase
from app.domain.recovery import ContactHoursPolicy, RecoveryChannel
from app.domain.recovery.original_order import PageAnswer
from app.services.contact_permission_service import record_shop_permission
from app.services.failed_payment_recovery_batch import discover_plannable_case_ids
from app.services.payment_lab_recovery_batch import run_payment_lab_recovery_batch
from app.services.recovery_action_batch import run_recovery_action_batch
from app.services.recovery_stop_service import activate_recovery_stop, release_recovery_stop
from tests.test_contact_hours_integration import night, waiting_for_morning
from tests.test_ended_and_held_recoveries_integration import send_messages
from tests.test_exceptions_and_endings_integration import dispute
from tests.test_original_order_recovery_integration import World, ready, world
from tests.test_outage_resumption_integration import BAD, Outages, rail
from tests.test_pre_contact_check_integration import message_of
from tests.test_purchase_recovery_integration import AMOUNT, Shop, at, run_intake, shop
from tests.test_recovery_reminder_integration import (
    MORNING,
    Razorpay,
    disputes_the_payment,
    razorpay,
)
from tests.test_safe_core_integration import ledger

__all__ = ["night", "rail", "razorpay", "ready", "shop", "world"]
UNSURE = {
    "error_code": "GATEWAY_ERROR",
    "error_reason": "payment_timed_out",
    "error_source": "bank",
}
DAY = 24 * 60


async def round_at(shop: Shop, minute: float) -> None:
    """One round of the planner. PostgreSQL stamps changes with the real clock, so set it back."""
    async with shop.sessions.begin() as session:
        await session.execute(
            update(RecoveryCase)
            .where(RecoveryCase.purchase_id.in_(purchases_of(shop)))
            .values(updated_at=at(minute - 2))
        )
    await run_intake(shop, minute)


def purchases_of(shop: Shop) -> Any:
    return select(Purchase.id).where(Purchase.provider_reference.contains(shop.order_id[-20:]))


async def case_id_of(shop: Shop, name: str = "a") -> UUID:
    attempt = await shop.attempt(name)
    async with shop.sessions() as session:
        found = await session.scalar(
            select(RecoveryCase.id).where(RecoveryCase.payment_attempt_id == attempt.id)
        )
    assert found is not None
    return found


async def plans_of(shop: Shop, case_id: UUID) -> int:
    async with shop.sessions() as session:
        return int(
            await session.scalar(
                select(func.count())
                .select_from(RecoveryAgentRun)
                .where(RecoveryAgentRun.recovery_case_id == case_id)
            )
            or 0
        )


async def stop(shop: Shop, minute: float) -> UUID:
    async with shop.sessions.begin() as session:
        found = await activate_recovery_stop(
            session,
            account_id=shop.account_id,
            reason="a test of the stop",
            activated_by="asha",
            activated_at=at(minute),
        )
        return found.id


async def asleep(shop: Shop, case_id: UUID, minute: float) -> None:
    """The case waits, and its next look lies behind this minute."""
    case = await shop.case(case_id)
    assert case.status == "waiting"
    assert case.next_action_at is not None and case.next_action_at > at(minute)


async def stays_with_a_person(shop: Shop, case_id: UUID, *minutes: float) -> None:
    """Later rounds of every worker ask the customer for nothing, also when the wait is over."""
    for minute in minutes:
        await round_at(shop, minute)
        await run_recovery_action_batch(
            shop.sessions, provider=shop.links.provider, reference_time=at(minute)
        )
        await send_messages(shop, minute)
        case = await shop.case(case_id)
        assert (case.status, case.next_action_at) == ("escalated", None)
        assert (case.recovery_attempt_count, case.last_customer_contact_at) == (0, None)
    assert shop.links.calls == []
    async with shop.sessions() as session:
        asked = await session.scalars(
            select(RecoveryAction.action_type).where(
                RecoveryAction.recovery_case_id == case_id,
                RecoveryAction.action_type.not_in(["wait", "escalate_human"]),
            )
        )
        assert list(asked) == []


# --- The four waits, and an emergency stop. -----------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("stopped", [False, True])
async def test_a_dispute_during_an_unclear_failure_wakes_the_case(
    shop: Shop,
    stopped: bool,
) -> None:
    await shop.webhook("a", "failed", 0, extra=UNSURE)
    await shop.allow_contact()
    await round_at(shop, 2)
    case_id = await case_id_of(shop)
    await asleep(shop, case_id, 9)
    if stopped:
        await stop(shop, 2.5)
    await dispute(shop)
    await round_at(shop, 4)
    assert (await shop.case(case_id)).status == "escalated"
    await stays_with_a_person(shop, case_id, 60, DAY + 5, 2 * DAY)


@pytest.mark.asyncio
async def test_a_dispute_under_an_emergency_stop_wakes_the_case(shop: Shop) -> None:
    await shop.webhook("a", "failed", 0)
    await shop.allow_contact()
    stop_id = await stop(shop, 1)
    await round_at(shop, 2)
    case_id = await case_id_of(shop)
    await asleep(shop, case_id, 5)
    await dispute(shop)
    await round_at(shop, 4)
    assert (await shop.case(case_id)).status == "escalated"
    async with shop.sessions.begin() as session:
        await release_recovery_stop(
            session, stop_id=stop_id, reason="over", released_by="asha", released_at=at(5)
        )
    await stays_with_a_person(shop, case_id, 6, 60, DAY)


@pytest.mark.asyncio
@pytest.mark.parametrize("due", [False, True])
async def test_a_dispute_during_a_running_outage_wakes_the_case(rail: Outages, due: bool) -> None:
    shop = rail.shop
    await shop.webhook("a", "failed", 0, extra={"method": rail.method})
    await shop.allow_contact()
    await rail.see(0, BAD)
    await round_at(shop, 7)
    case_id = await case_id_of(shop)
    await asleep(shop, case_id, 9)
    for window in (1, 2, 3, 4, 5):
        await rail.see(window, BAD)
    plans = await plans_of(shop, case_id)
    if due:
        # A running outage only moves the next look, without a new plan. That stays.
        await round_at(shop, 23)
        await asleep(shop, case_id, 25)
        assert await plans_of(shop, case_id) == plans
    await dispute(shop)
    assert await rail.paused(case_id, 39)
    # Due: the look comes by itself, and the outage must not move it once more.
    await round_at(shop, 39 if due else 25)
    assert (await shop.case(case_id)).status == "escalated"
    await stays_with_a_person(shop, case_id, 45, 90, DAY)


@pytest.mark.asyncio
async def test_a_dispute_does_not_wait_for_its_turn_after_an_outage(rail: Outages) -> None:
    """The outage really ends and the steps really run. Only the disputed case leaves the queue."""
    shop, names = rail.shop, [f"c{number}" for number in range(7)]
    for number, name in enumerate(names):
        await rail.fail(name, number / 10)
    for name in names:
        await allow(shop, name)
    await rail.see(0, BAD)
    await round_at(shop, 7)
    names_of = {await case_id_of(shop, name): name for name in names}
    for case_id in names_of:
        await asleep(shop, case_id, 10)
    incident_id = await rail.end()
    places = await rail.places(incident_id)
    assert [place.step for place in places] == [0, 0, 1, 1, 1, 1, 2]
    *others, disputed = [place.recovery_case_id for place in places]

    # The first round after the end puts everybody to sleep until their own turn.
    await round_at(shop, 23)
    assert (await shop.case(disputed)).next_action_at == at(36)
    assert (await shop.case(others[2])).next_action_at == at(26)
    assert (await shop.case(others[0])).status == "ready"

    await dispute(shop, names_of[disputed])
    await round_at(shop, 25)
    assert (await shop.case(disputed)).status == "escalated"
    # Nobody else was woken.
    assert (await shop.case(others[2])).next_action_at == at(26)

    for minute in (27, 37, 60):
        await round_at(shop, minute)
    assert [(await shop.case(case_id)).status for case_id in others] == ["ready"] * 6
    assert (await shop.case(disputed)).status == "escalated"


async def allow(shop: Shop, name: str) -> None:
    attempt = await shop.attempt(name)
    assert attempt.purchase_id is not None and attempt.provider_order_id is not None
    async with shop.sessions.begin() as session:
        await record_shop_permission(
            session,
            order_purchase_id=attempt.purchase_id,
            account_id=shop.account_id,
            order_id=attempt.provider_order_id,
            channels=(RecoveryChannel.SMS,),
            recorded_at=at(1),
        )


# --- The customer's address. --------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("reported", [False, True])
@pytest.mark.parametrize("first", ["planner", "look"])
async def test_a_dispute_ends_the_address_and_reaches_a_person_at_the_next_round(
    ready: World,
    reported: bool,
    first: str,
) -> None:
    await ready.open(5)
    if reported:
        await ready.report("b", 5.5)
    case_id = await ready.case_id()
    await dispute(ready.shop)
    if first == "planner":
        await ready.intake(7)
        assert (await ready.shop.case(case_id)).status == "escalated"
    await ready.look(7.5)
    address, case = await ready.address(), await ready.shop.case(case_id)
    assert (address.state, address.close_reason) == ("closed", "dispute")
    assert case.status == "escalated"
    page = await ready.open(8)
    assert page.answer is (PageAnswer.BEING_CONFIRMED if reported else PageAnswer.CLOSED)
    assert page.checkout is None
    for minute in (70, 300, DAY + 10):
        await ready.look(minute)
        await ready.intake(minute)
        await ready.execute(minute)
        assert (await ready.shop.case(case_id)).status == "escalated"
    assert (await ready.address()).id == address.id and ready.shop.links.calls == []
    # Once to the shop: the address. Nothing asks the customer again.
    await ready.result(DAY + 11)
    assert [item["type"] for item in ready.server.messages].count("recovery.intent") == 1


@pytest.mark.asyncio
async def test_a_dispute_after_the_address_closed_does_not_wait_for_the_report(
    ready: World,
) -> None:
    """The address is closed already, only the payment that the browser reported is not settled."""
    await ready.open(5)
    await ready.report("b", 5.5)
    async with ready.shop.sessions.begin() as session:
        address = await session.get_one(type(await ready.address()), (await ready.address()).id)
        address.state, address.close_reason, address.ended_at = "closed", "newer_order", at(6)
    case_id = await ready.case_id()
    await ready.intake(8)
    assert (await ready.shop.case(case_id)).status == "waiting"
    await dispute(ready.shop)
    await ready.intake(10)
    assert (await ready.shop.case(case_id)).status == "escalated"


@pytest.mark.asyncio
async def test_a_payment_at_the_address_is_credited_once_although_a_dispute_came(
    ready: World,
) -> None:
    """Money that arrived is settled as before. The dispute asks nobody to pay and hides nothing."""
    await ready.open(5)
    await ready.report("b", 5.5)
    case_id = await ready.case_id()
    await ready.shop.webhook("b", "captured", 6)
    await dispute(ready.shop, "b")
    await ready.intake(7)
    await ready.look(7.5)
    await ready.settle(8)
    case = await ready.shop.case(case_id)
    assert (case.status, case.close_reason) == ("recovered", "original_order_recovered")


@pytest.mark.asyncio
async def test_a_reported_payment_that_is_confirmed_later_is_still_credited_once(
    ready: World,
) -> None:
    await ready.open(5)
    await ready.report("b", 5.5)
    case_id = await ready.case_id()
    await dispute(ready.shop)
    await ready.look(6)
    assert (await ready.shop.case(case_id)).status == "escalated"
    await ready.shop.webhook("b", "captured", 7)
    await ready.settle(8)
    assert (await ready.shop.case(case_id)).status == "recovered"
    (credit,) = await ready.rows(RecoveryCredit)
    assert credit.provider_payment_id == ready.shop.payment_id("b")
    assert await ledger(ready.shop) == {"recovered": AMOUNT}


# --- Who else is woken, and who is not. ---------------------------------------------------------


@pytest.mark.asyncio
async def test_a_dispute_of_a_customer_without_permission_reaches_a_person(
    shop: Shop,
) -> None:
    await shop.webhook("a", "failed", 0)
    await round_at(shop, 2)
    case_id = await case_id_of(shop)
    case = await shop.case(case_id)
    assert (case.status, case.next_action_at) == ("waiting", None)
    await dispute(shop)
    await round_at(shop, 4)
    case = await shop.case(case_id)
    assert (case.status, case.customer_contact_allowed) == ("escalated", False)
    await stays_with_a_person(shop, case_id, 60, DAY + 5)


@pytest.mark.asyncio
async def test_a_wait_for_permission_that_is_over_does_not_hide_a_dispute(shop: Shop) -> None:
    """No round ran in between: the wait for a permission ended and the dispute came before that."""
    await shop.webhook("a", "failed", 0)
    await round_at(shop, 2)
    case_id = await case_id_of(shop)
    await dispute(shop)
    await round_at(shop, DAY + 5)
    case = await shop.case(case_id)
    assert (case.status, case.close_reason) == ("escalated", None)
    assert case.customer_contact_allowed is False
    await stays_with_a_person(shop, case_id, DAY + 60)


@pytest.mark.asyncio
async def test_a_dispute_about_another_purchase_does_not_keep_the_case_open(shop: Shop) -> None:
    await shop.webhook("a", "failed", 0)
    await shop.webhook("x", "failed", 0, order_id=f"order_x{shop.order_id[-20:]}")
    await round_at(shop, 2)
    case_id = await case_id_of(shop)
    await dispute(shop, "x")
    await round_at(shop, DAY + 5)
    case = await shop.case(case_id)
    assert (case.status, case.close_reason) == ("exhausted", "no_contact_permission")


@pytest.mark.asyncio
async def test_a_dispute_while_a_sent_link_is_open_reaches_a_person_and_the_link_stays_payable(
    shop: Shop,
) -> None:
    case_id, action_id = await shop.case_with_link()
    async with shop.sessions.begin() as session:
        # The first message has left. Nothing more is planned.
        case = await session.get_one(RecoveryCase, case_id)
        case.status, case.next_action_at = "waiting", None
        case.last_customer_contact_at, case.customer_contact_allowed = at(4), True
    await shop.allow_contact()
    await dispute(shop)
    await round_at(shop, 6)
    assert (await shop.case(case_id)).status == "escalated"
    assert await shop.reconcile(case_id, action_id, 7) == "payment_link_pending"
    await shop.webhook("link", "captured", 8, order_id=f"order_link_{shop.order_id[-20:]}")
    shop.links.pay(shop.payment_id("link"))
    assert await shop.reconcile(case_id, action_id, 9) == "recovered"


@pytest.mark.asyncio
async def test_a_dispute_wakes_a_case_of_the_payment_lab_too(shop: Shop) -> None:
    run_id = await shop.add_lab_run()
    await shop.webhook("a", "failed", 0, extra=UNSURE)

    async def lab_round(minute: float) -> None:
        async with shop.sessions.begin() as session:
            # PostgreSQL stamps changes with the real clock.
            (await session.get_one(PaymentLabRun, run_id)).updated_at = at(minute - 1.5)
        await run_payment_lab_recovery_batch(
            shop.sessions, reference_time=at(minute), provider=None, batch_size=100
        )

    await lab_round(2)
    case_id = await case_id_of(shop)
    await asleep(shop, case_id, 9)
    await lab_round(4)
    assert await plans_of(shop, case_id) == 1
    await dispute(shop)
    await lab_round(6)
    assert (await shop.case(case_id)).status == "escalated"
    await lab_round(DAY + 5)
    assert await plans_of(shop, case_id) == 2 and shop.links.calls == []


@pytest.mark.asyncio
async def test_a_busy_round_takes_the_dispute_first(rail: Outages) -> None:
    shop = rail.shop
    names = ["c0", "c1", "c2"]
    for name in names:
        await rail.fail(name, 0)
        await allow(shop, name)
    await stop(shop, 1)
    await round_at(shop, 2)
    cases = [await case_id_of(shop, name) for name in names]
    async with shop.sessions.begin() as session:
        for number, case_id in enumerate(cases):
            case = await session.get_one(RecoveryCase, case_id)
            case.updated_at = at(10 + number)
    await dispute(shop, "c2")
    async with shop.sessions() as session:
        found = await discover_plannable_case_ids(session, reference_time=at(30), batch_size=100)
    assert [case_id for case_id in found if case_id in cases] == [cases[2], cases[0], cases[1]]


@pytest.mark.asyncio
async def test_a_case_without_a_dispute_sleeps_on(shop: Shop) -> None:
    await shop.webhook("a", "failed", 0, extra=UNSURE)
    await shop.allow_contact()
    await round_at(shop, 2)
    case_id = await case_id_of(shop)
    before = await shop.case(case_id)
    await round_at(shop, 4)
    after = await shop.case(case_id)
    assert (after.next_action_at, after.version) == (before.next_action_at, before.version)
    assert await plans_of(shop, case_id) == 1


# --- A message that waits for the morning. ------------------------------------------------------


async def planned(night: Razorpay, minute: float) -> None:
    """A round of the planner, a minute or more after the last change of the case."""
    await round_at(night.shop, minute)


@pytest.mark.asyncio
async def test_a_dispute_at_night_does_not_wait_for_the_morning(night: Razorpay) -> None:
    case_id = await waiting_for_morning(night)
    await planned(night, 90)
    assert (await message_of(night.shop, case_id)).execute_after == at(MORNING)
    await disputes_the_payment(night, case_id)
    await planned(night, 101)
    await night.messages(102)
    message = await message_of(night.shop, case_id)
    assert (await night.shop.case(case_id)).status == "escalated"
    assert (message.status, message.delivery_started_at) == ("escalated", None)
    for minute in (MORNING, MORNING + 60):
        await planned(night, minute)
        await night.messages(minute)
    assert night.sent == []


@pytest.mark.asyncio
async def test_a_dispute_at_night_does_not_let_an_address_wait_for_the_morning(
    world: World,
) -> None:
    async def execute(minute: float) -> None:
        await run_recovery_action_batch(
            world.shop.sessions,
            provider=world.shop.links.provider,
            reference_time=at(minute),
            original_order=world.rules,
            contact_hours=ContactHoursPolicy(),
        )

    await world.intake(2)
    await execute(31)
    case_id = await case_id_of(world.shop)
    assert (await world.shop.case(case_id)).next_action_at == at(MORNING)
    await dispute(world.shop)
    await world.intake(40)
    await execute(41)
    assert (await world.shop.case(case_id)).status == "escalated"
    for minute in (MORNING, MORNING + 60):
        await world.intake(minute)
        await execute(minute)
        await world.deliver(minute + 1)
    assert await world.rows(ResumeSession) == [] and world.server.messages == []


@pytest.mark.asyncio
async def test_a_worker_that_holds_the_message_is_not_waited_for(night: Razorpay) -> None:
    case_id = await waiting_for_morning(night)
    await disputes_the_payment(night, case_id)
    action_id = (await message_of(night.shop, case_id)).id
    async with night.shop.sessions.begin() as worker:
        await worker.get_one(RecoveryAction, action_id, with_for_update=True)
        await asyncio.wait_for(planned(night, 101), 20)
    assert (await message_of(night.shop, case_id)).execute_after == at(MORNING)
    await planned(night, 103)
    assert (await message_of(night.shop, case_id)).execute_after == at(103)


@pytest.mark.asyncio
async def test_a_message_that_is_leaving_is_not_disturbed_by_a_dispute(night: Razorpay) -> None:
    """The dispute comes after the last check. The message has left then, once, and is recorded."""
    case_id = await waiting_for_morning(night)
    send = night.send_notification

    async def while_it_leaves(**sent: Any) -> Any:
        await disputes_the_payment(night, case_id)
        await asyncio.wait_for(planned(night, MORNING + 1), 20)
        assert (await message_of(night.shop, case_id)).status == "executing"
        return await send(**sent)

    night.send_notification = while_it_leaves  # type: ignore[method-assign]
    assert (await night.messages(MORNING)).succeeded == 1
    assert len(night.sent) == 1
    assert (await message_of(night.shop, case_id)).status == "succeeded"
    await planned(night, MORNING + 5)
    assert (await night.shop.case(case_id)).status == "escalated"
    await night.messages(MORNING + 6)
    assert len(night.sent) == 1
