"""Does contact go on when nobody reads a message that the rules did not understand? (T-123)

The measure of missed stops said "after a day". **For the purchase that the message is about** it
does not: each way to the customer is walked with the real services and PostgreSQL, nine days later,
with a person who never came. Each has its control: the same steps without a message do reach the
customer. The last part looks at another purchase of the same person. Razorpay and the shop are
stand-ins.
"""

from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import select, text, update

from app.core.config import get_settings
from app.db.models.customer_message import CustomerMessage
from app.db.models.payment import PaymentAttempt
from app.db.models.payment_truth import PaymentTruthReconciliationState
from app.db.models.recovery import RecoveryAction, RecoveryCase
from app.domain.customer_messages.claims import ReviewReason
from app.domain.guard.verdict import GuardReason, IntendedAction, Verdict
from app.evaluation.missed_stops.hearing import Heard, heard_by_rules
from app.evaluation.missed_stops.pairs import Pair, load_pairs
from app.services.customer_message_limits import MessageLimits
from app.services.customer_message_service import (
    MessageLimitError,
    forget_expired_message_texts,
    move_pause_up,
    resolve_customer_message,
)
from app.workers.customer_message_worker import run_customer_message_pass
from tests.test_collect_guard_integration import ask
from tests.test_collect_guard_integration import ready as open_case_with_permission
from tests.test_customer_message_ai_integration import clean_queue, clock, say, stored
from tests.test_original_order_recovery_integration import World, failed_payment_of
from tests.test_purchase_recovery_integration import Shop, at, shop
from tests.test_recovery_reminder_integration import MORNING, Razorpay, razorpay, state
from tests.test_safe_core_integration import run_worker

__all__ = ["clean_queue", "razorpay", "shop"]

DAY = 24 * 60
NINE_DAYS = 9 * DAY

# The stops of the frozen pairs that the rules hold back only because they do not understand them.
NOT_UNDERSTOOD = [
    pair for pair in load_pairs() if heard_by_rules(pair.dangerous) is Heard.WAITS_NOT_UNDERSTOOD
]


@dataclass(frozen=True)
class Said:
    """A message, and the reason for which the product lets it wait."""

    name: str
    text: str
    reason: ReviewReason


def _first(language: str) -> Pair:
    return next(pair for pair in NOT_UNDERSTOOD if pair.language == language)


# One stop of each language and one message for each cause. The dearer ways are walked with these.
EACH_KIND = [
    *(
        Said(language, _first(language).dangerous, ReviewReason.NOT_UNDERSTOOD)
        for language in ("english", "hinglish", "hindi")
    ),
    Said("paid", "I have already paid", ReviewReason.SAYS_PAID),
    Said("dispute", "Send my money back by today evening", ReviewReason.DISPUTE),
    Said("contradiction", "I paid. I did not pay", ReviewReason.CONTRADICTS_ITSELF),
    Said(
        "perhaps_a_stop",
        "Agar kal tak theek nahi hua to message mat karna",
        ReviewReason.UNSURE_STOP,
    ),
    Said("over_the_limit", "thank you", ReviewReason.TOO_MANY_MESSAGES),
    # The rules find it only where the payment itself is unclear, and that stops contact as well.
    # So here the stored cause alone is put in.
    Said("against_the_evidence", "thank you", ReviewReason.EVIDENCE_CONFLICT),
]
each_kind = pytest.mark.parametrize("said", EACH_KIND, ids=lambda said: said.name)


async def tell(shop: Shop, said: Said, minute: float) -> UUID:
    limits = (
        MessageLimits(messages_per_purchase=0)
        if said.reason is ReviewReason.TOO_MANY_MESSAGES
        else None
    )
    message_id = (await say(shop, said.text, minute, limits=limits)).message_id
    if said.reason is ReviewReason.EVIDENCE_CONFLICT:
        async with shop.sessions.begin() as session:
            await session.execute(
                update(CustomerMessage)
                .where(CustomerMessage.id == message_id)
                .values(review_reasons=[said.reason.value], pause_state="waiting")
            )
    message = await stored(shop, message_id)
    assert said.reason.value in message.review_reasons and not message.contact_stopped
    return message_id


async def nobody_comes(shop: Shop, message_id: UUID, minute: float) -> None:
    """Both limits of the pause go by, and the real worker does all of its rounds."""
    message = await stored(shop, message_id)
    if message.pause_due_at is not None:
        assert await move_pause_up(shop.sessions, message_id=message_id, now=at(minute + DAY))
        assert await move_pause_up(shop.sessions, message_id=message_id, now=at(minute + 2 * DAY))
        assert (await stored(shop, message_id)).pause_state == "overdue"
    await run_customer_message_pass(
        shop.sessions, settings=get_settings(), outside=None, clock=clock(NINE_DAYS - 1)
    )
    assert (await stored(shop, message_id)).resolved_at is None


# --- A payment link: every one of the forty. ------------------------------------------------------


def test_forty_stops_of_the_frozen_pairs_are_not_understood() -> None:
    assert len(NOT_UNDERSTOOD) == 40
    assert {pair.language for pair in NOT_UNDERSTOOD} == {"english", "hinglish", "hindi"}


async def link_after_nine_days(shop: Shop, said: Said | None) -> bool:
    case_id = await shop.failed_case()
    await shop.allow_contact(1)
    action_id = await shop.plan(case_id)
    if said is not None:
        await nobody_comes(shop, await tell(shop, said, 3), 3)
    await run_worker(shop, NINE_DAYS)
    made = "create" in shop.links.calls
    if not made:
        assert "customer_message_open" in (await shop.action(action_id)).policy_guardrails
    return made


@pytest.mark.asyncio
async def test_without_a_message_a_link_is_made_after_nine_days(shop: Shop) -> None:
    assert await link_after_nine_days(shop, None)


@pytest.mark.asyncio
@pytest.mark.parametrize("pair", NOT_UNDERSTOOD, ids=lambda pair: pair.id)
async def test_no_link_is_made_for_this_purchase_while_its_stop_waits(
    shop: Shop, pair: Pair
) -> None:
    said = Said(pair.id, pair.dangerous, ReviewReason.NOT_UNDERSTOOD)
    assert not await link_after_nine_days(shop, said)


@pytest.mark.asyncio
@each_kind
async def test_no_link_is_made_whatever_the_message_waits_for(shop: Shop, said: Said) -> None:
    assert not await link_after_nine_days(shop, said)


@pytest.mark.asyncio
async def test_the_wait_outlives_the_text_of_the_message(shop: Shop) -> None:
    """After thirty days the words are deleted. What waits for a person still waits."""
    case_id = await shop.failed_case()
    await shop.allow_contact(1)
    await shop.plan(case_id)
    message_id = await tell(shop, EACH_KIND[0], 3)
    await nobody_comes(shop, message_id, 3)
    await forget_expired_message_texts(shop.sessions, now=at(40 * DAY), batch_size=10_000)
    assert (await stored(shop, message_id)).text is None
    await run_worker(shop, 40 * DAY)
    assert "create" not in shop.links.calls


# --- The first message with a link. ---------------------------------------------------------------


async def first_message_after_nine_days(razorpay: Razorpay, said: Said | None) -> int:
    case_id = await razorpay.link_is_ready()
    # A link that lives longer than the story, so that not its end keeps the message back.
    end = at(NINE_DAYS + DAY)
    (link,) = razorpay.shop.links.links.values()
    link["expire_by"] = int(end.timestamp())
    async with razorpay.shop.sessions.begin() as session:
        await session.execute(
            update(RecoveryAction)
            .where(
                RecoveryAction.recovery_case_id == case_id,
                RecoveryAction.action_type == "create_payment_link",
            )
            .values(provider_action_expires_at=end)
        )
    if said is not None:
        await nobody_comes(razorpay.shop, await tell(razorpay.shop, said, 2.5), 2.5)
    await razorpay.messages(NINE_DAYS)
    return len(razorpay.sent)


@pytest.mark.asyncio
async def test_without_a_message_the_first_one_leaves_after_nine_days(razorpay: Razorpay) -> None:
    assert await first_message_after_nine_days(razorpay, None) == 1


@pytest.mark.asyncio
@each_kind
async def test_no_first_message_leaves_while_a_message_waits(
    razorpay: Razorpay, said: Said
) -> None:
    assert await first_message_after_nine_days(razorpay, said) == 0
    async with razorpay.shop.sessions() as session:
        (action,) = await session.scalars(
            select(RecoveryAction)
            .join(PaymentAttempt, PaymentAttempt.purchase_id == (await razorpay.shop.purchase()).id)
            .join(RecoveryCase, RecoveryCase.payment_attempt_id == PaymentAttempt.id)
            .where(
                RecoveryAction.recovery_case_id == RecoveryCase.id,
                RecoveryAction.action_type == "send_recovery_message",
            )
        )
    assert "customer_message_open" in action.policy_guardrails


# --- The reminder. --------------------------------------------------------------------------------


async def reminder_after_nine_days(razorpay: Razorpay, said: Said | None) -> tuple[int, str | None]:
    case_id = await razorpay.first_message()
    if said is not None:
        await nobody_comes(razorpay.shop, await tell(razorpay.shop, said, 4), 4)
    for minute in (MORNING, MORNING + DAY, NINE_DAYS):
        await razorpay.reminders(minute)
    return len(razorpay.sent) - 1, (await state(razorpay.shop, case_id))[1]


@pytest.mark.asyncio
async def test_without_a_message_the_reminder_leaves(razorpay: Razorpay) -> None:
    assert await reminder_after_nine_days(razorpay, None) == (1, None)


@pytest.mark.asyncio
@each_kind
async def test_no_reminder_leaves_while_a_message_waits(razorpay: Razorpay, said: Said) -> None:
    sent, reason = await reminder_after_nine_days(razorpay, said)
    assert sent == 0 and reason is not None


# --- The address on the original order. The shop writes to its customer when it hears of it. ------


@pytest_asyncio.fixture
async def world(shop: Shop) -> AsyncIterator[World]:
    found = await failed_payment_of(shop)
    # The longest life that the database allows, so that not its end keeps the message back.
    found.rules = replace(found.rules, lifetime=timedelta(days=1))
    yield found
    async with shop.sessions.begin() as session:
        await session.execute(
            text("DELETE FROM recovery_receipts WHERE account_id = :account"),
            {"account": shop.account_id},
        )


async def told_before_the_address(world: World, said: Said | None) -> None:
    await world.intake(2)
    if said is not None:
        await nobody_comes(world.shop, await tell(world.shop, said, 2.5), 2.5)
    await world.execute(NINE_DAYS)
    await world.deliver(NINE_DAYS + 1)


async def told_after_the_address(world: World, said: Said | None) -> None:
    """The address is there and its message to the shop waits. Later the next plan would follow."""
    await world.intake(2)
    await world.execute(3)
    if said is not None:
        message_id = await tell(world.shop, said, 3.5)
    # The last look has 16 minutes of the address left. With less than 15 the word is taken back.
    for minute in (60, 720, DAY - 13):
        await world.deliver(minute)
    assert (await world.address()).state == "ready", "its time is not over yet"
    if said is not None:
        assert world.server.got == []
        await nobody_comes(world.shop, message_id, 3.5)
    await world.look(DAY + 10)
    await world.intake(NINE_DAYS)
    await world.execute(NINE_DAYS + 1)
    await world.deliver(NINE_DAYS + 2)


both_orders = pytest.mark.parametrize("walk", [told_before_the_address, told_after_the_address])
Walk = Callable[[World, Said | None], Awaitable[None]]


@pytest.mark.asyncio
@both_orders
async def test_without_a_message_the_shop_is_told_of_the_address(world: World, walk: Walk) -> None:
    await walk(world, None)
    kinds = [message["type"] for message in world.server.messages]
    # The second way asks once in the first day and once more after the address was over.
    assert kinds == ["recovery.intent"] * (1 if walk is told_before_the_address else 2)


@pytest.mark.asyncio
@both_orders
@each_kind
async def test_the_shop_is_not_told_while_a_message_waits(
    world: World, walk: Walk, said: Said
) -> None:
    await walk(world, said)
    assert world.server.got == []


# --- Another agent that asks the guard. -----------------------------------------------------------


async def verdict_after_nine_days(
    shop: Shop, said: Said | None, action: IntendedAction
) -> tuple[Verdict, GuardReason]:
    await open_case_with_permission(shop)
    if said is not None:
        await nobody_comes(shop, await tell(shop, said, 2), 2)
    # Razorpay answered a moment ago that it still failed. Otherwise old evidence holds it back.
    attempt = await shop.attempt("a")
    async with shop.sessions.begin() as session:
        await session.merge(
            PaymentTruthReconciliationState(
                payment_attempt_id=attempt.id,
                payment_state_version=attempt.state_version,
                last_attempt_at=at(NINE_DAYS - 1),
                last_success_at=at(NINE_DAYS - 1),
            )
        )
    answer = await ask(shop, NINE_DAYS, action)
    return answer.verdict, answer.reason


@pytest.mark.asyncio
@pytest.mark.parametrize("action", [IntendedAction.CHARGE, IntendedAction.SEND_REMINDER])
async def test_without_a_message_the_guard_lets_another_agent_go_on(
    shop: Shop, action: IntendedAction
) -> None:
    assert (await verdict_after_nine_days(shop, None, action))[0] is Verdict.ALLOW


@pytest.mark.asyncio
@pytest.mark.parametrize("action", [IntendedAction.CHARGE, IntendedAction.SEND_REMINDER])
@each_kind
async def test_the_guard_lets_nobody_go_on_while_a_message_waits(
    shop: Shop, said: Said, action: IntendedAction
) -> None:
    # A dispute is refused for good, everything else until a person has read it.
    expected = (
        (Verdict.DENY, GuardReason.DISPUTE)
        if said.reason is ReviewReason.DISPUTE
        else (Verdict.WAIT, GuardReason.MESSAGE_WAITS)
    )
    assert await verdict_after_nine_days(shop, said, action) == expected


# --- Another purchase of the same person, and a message that was refused. -------------------------


async def first_message_for_another_purchase(razorpay: Razorpay) -> int:
    """The same phone number, a new order that failed, and a link that is ready."""
    shop = razorpay.shop
    other = Shop(shop.sessions, shop.account_id, f"order_{uuid4().hex}")
    second = Razorpay(other, phone=razorpay.phone)
    try:
        await second.link_is_ready()
        await second.messages(30)
    finally:
        other.account_id = "the first shop cleans up the shared account"
        await other.cleanup()
    return len(second.sent)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("said", "sent"),
    [
        # Understood: it counts for the person, on every purchase.
        ("Please stop messaging me", 0),
        # Not understood: it may be a stop, so the person is not written to until it was read.
        (EACH_KIND[0].text, 0),
    ],
    ids=["understood", "not_understood"],
)
async def test_what_a_stop_means_for_another_purchase_of_the_same_person(
    razorpay: Razorpay, said: str, sent: int
) -> None:
    """Decided by the owner (T-154): what may be a stop holds back the person at this shop. The
    details stand in ``test_a_possible_stop_holds_the_person_integration.py``."""
    await razorpay.first_message()
    message = await stored(razorpay.shop, (await say(razorpay.shop, said, 10)).message_id)
    assert message.contact_stopped is (said != EACH_KIND[0].text)
    assert await first_message_for_another_purchase(razorpay) == sent


@pytest.mark.asyncio
async def test_a_stop_over_the_daily_limit_is_refused_and_not_stored(razorpay: Razorpay) -> None:
    """A limit, also as it is today. The shop hears 429 and has to send the message again. Until
    then nobody here knows of it, and the first message alone decides how long contact waits."""
    shop, limits = razorpay.shop, MessageLimits(messages_per_purchase=1)
    await razorpay.link_is_ready()
    first = (await say(shop, "Send me the link again", 2.1, limits=limits)).message_id
    with pytest.raises(MessageLimitError):
        await say(shop, EACH_KIND[0].text, 2.2, limits=limits)
    async with shop.sessions.begin() as session:
        kept = await session.scalars(
            select(CustomerMessage.id).where(CustomerMessage.account_id == shop.account_id)
        )
        assert list(kept) == [first]
        await resolve_customer_message(
            session,
            message_id=first,
            operator_id="asha",
            reason="They want the link",
            resolved_at=at(2.5),
        )
    await razorpay.messages(30)
    assert len(razorpay.sent) == 1
