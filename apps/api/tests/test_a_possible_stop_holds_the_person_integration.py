"""A message that may be a stop waits for a person. It holds contact for the same customer (T-154).

The same customer means: the same shop, the same fingerprint key, and a contact fingerprint that is
stored for both purchases or belongs to the person we are about to write to. Everything else holds
back only its own purchase, as before. Only a person releases it. The real services against
PostgreSQL; Razorpay and the shop are stand-ins.
"""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, func, select, update

from app.db.models.contact_permission import ContactPermission
from app.db.models.order_registration import OrderRegistration
from app.db.models.original_order import MerchantDelivery, ResumeSession
from app.db.models.recovery import RecoveryAction, RecoveryCase
from app.domain.guard.verdict import GuardReason, IntendedAction, Verdict
from app.domain.recovery.original_order import PageAnswer
from app.services.contact_permission_service import ContactKey
from app.services.customer_message_service import MessageFinding, resolve_customer_message
from app.services.recovery_action_batch import run_recovery_action_batch
from tests.test_a_payment_learns_its_shop_integration import allow_order, notes, second_order
from tests.test_collect_guard_integration import ask
from tests.test_customer_message_ai_integration import clean_queue, say, stored
from tests.test_original_order_recovery_integration import World, failed_payment_of
from tests.test_purchase_recovery_integration import Shop, at, run_intake, shop
from tests.test_recovery_reminder_integration import (
    MORNING,
    Razorpay,
    answer,
    razorpay,
    state,
)
from tests.test_two_shops_with_one_number_integration import answer as answer_without_shop
from tests.test_two_shops_with_one_number_integration import recover
from tests.test_unread_message_waits_integration import EACH_KIND

__all__ = ["clean_queue", "razorpay", "shop"]
pytestmark = pytest.mark.asyncio

NOT_UNDERSTOOD = EACH_KIND[0].text
PERHAPS_A_STOP = next(said.text for said in EACH_KIND if said.name == "perhaps_a_stop")
SAYS_PAID = next(said.text for said in EACH_KIND if said.name == "paid")
OTHER_PHONE = "+91 98111 22333"
# The one that the stand-in for Razorpay behind an address knows.
WORLD_PHONE = "+919999999999"


@asynccontextmanager
async def another_order(first: Shop, *, account_id: str | None = None) -> AsyncIterator[Shop]:
    other = Shop(
        first.sessions, account_id or first.account_id, f"order_{uuid4().hex}", first.links
    )
    try:
        yield other
    finally:
        if account_id is None:
            other.account_id = "the first shop cleans up the shared account"
        await other.cleanup()


async def unread(shop: Shop, words: str, minute: float) -> UUID:
    message_id = (await say(shop, words, minute)).message_id
    message = await stored(shop, message_id)
    assert message.review_reasons and not message.contact_stopped
    return message_id


async def read_by_a_person(
    shop: Shop, message_id: UUID, minute: float, finding: MessageFinding | None = None
) -> None:
    async with shop.sessions.begin() as session:
        await resolve_customer_message(
            session,
            message_id=message_id,
            operator_id="asha",
            reason="They only asked when the shop opens",
            resolved_at=at(minute),
            finding=finding,
        )


async def later(shop: Shop, second: Razorpay, minute: float) -> None:
    """The workers come by again. PostgreSQL stamps changes with the real clock, these tests have
    their own."""
    async with shop.sessions.begin() as session:
        await session.execute(
            update(RecoveryCase)
            .where(RecoveryCase.purchase_id == (await shop.purchase()).id)
            .values(updated_at=at(minute - 20))
        )
    await run_intake(shop, minute)
    await run_recovery_action_batch(
        shop.sessions, provider=shop.links.provider, reference_time=at(minute)
    )
    await second.messages(minute + 1)


async def last_message(shop: Shop) -> RecoveryAction:
    async with shop.sessions() as session:
        action = await session.scalar(
            select(RecoveryAction)
            .join(RecoveryCase, RecoveryCase.id == RecoveryAction.recovery_case_id)
            .where(
                RecoveryCase.purchase_id == (await shop.purchase()).id,
                RecoveryAction.action_type == "send_recovery_message",
            )
            .order_by(RecoveryAction.created_at.desc(), RecoveryAction.id)
            .limit(1)
        )
    assert action is not None
    return action


# --- The first message. ---------------------------------------------------------------------------


@pytest.mark.parametrize("words", [NOT_UNDERSTOOD, PERHAPS_A_STOP])
async def test_no_first_message_until_a_person_has_read_the_other_one(
    razorpay: Razorpay, words: str
) -> None:
    await razorpay.first_message()
    message_id = await unread(razorpay.shop, words, 10)
    async with another_order(razorpay.shop) as other:
        second = Razorpay(other)
        await second.link_is_ready()
        await second.messages(30)
        assert second.sent == []
        held = await last_message(other)
        assert (held.status, held.policy_guardrails) == ("blocked", ["customer_message_open"])
        assert held.delivery_started_at is None, "nobody was written to"

        # It looks again by itself, and does not ask Razorpay each time who the customer is.
        asked = len(second.asked)
        for minute in range(46, 200, 16):
            await later(other, second, minute)
        assert (second.sent, len(second.asked)) == ([], asked)

        await read_by_a_person(razorpay.shop, message_id, 210)
        for minute in (226, 242):
            await later(other, second, minute)
        assert len(second.sent) == 1


async def test_the_person_found_a_stop_so_nothing_leaves_at_all(razorpay: Razorpay) -> None:
    case_id = await razorpay.first_message()
    message_id = await unread(razorpay.shop, NOT_UNDERSTOOD, 10)
    async with another_order(razorpay.shop) as other:
        second = Razorpay(other)
        await second.link_is_ready()
        await second.messages(30)
        await answer(razorpay.shop, case_id, granted=False, minute=40)
        await read_by_a_person(razorpay.shop, message_id, 41)
        for minute in (60, 80, 100):
            await later(other, second, minute)
        assert second.sent == []


async def test_other_people_other_shops_and_other_messages_are_not_held(
    razorpay: Razorpay,
) -> None:
    await razorpay.first_message()
    await unread(razorpay.shop, NOT_UNDERSTOOD, 10)

    async def sent(phone: str | None = razorpay.phone, account_id: str | None = None) -> int:
        async with another_order(razorpay.shop, account_id=account_id) as other:
            second = Razorpay(other, phone=phone)
            await second.link_is_ready()
            await second.messages(30)
            return len(second.sent)

    assert await sent() == 0
    assert await sent(phone=OTHER_PHONE) == 1, "another customer of the shop"
    assert await sent(account_id=f"acc_{uuid4().hex}") == 1, "the same phone at another shop"


@pytest.mark.parametrize("words", [SAYS_PAID, "ok thanks"])
async def test_a_message_that_was_understood_and_is_no_stop_holds_nothing_new(
    razorpay: Razorpay, words: str
) -> None:
    await razorpay.first_message()
    await say(razorpay.shop, words, 10)
    async with another_order(razorpay.shop) as other:
        second = Razorpay(other)
        await second.link_is_ready()
        await second.messages(30)
        assert len(second.sent) == 1


async def test_a_customer_we_never_wrote_to_is_not_known(razorpay: Razorpay) -> None:
    """No fingerprint is stored for the purchase of the message. So only that one waits."""
    await razorpay.link_is_ready()
    await unread(razorpay.shop, NOT_UNDERSTOOD, 2.5)
    async with another_order(razorpay.shop) as other:
        second = Razorpay(other)
        await second.link_is_ready()
        await second.messages(30)
        assert len(second.sent) == 1
    await razorpay.messages(31)
    assert razorpay.sent == []


async def test_a_fingerprint_of_another_key_proves_nothing(razorpay: Razorpay) -> None:
    await razorpay.first_message()
    await unread(razorpay.shop, NOT_UNDERSTOOD, 10)
    async with another_order(razorpay.shop) as other:
        second = Razorpay(other)
        await second.link_is_ready()
        await second.messages(30, key=ContactKey(b"another secret of the same shop"))
        assert len(second.sent) == 1


async def test_a_person_we_only_meant_to_write_to_gets_no_yes_from_it(razorpay: Razorpay) -> None:
    """The held message keeps the fingerprint of the customer. An answer about that purchase
    still covers only people who were written to, or a yes there would undo a stop elsewhere."""
    await razorpay.first_message()
    await unread(razorpay.shop, NOT_UNDERSTOOD, 10)
    async with another_order(razorpay.shop) as other:
        second = Razorpay(other)
        case_id = await second.link_is_ready()
        await second.messages(30)
        held = await last_message(other)
        assert held.recipient_fingerprints
        await answer(other, case_id, granted=True, minute=40)
        async with other.sessions() as session:
            covered = await session.scalar(
                select(func.count())
                .select_from(ContactPermission)
                .where(ContactPermission.contact_fingerprint.in_(held.recipient_fingerprints))
            )
        assert covered == 0


# --- The reminder. --------------------------------------------------------------------------------


@pytest.mark.parametrize(("words", "held"), [(NOT_UNDERSTOOD, True), (SAYS_PAID, False)])
async def test_no_reminder_until_a_person_has_read_the_message(
    razorpay: Razorpay, words: str, held: bool
) -> None:
    async with another_order(razorpay.shop) as other:
        second = Razorpay(other)
        case_id = await second.first_message()
        await razorpay.first_message()
        message_id = await unread(razorpay.shop, words, 10)
        (link_id,) = set(second.sent)
        await second.reminders(MORNING)
        assert second.sent.count(link_id) == (1 if held else 2)
        if held:
            asked = len(second.asked)
            assert await state(other, case_id) == ("waiting", "rules_refused")
            await second.reminders(MORNING + 16)
            assert (second.sent.count(link_id), len(second.asked)) == (1, asked)
            await read_by_a_person(razorpay.shop, message_id, MORNING + 20)
            await second.reminders(MORNING + 40)
            assert second.sent.count(link_id) == 2


# --- The address on the original order. The shop writes to its customer when it hears of it. ------


def kinds(world: World) -> list[str]:
    return [message["type"] for message in world.server.messages]


@asynccontextmanager
async def world_of_another_order(first: Shop) -> AsyncIterator[World]:
    async with another_order(first) as other:
        try:
            world = await failed_payment_of(other)
            yield world
        finally:
            async with other.sessions.begin() as session:
                for table in (MerchantDelivery, ResumeSession, OrderRegistration):
                    await session.execute(delete(table).where(table.account_id == first.account_id))


Told = Callable[[World], Awaitable[None]]


@pytest.mark.parametrize(("words", "held"), [(NOT_UNDERSTOOD, True), (SAYS_PAID, False)])
async def test_the_first_word_about_an_address_waits_for_a_person(
    razorpay: Razorpay, words: str, held: bool
) -> None:
    """What ends the wait stands in ``test_a_harmless_message_ends_the_wait_integration.py``."""
    razorpay.phone = WORLD_PHONE
    await razorpay.first_message()
    await unread(razorpay.shop, words, 1.5)
    async with world_of_another_order(razorpay.shop) as world:
        await world.intake(2)
        await world.execute(3)
        await world.deliver(4)
        assert kinds(world) == ([] if held else ["recovery.intent"])
        if held:
            address = await world.address()
            assert address.state == "ready"
            assert (await world.shop.case(address.recovery_case_id)).status == "waiting"


async def test_an_address_of_somebody_we_wrote_to_waits_and_goes_on(razorpay: Razorpay) -> None:
    """The customer of this order is known from an earlier address. So nothing is ended."""
    razorpay.phone = WORLD_PHONE
    await razorpay.first_message()
    async with world_of_another_order(razorpay.shop) as world:
        await world.intake(2)
        await world.execute(3)
        assert (await world.deliver(4)).confirmed == 1
        message_id = await unread(razorpay.shop, NOT_UNDERSTOOD, 10)
        # The customer may still open what they have. That is their step and not our contact.
        assert (await world.open(11)).answer is PageAnswer.OPEN
        await world.look(70)
        for minute in (24 * 60 + 10, 24 * 60 + 40):
            await world.intake(minute)
            await world.execute(minute + 1)
            await world.deliver(minute + 2)
        assert kinds(world) == ["recovery.intent"]
        await read_by_a_person(razorpay.shop, message_id, 24 * 60 + 50)
        for minute in (24 * 60 + 60, 24 * 60 + 80):
            await world.intake(minute)
            await world.execute(minute + 1)
            await world.deliver(minute + 2)
        assert kinds(world).count("recovery.intent") == 2


# --- Another agent that asks the guard. -----------------------------------------------------------


@pytest.mark.parametrize("action", [IntendedAction.CHARGE, IntendedAction.SEND_REMINDER])
async def test_the_guard_waits_for_the_same_customer(
    razorpay: Razorpay, action: IntendedAction
) -> None:
    async def verdict(other: Shop, minute: float) -> tuple[Any, Any]:
        found = await ask(other, minute, action)
        return found.verdict, found.reason

    async with another_order(razorpay.shop) as known, another_order(razorpay.shop) as stranger:
        await Razorpay(known).first_message()
        await Razorpay(stranger, phone=OTHER_PHONE).first_message()
        await razorpay.first_message()
        before = await verdict(known, 9)
        assert before[1] is not GuardReason.MESSAGE_WAITS
        message_id = await unread(razorpay.shop, NOT_UNDERSTOOD, 10)
        assert await verdict(known, 11) == (Verdict.WAIT, GuardReason.MESSAGE_WAITS)
        assert await verdict(stranger, 11) == before
        await read_by_a_person(razorpay.shop, message_id, 12)
        assert await verdict(known, 13) == before


# --- Found by the independent read. ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_payment_without_a_shop_in_a_purchase_of_the_shop_is_held(
    razorpay: Razorpay,
) -> None:
    """Razorpay's answer left the failed payment unnamed. The event of another order of the same
    purchase named the shop."""
    shop, second = razorpay.shop, second_order(razorpay.shop)
    async with another_order(shop) as other:
        await Razorpay(other).first_message()
        await unread(other, NOT_UNDERSTOOD, 10)
        await answer_without_shop(shop, "a", "failed", minute=11)
        await allow_order(shop, shop.order_id)
        await answer_without_shop(shop, "b", "failed", order_id=second, minute=12)
        await shop.webhook("b", "failed", 13, order_id=second, extra=notes(shop))
        assert (await shop.attempt("a")).account_id is None
        for minute in (20, 40):
            await recover(razorpay, minute)
        assert razorpay.sent == []


@pytest.mark.asyncio
async def test_the_hold_has_no_gap_while_an_order_is_joined(razorpay: Razorpay) -> None:
    shop = razorpay.shop
    await razorpay.first_message()
    await unread(shop, NOT_UNDERSTOOD, 10)
    async with another_order(shop) as other:
        second = Razorpay(other)
        await second.link_is_ready()
        await shop.webhook("c", "failed", 20, extra=notes(shop))
        order = await shop.purchase()
        assert order.joined_into_id is not None and order.joined_at is None
        await second.messages(30)
        assert second.sent == []


@pytest.mark.asyncio
async def test_a_stop_covers_a_person_whose_message_was_held(razorpay: Razorpay) -> None:
    """A yes does not (see above). A no does: we know who it is."""
    shop = razorpay.shop
    await razorpay.first_message()
    message_id = await unread(shop, NOT_UNDERSTOOD, 10)
    async with another_order(shop) as other:
        second = Razorpay(other)
        await second.link_is_ready()
        await second.messages(30)
        said = await stored(other, (await say(other, "Please stop messaging me", 40)).message_id)
        assert said is not None and said.contact_stopped
        await read_by_a_person(shop, message_id, 50)
        await razorpay.reminders(MORNING)
        assert (len(razorpay.sent), second.sent) == (1, [])
