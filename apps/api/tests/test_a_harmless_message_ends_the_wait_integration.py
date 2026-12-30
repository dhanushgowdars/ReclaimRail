"""The word about an address waits while a message may be a stop, and goes on at most once (T-154).

Only a person who says that the message is harmless ends the wait. Everything else is asked again
at that moment: the payment, the yes of a person, a stop, a dispute, the hours and the end of the
address. The real services against PostgreSQL; Razorpay and the shop are stand-ins.
"""

import asyncio
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, update

from app.db.models.original_order import ResumeSession
from app.db.models.recovery import RecoveryApproval, RecoveryAuditEvent, RecoveryCase
from app.domain.recovery import ContactHours, ContactHoursPolicy
from app.domain.recovery.original_order import PageAnswer
from app.services.customer_message_service import MessageConflictError, MessageFinding
from app.services.recovery_action_batch import run_recovery_action_batch
from app.services.recovery_approval_service import (
    RecoveryApprovalDecision,
    decide_recovery_approval,
)
from tests.test_a_possible_stop_holds_the_person_integration import (
    NOT_UNDERSTOOD,
    PERHAPS_A_STOP,
    SAYS_PAID,
    WORLD_PHONE,
    kinds,
    read_by_a_person,
    unread,
    world_of_another_order,
)
from tests.test_customer_message_ai_integration import clean_queue, say
from tests.test_original_order_recovery_integration import World
from tests.test_purchase_recovery_integration import at, shop
from tests.test_recovery_reminder_integration import Razorpay, answer, razorpay

__all__ = ["clean_queue", "razorpay", "shop"]
pytestmark = pytest.mark.asyncio

HARMLESS = MessageFinding.HARMLESS
WAITS, GOES_ON, TO_A_PERSON = (
    "action.pay_address.waits_for_message",
    "action.pay_address.goes_on_after_message",
    "action.pay_address.does_not_go_on",
)


@pytest_asyncio.fixture
async def world(razorpay: Razorpay) -> AsyncIterator[World]:
    """An order of a customer to whom we wrote about another order. Its address is made at 3."""
    razorpay.phone = WORLD_PHONE
    await razorpay.first_message()
    async with world_of_another_order(razorpay.shop) as world:
        yield world


async def held(world: World, razorpay: Razorpay, words: str = NOT_UNDERSTOOD) -> UUID:
    """The message about the other order came first, so the word about this address waits."""
    message_id = await unread(razorpay.shop, words, 1.5)
    await world.intake(2)
    await world.execute(3)
    assert (await world.deliver(4)).held_back == 1
    assert kinds(world) == []
    return message_id


async def history(world: World) -> list[tuple[str, dict[str, Any]]]:
    async with world.shop.sessions() as session:
        events = await session.scalars(
            select(RecoveryAuditEvent)
            .where(
                RecoveryAuditEvent.recovery_case_id.in_(
                    select(ResumeSession.recovery_case_id).where(
                        ResumeSession.account_id == world.shop.account_id
                    )
                ),
                RecoveryAuditEvent.event_type.in_((WAITS, GOES_ON, TO_A_PERSON)),
            )
            .order_by(RecoveryAuditEvent.sequence_number)
        )
        return [(event.event_type, event.event_data) for event in events]


async def names(world: World) -> list[str]:
    return [name for name, _ in await history(world)]


async def given_to_a_person(world: World, reason: str) -> None:
    address = await world.address()
    assert (address.state, address.close_reason) == ("closed", "needs_person")
    case = await world.shop.case(address.recovery_case_id)
    assert (case.status, case.next_action_at) == ("escalated", None)
    event, data = (await history(world))[-1]
    assert (event, data["reason"]) == (TO_A_PERSON, reason)


# --- The way of a harmless message. ---------------------------------------------------------------


@pytest.mark.parametrize("words", [NOT_UNDERSTOOD, PERHAPS_A_STOP])
async def test_a_harmless_message_lets_the_word_leave_once(
    world: World, razorpay: Razorpay, words: str
) -> None:
    message_id = await held(world, razorpay, words)
    asked = world.razorpay.reads
    for minute in (6.5, 9, 12):
        assert (await world.deliver(minute)).held_back == 1
    assert (kinds(world), world.razorpay.reads) == ([], asked), "nobody asks Razorpay meanwhile"
    assert await names(world) == [WAITS], "one wait is one entry"

    await read_by_a_person(razorpay.shop, message_id, 13, HARMLESS)
    assert (await world.deliver(15)).confirmed == 1
    for minute in (18, 25, 40):
        await world.deliver(minute)
    assert kinds(world) == ["recovery.intent"]
    waits, goes_on = await history(world)
    assert waits[1]["message_ids"] == goes_on[1]["message_ids"] == [str(message_id)]
    assert goes_on[0] == GOES_ON
    # The end of the address stays what it was.
    assert (await world.address()).expires_at == at(63)
    assert (await world.open(20)).answer is PageAnswer.OPEN


async def test_a_message_about_this_purchase_follows_the_same_rule(
    world: World, razorpay: Razorpay
) -> None:
    await world.intake(2)
    await world.execute(3)
    message_id = await unread(world.shop, NOT_UNDERSTOOD, 3.5)
    await world.deliver(4)
    assert (kinds(world), await names(world)) == ([], [WAITS])
    await read_by_a_person(world.shop, message_id, 5, HARMLESS)
    assert (await world.deliver(7)).confirmed == 1


@pytest.mark.parametrize("looked", [True, False], ids=["the wait is on record", "read before"])
async def test_reading_alone_is_not_enough(world: World, razorpay: Razorpay, looked: bool) -> None:
    """The second way: the message came and was read between two looks of the worker. When the
    worker happens to look must not decide whether the customer hears from the shop."""
    if looked:
        message_id = await held(world, razorpay)
    else:
        message_id = await unread(razorpay.shop, NOT_UNDERSTOOD, 1.5)
        await world.intake(2)
        await world.execute(3)
    await read_by_a_person(razorpay.shop, message_id, 5)
    await world.deliver(7)
    await given_to_a_person(world, "message_not_found_harmless")
    for minute in (10, 80):
        await world.intake(minute)
        await world.execute(minute + 1)
        await world.deliver(minute + 2)
    assert kinds(world) == []


async def test_a_decision_is_made_once(world: World, razorpay: Razorpay) -> None:
    """Whoever only read it cannot turn that into a finding later, nor the other way round."""
    message_id = await held(world, razorpay)
    await read_by_a_person(razorpay.shop, message_id, 5)
    with pytest.raises(MessageConflictError):
        await read_by_a_person(razorpay.shop, message_id, 6, HARMLESS)
    await world.deliver(7)
    await given_to_a_person(world, "message_not_found_harmless")


async def test_only_a_message_that_may_be_a_stop_can_be_found_harmless(
    razorpay: Razorpay,
) -> None:
    """ "I have paid" is checked at Razorpay. Nobody ends that with this finding."""
    await razorpay.first_message()
    message_id = (await say(razorpay.shop, "I want a refund", 10)).message_id
    with pytest.raises(ValueError, match="may be a stop"):
        await read_by_a_person(razorpay.shop, message_id, 11, HARMLESS)


@pytest.mark.parametrize("people", [2, 6])
async def test_workers_at_the_same_moment_send_one_word(
    world: World, razorpay: Razorpay, people: int
) -> None:
    message_id = await held(world, razorpay)
    await read_by_a_person(razorpay.shop, message_id, 5, HARMLESS)
    results = await asyncio.gather(*(world.deliver(7) for _ in range(people)))
    assert sum(result.confirmed for result in results) == 1
    assert sum(result.failed for result in results) == 0
    assert kinds(world) == ["recovery.intent"]
    assert (await names(world)).count(GOES_ON) == 1


async def test_two_people_at_the_same_moment_decide_once(world: World, razorpay: Razorpay) -> None:
    message_id = await held(world, razorpay)
    answers = await asyncio.gather(
        *(read_by_a_person(razorpay.shop, message_id, 5, HARMLESS) for _ in range(4)),
        return_exceptions=True,
    )
    assert sum(isinstance(item, MessageConflictError) for item in answers) == 3
    await world.deliver(7)
    assert kinds(world) == ["recovery.intent"]


# --- What still speaks against it. ----------------------------------------------------------------


async def test_a_confirmed_stop_stays(world: World, razorpay: Razorpay) -> None:
    message_id = await held(world, razorpay)
    case_id = await world.case_id()
    await answer(world.shop, case_id, granted=False, minute=5)
    await read_by_a_person(razorpay.shop, message_id, 6, HARMLESS)
    await world.deliver(8)
    address = await world.address()
    assert (kinds(world), address.close_reason) == ([], "customer_stopped")


async def test_a_stop_about_the_other_order_stays_as_well(world: World, razorpay: Razorpay) -> None:
    message_id = await held(world, razorpay)
    said = await say(razorpay.shop, "Please stop messaging me", 5)
    assert said.message_id != message_id
    await read_by_a_person(razorpay.shop, message_id, 6, HARMLESS)
    await world.deliver(8)
    assert kinds(world) == []
    assert (await world.address()).state == "closed"


async def test_money_that_came_meanwhile_ends_it(world: World, razorpay: Razorpay) -> None:
    message_id = await held(world, razorpay)
    await world.shop.webhook("b", "captured", 5)
    await read_by_a_person(razorpay.shop, message_id, 6, HARMLESS)
    await world.deliver(8)
    await world.look(8)
    assert (await world.address()).close_reason == "purchase_paid"
    # The result may follow. No word that asks the customer to pay does.
    assert "recovery.intent" not in kinds(world)


@pytest.mark.parametrize("state", ["authorized", "captured"])
async def test_money_that_only_razorpay_knows_of_holds_it(
    world: World, razorpay: Razorpay, state: str
) -> None:
    message_id = await held(world, razorpay)
    world.razorpay.payments["b"] = state
    await read_by_a_person(razorpay.shop, message_id, 6, HARMLESS)
    assert (await world.deliver(8)).held_back == 1
    assert (kinds(world), await names(world)) == ([], [WAITS])


async def test_an_open_message_of_another_kind_still_holds_it(
    world: World, razorpay: Razorpay
) -> None:
    """The finding ends the wait for this message only."""
    message_id = await held(world, razorpay)
    await say(world.shop, SAYS_PAID, 5)
    await read_by_a_person(razorpay.shop, message_id, 6, HARMLESS)
    await world.deliver(8)
    assert kinds(world) == []


async def test_it_leaves_only_within_the_hours_of_the_shop(
    world: World, razorpay: Razorpay
) -> None:
    message_id = await held(world, razorpay)
    await read_by_a_person(razorpay.shop, message_id, 6, HARMLESS)
    # The day of these tests begins at 15:00 UTC, 20:30 in India. So the shop opens at minute 30.
    hours = ContactHoursPolicy(ContactHours("Asia/Kolkata", 21, 24))
    for minute in (8, 29.9):
        await world.deliver(minute, contact_hours=hours)
        assert (kinds(world), await names(world)) == ([], [WAITS])
    assert (await world.deliver(30, contact_hours=hours)).confirmed == 1


# --- Once. ----------------------------------------------------------------------------------------


async def test_a_second_message_after_it_went_on_goes_to_a_person(
    world: World, razorpay: Razorpay
) -> None:
    """The shop did not answer, so the same word would be repeated."""
    message_id = await held(world, razorpay)
    await read_by_a_person(razorpay.shop, message_id, 5, HARMLESS)
    world.server.mode = "silent"
    assert (await world.deliver(7)).repeated == 1
    second = await unread(razorpay.shop, NOT_UNDERSTOOD, 7.5)
    world.server.mode = "confirm"
    await world.deliver(9)
    await given_to_a_person(world, "went_on_once_before")
    await read_by_a_person(razorpay.shop, second, 10, HARMLESS)
    for minute in (12, 30):
        await world.deliver(minute)
    assert len(world.server.messages) == 1


async def test_a_word_that_did_not_arrive_is_repeated_as_the_same_word(
    world: World, razorpay: Razorpay
) -> None:
    message_id = await held(world, razorpay)
    await read_by_a_person(razorpay.shop, message_id, 5, HARMLESS)
    world.server.mode = "silent"
    assert (await world.deliver(7)).repeated == 1
    world.server.mode = "confirm"
    assert (await world.deliver(9)).confirmed == 1
    first, again = world.server.messages
    assert first == again
    assert await names(world) == [WAITS, GOES_ON]


@pytest.mark.parametrize(("minute", "leaves"), [(48, True), (48.1, False), (90, False)])
async def test_neither_the_end_of_the_address_nor_the_last_15_minutes_are_moved(
    world: World, razorpay: Razorpay, minute: float, leaves: bool
) -> None:
    message_id = await held(world, razorpay)
    await read_by_a_person(razorpay.shop, message_id, 46, HARMLESS)
    await world.deliver(minute)
    assert kinds(world) == (["recovery.intent"] if leaves else [])


async def test_a_new_address_after_the_wait_needs_the_finding_too(
    world: World, razorpay: Razorpay
) -> None:
    """The first address ended while nobody had read the message. The rules allow a new one, but
    the word about it is the same word that waited."""
    message_id = await held(world, razorpay)
    first = (await world.address()).id
    await world.look(64)
    for minute in (66, 80):
        await world.intake(minute)
        await world.execute(minute + 1)
        await world.deliver(minute + 2)
    assert (await world.address()).id == first, "no new address while the message is unread"
    await read_by_a_person(razorpay.shop, message_id, 90, HARMLESS)
    for minute in (110, 130):
        await world.intake(minute)
        await world.execute(minute + 1)
        await world.deliver(minute + 2)
    assert (await world.address()).id != first
    assert kinds(world) == ["recovery.intent"]
    assert await names(world) == [WAITS, GOES_ON]


# --- The yes of a person. -------------------------------------------------------------------------


async def held_with_a_yes(world: World, razorpay: Razorpay) -> UUID:
    message_id = await unread(razorpay.shop, NOT_UNDERSTOOD, 1.5)
    await world.intake(2, approval_threshold_minor=100)
    async with world.shop.sessions.begin() as session:
        approval = await session.scalar(
            select(RecoveryApproval)
            .join(RecoveryCase, RecoveryCase.id == RecoveryApproval.recovery_case_id)
            .where(RecoveryCase.payment_attempt_id == (await world.shop.attempt("a")).id)
        )
        assert approval is not None
        await decide_recovery_approval(
            session,
            approval_id=approval.id,
            expected_version=approval.version,
            decision=RecoveryApprovalDecision.APPROVE,
            reviewer_id="operator",
            reason="Checked at Razorpay",
            decided_at=at(2.5),
        )
    await run_recovery_action_batch(
        world.shop.sessions,
        provider=world.shop.links.provider,
        reference_time=at(3),
        original_order=world.rules,
        approval_threshold_minor=100,
    )
    await world.deliver(4)
    assert await names(world) == [WAITS]
    return message_id


async def change_approval(world: World, **values: Any) -> None:
    address = await world.address()
    async with world.shop.sessions.begin() as session:
        await session.execute(
            update(RecoveryApproval)
            .where(RecoveryApproval.recovery_action_id == address.recovery_action_id)
            .values(**values)
        )


async def test_a_yes_that_still_fits_lets_it_leave(world: World, razorpay: Razorpay) -> None:
    message_id = await held_with_a_yes(world, razorpay)
    await read_by_a_person(razorpay.shop, message_id, 5, HARMLESS)
    assert (await world.deliver(7)).confirmed == 1


async def test_a_yes_whose_time_is_over_does_not(world: World, razorpay: Razorpay) -> None:
    message_id = await held_with_a_yes(world, razorpay)
    await change_approval(world, expires_at=at(6))
    await read_by_a_person(razorpay.shop, message_id, 5, HARMLESS)
    await world.deliver(7)
    assert kinds(world) == []
    await given_to_a_person(world, "approval_not_valid")


async def test_a_yes_to_other_facts_does_not(world: World, razorpay: Razorpay) -> None:
    """Another payment try failed since the person said yes."""
    message_id = await held_with_a_yes(world, razorpay)
    await world.shop.webhook("b", "failed", 5)
    world.razorpay.payments["b"] = "failed"
    await read_by_a_person(razorpay.shop, message_id, 6, HARMLESS)
    await world.deliver(8)
    assert kinds(world) == []
    await given_to_a_person(world, "approval_not_valid")


async def test_a_yes_that_was_needed_and_is_missing_does_not(
    world: World, razorpay: Razorpay
) -> None:
    message_id = await held_with_a_yes(world, razorpay)
    address = await world.address()
    async with world.shop.sessions.begin() as session:
        await session.execute(
            delete(RecoveryApproval).where(
                RecoveryApproval.recovery_action_id == address.recovery_action_id
            )
        )
    await read_by_a_person(razorpay.shop, message_id, 5, HARMLESS)
    await world.deliver(7)
    assert kinds(world) == []
    await given_to_a_person(world, "approval_not_valid")
