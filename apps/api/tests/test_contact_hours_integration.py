"""Messages outside a shop's contact hours, with real services and PostgreSQL.

The story starts at 20:30 in India. The evening ends at minute 30 and the next morning begins at
minute 750. Nothing here reaches a real customer or Razorpay.
"""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import timedelta
from uuid import UUID

import pytest
from sqlalchemy import select, text, update

from app.db.models.recovery import RecoveryAction, RecoveryApproval
from app.domain.recovery import ContactHours, ContactHoursPolicy
from app.services.recovery_audit_store import verify_persisted_recovery_audit_chain
from app.services.recovery_decision_service import load_decisions, record_changed_cases
from tests.test_customer_message_integration import say
from tests.test_pre_contact_check_integration import (
    _operator_stops,
    _pays_with_a_notice,
    _ticking,
    history,
    message_of,
)
from tests.test_purchase_investigation_integration import start_upi_outage
from tests.test_purchase_recovery_integration import at, shop
from tests.test_recovery_reminder_integration import (
    MORNING,
    Razorpay,
    answer,
    disputes_the_payment,
    payment,
    razorpay,
)

__all__ = ["razorpay", "shop"]

NIGHT = 31
WAITS = ("waits_for_contact_hours", "outside_contact_hours")
Change = Callable[[Razorpay, UUID], Awaitable[None]]


@pytest.fixture
def night(razorpay: Razorpay) -> Razorpay:  # noqa: F811
    razorpay.hours = ContactHoursPolicy()
    return razorpay


async def waiting_for_morning(night: Razorpay) -> UUID:
    case_id = await night.link_is_ready()
    result = await night.messages(NIGHT)
    assert (result.postponed, night.sent, night.asked) == (1, [], [])
    return case_id


async def link_ends(razorpay: Razorpay, case_id: UUID, minute: float) -> None:  # noqa: F811
    async with razorpay.shop.sessions.begin() as session:
        await session.execute(
            update(RecoveryAction)
            .where(
                RecoveryAction.recovery_case_id == case_id,
                RecoveryAction.action_type == "create_payment_link",
            )
            .values(provider_action_expires_at=at(minute))
        )


@pytest.mark.asyncio
async def test_a_first_message_at_night_waits_for_the_morning(night: Razorpay) -> None:
    case_id = await waiting_for_morning(night)
    message, case = await message_of(night.shop, case_id), await night.shop.case(case_id)
    assert (message.status, message.execute_after) == ("scheduled", at(MORNING))
    assert (message.execution_attempt_count, message.delivery_started_at) == (0, None)
    assert (case.status, case.next_action_at) == ("ready", at(MORNING))

    # Nothing looks at it during the night, and it leaves once in the morning.
    assert (await night.messages(MORNING - 1)).discovered == 0
    assert (await night.messages(MORNING)).succeeded == 1
    assert (await night.messages(MORNING + 1)).discovered == 0
    assert len(night.sent) == 1
    assert await history(night.shop, case_id) == [
        WAITS,
        ("started", None),
        ("checked", None),
        ("succeeded", None),
    ]
    async with night.shop.sessions() as session:
        assert (
            await verify_persisted_recovery_audit_chain(session, recovery_case_id=case_id)
        ).valid


@pytest.mark.asyncio
async def test_a_message_in_the_evening_leaves_at_once(night: Razorpay) -> None:
    await night.link_is_ready()
    assert (await night.messages(29)).succeeded == 1


async def _says_stop(night: Razorpay, case_id: UUID) -> None:
    await answer(night.shop, case_id, granted=False, minute=100)


async def _writes_stop(night: Razorpay, case_id: UUID) -> None:
    await say(night.shop, "STOP", 100)


async def _says_it_is_paid(night: Razorpay, case_id: UUID) -> None:
    await say(night.shop, "I have already paid", 100)


async def _pays_without_a_notice(night: Razorpay, case_id: UUID) -> None:
    night.payments = (payment("silent", "captured"),)


async def _pays_late(night: Razorpay, case_id: UUID) -> None:
    await night.shop.webhook("a", "captured", 100)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    [
        _pays_with_a_notice,
        _pays_late,
        _pays_without_a_notice,
        _says_stop,
        _writes_stop,
        _says_it_is_paid,
        _operator_stops,
        disputes_the_payment,
    ],
)
async def test_what_happens_at_night_stops_the_message_of_the_morning(
    night: Razorpay, change: Change
) -> None:
    case_id = await waiting_for_morning(night)
    await change(night, case_id)
    await night.messages(MORNING)
    assert night.sent == []
    assert (await message_of(night.shop, case_id)).delivery_started_at is None


@pytest.mark.asyncio
async def test_an_outage_that_begins_at_night_stops_the_message(night: Razorpay) -> None:
    case_id = await waiting_for_morning(night)
    outage = await start_upi_outage(night.shop, MORNING - 5)
    try:
        await night.messages(MORNING)
    finally:
        async with night.shop.sessions.begin() as session:
            await session.execute(
                text("DELETE FROM revenue_incidents WHERE id = :id"), {"id": outage}
            )
    assert night.sent == []
    assert "incident_circuit_breaker" in (await message_of(night.shop, case_id)).policy_guardrails


@pytest.mark.asyncio
@pytest.mark.parametrize(("left", "waits"), [(120, True), (119, False)])
async def test_a_link_that_ends_too_early_goes_to_a_person_and_is_not_extended(
    night: Razorpay, left: float, waits: bool
) -> None:
    case_id = await night.link_is_ready()
    await link_ends(night, case_id, MORNING + left)
    result = await night.messages(NIGHT)
    message, case = await message_of(night.shop, case_id), await night.shop.case(case_id)
    if waits:
        assert (result.postponed, message.status, case.status) == (1, "scheduled", "ready")
    else:
        assert (result.permanent_failures, message.status, case.status) == (
            1,
            "failed",
            "escalated",
        )
        assert message.last_error == "Not sent: link_ends_before_contact_hours"
        assert (await night.messages(MORNING)).discovered == 0
    async with night.shop.sessions() as session:
        end = await session.scalar(
            select(RecoveryAction.provider_action_expires_at).where(
                RecoveryAction.recovery_case_id == case_id,
                RecoveryAction.action_type == "create_payment_link",
            )
        )
        approvals = (await session.scalars(select(RecoveryApproval))).all()
    assert end == at(MORNING + left)
    assert all(item.recovery_case_id != case_id for item in approvals)
    assert night.sent == []
    assert night.shop.links.calls.count("create") == 1


@pytest.mark.asyncio
async def test_a_link_that_ended_while_the_message_waited_is_not_sent(night: Razorpay) -> None:
    case_id = await waiting_for_morning(night)
    (link,) = night.shop.links.links.values()
    link["status"] = "expired"
    await night.messages(MORNING)
    assert (night.sent, (await night.shop.case(case_id)).status) == ([], "escalated")


@pytest.mark.asyncio
async def test_the_evening_can_end_while_razorpay_is_asked(night: Razorpay) -> None:
    case_id = await night.link_is_ready()
    await night.messages(29.99, clock=_ticking((29.99, 0), (29.99, 0), (30, 0)))
    message = await message_of(night.shop, case_id)
    assert (night.sent, message.status, message.execute_after) == ([], "scheduled", at(MORNING))
    assert message.execution_attempt_count == 0
    assert await history(night.shop, case_id) == [("started", None), WAITS]


@pytest.mark.asyncio
async def test_a_payment_found_just_after_the_end_is_still_checked(night: Razorpay) -> None:
    """The hours must never hide what Razorpay said about a payment."""
    case_id = await night.link_is_ready()
    night.payments = (payment("silent", "captured"),)
    await night.messages(29.99, clock=_ticking((29.99, 0), (29.99, 0), (30, 0)))
    assert (await message_of(night.shop, case_id)).last_error == ("Not sent: payment_being_checked")


@pytest.mark.asyncio
async def test_a_retry_after_a_fault_waits_too_and_nights_do_not_count_as_faults(
    night: Razorpay,
) -> None:
    case_id = await night.link_is_ready()
    night.orders_fail = True
    await night.messages(28)  # Postponed for five minutes: into the night.
    assert (await message_of(night.shop, case_id)).execute_after == at(33)
    await night.messages(33)
    message = await message_of(night.shop, case_id)
    assert (message.execute_after, message.execution_attempt_count) == (at(MORNING), 0)
    await night.messages(MORNING)
    # The second fault, so ten minutes. The night did not lengthen the pause.
    assert (await message_of(night.shop, case_id)).execute_after == at(MORNING + 10)
    night.orders_fail = False
    assert (await night.messages(MORNING + 10)).succeeded == 1


@pytest.mark.asyncio
async def test_every_shop_has_its_own_hours(night: Razorpay) -> None:
    night.hours = ContactHoursPolicy(
        shops={
            night.shop.account_id: ContactHours("America/New_York"),
            "acc_somebody_else": ContactHours("Asia/Kolkata", 0, 1),
        }
    )
    case_id = await night.link_is_ready()  # 11:02 in New York.
    assert (await night.messages(NIGHT)).succeeded == 1
    # Six hours later it is 17:31 there and night in India. The reminder leaves.
    due = (await night.shop.case(case_id)).reminder_due_at
    assert due == at(NIGHT + 360)
    assert (await night.reminders(NIGHT + 360)).sent == 1

    # The entry of another shop changes nothing for this one.
    night.hours = ContactHoursPolicy(shops={"acc_x": ContactHours("Asia/Kolkata", 0, 24)})
    assert not night.hours.of(night.shop.account_id).is_open(at(NIGHT))


@pytest.mark.asyncio
async def test_a_reminder_follows_hours_that_changed_after_it_was_planned(
    night: Razorpay,
) -> None:
    await night.link_is_ready()
    await night.messages(3)
    night.hours = ContactHoursPolicy(ContactHours("Asia/Kolkata", 11, 21))
    result = await night.reminders(MORNING)
    assert (result.sent, result.postponed) == (0, 1)
    assert (await night.reminders(MORNING + 120)).sent == 1


@pytest.mark.asyncio
async def test_two_workers_in_the_morning_send_one_message(night: Razorpay) -> None:
    await waiting_for_morning(night)
    await asyncio.gather(*(night.messages(MORNING) for _ in range(4)))
    assert len(night.sent) == 1


@pytest.mark.asyncio
async def test_a_stop_and_a_payment_are_taken_in_at_night(night: Razorpay) -> None:
    case_id = await waiting_for_morning(night)
    await say(night.shop, "STOP", NIGHT + 5)
    case = await night.shop.case(case_id)
    assert not case.customer_contact_allowed
    await night.shop.webhook("b", "captured", NIGHT + 6)
    assert (await night.shop.purchase()).status == "paid"


@pytest.mark.asyncio
async def test_the_decision_says_that_the_message_waits_and_adds_no_second_one(
    night: Razorpay,
) -> None:
    case_id = await waiting_for_morning(night)

    async def look(minute: float) -> list[tuple[str, object, list[str]]]:
        await record_changed_cases(
            night.shop.sessions,
            reference_time=at(minute),
            batch_size=1_000,
            contact_hours=night.hours,
        )
        async with night.shop.sessions() as session:
            found = await load_decisions(
                session, recovery_case_id=case_id, viewed_at=at(minute), contact_hours=night.hours
            )
        return [(d.intervention, d.reconsider_at, d.reconsider_when) for d in found.decisions]

    newest, *earlier = await look(NIGHT + 1)
    assert newest == (
        "suggest_message",
        at(MORNING),
        ["any_new_payment_order_or_customer_evidence", "the_contact_hours_of_the_shop_begin"],
    )
    newest, *still = await look(MORNING + 1)
    assert (newest[0], newest[2], still) == (
        "suggest_message",
        ["any_new_payment_order_or_customer_evidence"],
        earlier,
    )
    assert newest[1] == at(MORNING + 1) + timedelta(minutes=15)
