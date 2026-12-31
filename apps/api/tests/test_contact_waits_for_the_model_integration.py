"""Nothing is sent to a customer whose message is still being read (T-175).

First without a model: a "no" that the rules cannot place holds contact, whenever it comes. Then in
"assist": the rules understood the message, and a model may still find a stop in it. No model is
asked. The answers are prepared here, and the gates are handed over by the tests only: in the
product none has passed. The real services against PostgreSQL; Razorpay and the shop are stand-ins.
"""

from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import select, text

from app.db.models.customer_message import CustomerMessageAIJob
from app.domain.customer_messages import explanation
from app.domain.customer_messages.ai_modes import AIMode
from app.domain.customer_messages.claims import ReviewReason
from app.services import recovery_limits
from app.services.customer_message_ai_service import (
    AIReadingPolicy,
    JobResult,
    OutsideReader,
    close_waiting_jobs,
)
from tests.test_a_possible_stop_holds_the_person_integration import (
    OTHER_PHONE,
    WORLD_PHONE,
    another_order,
    kinds,
    last_message,
    later,
    read_by_a_person,
    world_of_another_order,
)
from tests.test_customer_message_ai_integration import (
    FakeProvider,
    Kind,
    choose,
    clean_queue,
    failure,
    job_of,
    say,
    stored,
    work,
)
from tests.test_message_assist_integration import MORE, UNDERSTOOD, assisting, shown
from tests.test_message_reading_entry_integration import quoting
from tests.test_purchase_recovery_integration import Shop, at, shop
from tests.test_recovery_reminder_integration import MORNING, Razorpay, razorpay

__all__ = ["clean_queue", "razorpay", "shop"]
pytestmark = pytest.mark.asyncio

REFUSAL = "No thanks"
FOUND_NOTHING = quoting(("payment_not_made", "The payment failed"))
FOUND_A_STOP = quoting(("stop_contact", MORE))
Says = Callable[[float], Awaitable[UUID]]


async def assist(shop: Shop, *steps: object) -> OutsideReader:  # noqa: F811
    outside = assisting(FakeProvider(*steps))
    await choose(shop, outside, AIMode.ASSIST)
    return outside


def writes(shop: Shop, words: str, *, ai: bool) -> Says:  # noqa: F811
    async def says(minute: float) -> UUID:
        return (await say(shop, words, minute, ai=ai)).message_id

    return says


@pytest.fixture(params=["a_refusal_and_no_model", "a_model_still_reads"])
def says(request: pytest.FixtureRequest, razorpay: Razorpay) -> Says:  # noqa: F811
    """Two messages that must hold contact from the moment they arrive."""
    if request.param == "a_refusal_and_no_model":
        return writes(razorpay.shop, REFUSAL, ai=False)

    async def with_a_model(minute: float) -> UUID:
        await assist(razorpay.shop)
        return await writes(razorpay.shop, UNDERSTOOD, ai=True)(minute)

    return with_a_model


# --- Whenever the message comes. ------------------------------------------------------------------


async def test_before_recovery_no_link_is_made(razorpay: Razorpay, says: Says) -> None:  # noqa: F811
    await razorpay.shop.webhook("a", "failed", 0)
    await razorpay.shop.allow_contact()
    await says(1)
    await later(razorpay.shop, razorpay, 2)
    assert (razorpay.sent, "create" in razorpay.shop.links.calls) == ([], False)


async def test_a_refusal_around_other_words_is_stored_and_holds(razorpay: Razorpay) -> None:  # noqa: F811
    """Such a message was refused as a whole, so nobody saw it and contact went on."""
    await razorpay.link_is_ready()
    message_id = await writes(razorpay.shop, "No already paid thanks", ai=False)(2.5)
    await razorpay.messages(3)
    reasons = (await stored(razorpay.shop, message_id)).review_reasons
    assert (razorpay.sent, "unsure_stop" in reasons) == ([], True)


async def test_after_the_link_no_first_message_leaves(razorpay: Razorpay, says: Says) -> None:  # noqa: F811
    await razorpay.link_is_ready()
    await says(2.5)
    await razorpay.messages(3)
    held = await last_message(razorpay.shop)
    assert (razorpay.sent, held.policy_guardrails) == ([], ["customer_message_open"])
    assert held.delivery_started_at is None


async def test_right_before_the_first_message_leaves(razorpay: Razorpay, says: Says) -> None:  # noqa: F811
    """It arrives after Razorpay was asked who the customer is, and before the message is sent."""
    await razorpay.link_is_ready()

    async def meanwhile() -> None:
        await says(2.9)

    razorpay.before_contact = meanwhile
    await razorpay.messages(3)
    assert (razorpay.before_contact, razorpay.sent) == (None, [])


async def test_no_reminder_leaves(razorpay: Razorpay, says: Says) -> None:  # noqa: F811
    await razorpay.first_message()
    await says(10)
    await razorpay.reminders(MORNING)
    assert len(razorpay.sent) == 1


async def test_right_before_the_reminder_leaves(razorpay: Razorpay, says: Says) -> None:  # noqa: F811
    await razorpay.first_message()

    async def meanwhile() -> None:
        await says(MORNING - 1)

    razorpay.before_contact = meanwhile
    await razorpay.reminders(MORNING)
    assert (razorpay.before_contact, len(razorpay.sent)) == (None, 1)


async def test_the_shop_is_told_of_no_address(razorpay: Razorpay, says: Says) -> None:  # noqa: F811
    """The shop would write to its customer. The same person wrote about another purchase."""
    razorpay.phone = WORLD_PHONE
    await razorpay.first_message()
    async with world_of_another_order(razorpay.shop) as world:
        await world.intake(2)
        await world.execute(3)

        # It arrives between the last question to Razorpay and the word to the shop.
        ask = world.razorpay.fetch_payment_customer

        async def meanwhile(payment_id: str) -> Any:
            await says(3.5)
            return await ask(payment_id)

        world.razorpay.fetch_payment_customer = meanwhile  # type: ignore[method-assign]
        await world.deliver(4)
        assert kinds(world) == []
        assert (await world.address()).state == "ready"


# --- What the model answers, or does not. ---------------------------------------------------------


async def test_the_wait_ends_with_the_answer(razorpay: Razorpay) -> None:  # noqa: F811
    await razorpay.link_is_ready()
    outside = await assist(razorpay.shop, FOUND_NOTHING)
    message_id = await writes(razorpay.shop, UNDERSTOOD, ai=True)(2.5)
    await razorpay.messages(3)
    assert razorpay.sent == []
    view = await shown(razorpay.shop, message_id)
    assert view.contact == "waits"
    assert view.explanation.done[-1] == explanation.WAITS_FOR_THE_MODEL
    assert "a person gets this message" in view.explanation.next_step

    assert await work(razorpay.shop, outside, 4) is JobResult.COMPARED
    assert (await stored(razorpay.shop, message_id)).review_reasons == []
    assert (await shown(razorpay.shop, message_id)).contact == "goes_on"
    for minute in (20, 40):
        await later(razorpay.shop, razorpay, minute)
    assert len(razorpay.sent) == 1


async def test_a_stop_that_only_the_model_saw_was_never_overtaken(razorpay: Razorpay) -> None:  # noqa: F811
    await razorpay.link_is_ready()
    outside = await assist(razorpay.shop, FOUND_A_STOP)
    message_id = await writes(razorpay.shop, UNDERSTOOD, ai=True)(2.5)
    await razorpay.messages(3)
    await work(razorpay.shop, outside, 4)
    assert (await stored(razorpay.shop, message_id)).review_reasons == ["unsure_stop"]
    for minute in (20, 40, 60):
        await later(razorpay.shop, razorpay, minute)
    assert razorpay.sent == []


async def test_an_answer_between_two_questions_is_not_overlooked(
    razorpay: Razorpay,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Whether a model reads, and what it left behind, are two questions. It answers in between."""
    await razorpay.first_message()
    outside = await assist(razorpay.shop, FOUND_A_STOP)
    await writes(razorpay.shop, UNDERSTOOD, ai=True)(10)
    async with another_order(razorpay.shop) as other:
        # The same person, so no lock of this purchase keeps the answer out.
        second = Razorpay(other, phone=razorpay.phone)
        await second.link_is_ready()
        answered: list[str] = []

        def then_it_answers(name: str) -> None:
            ask = getattr(recovery_limits, name)

            async def asked(*args: Any, people: Any, **more: Any) -> Any:
                found = await ask(*args, people=people, **more)
                # Before Razorpay named the customer, nobody knows that it is the same person.
                if people and not answered:
                    answered.append(name)
                    assert await work(razorpay.shop, outside, 29) is JobResult.COMPARED
                return found

            monkeypatch.setattr(recovery_limits, name, asked)

        then_it_answers("a_reading_is_awaited")
        then_it_answers("possible_stop_waits")
        await second.messages(30)
        assert (answered, second.sent) == (["a_reading_is_awaited"], [])


@pytest.mark.parametrize(
    ("step", "policy", "tries"),
    [
        (failure(Kind.TIMEOUT), AIReadingPolicy(), (4, 20, 40)),
        (failure(Kind.QUOTA_EXHAUSTED, 60 * 60 * 24), AIReadingPolicy(), (4, 20, 70)),
        (failure(Kind.ACCESS_DENIED), AIReadingPolicy(), (4, 20, 70)),
        ("this is no JSON", AIReadingPolicy(), (4, 20)),
        (FOUND_NOTHING, AIReadingPolicy(), (200,)),
    ],
    ids=["slow", "no_quota", "no_access", "unusable", "nobody_worked_for_hours"],
)
async def test_without_an_answer_a_person_gets_it_and_nothing_leaves_before(
    razorpay: Razorpay,  # noqa: F811
    step: object,
    policy: AIReadingPolicy,
    tries: tuple[float, ...],
) -> None:
    await razorpay.link_is_ready()
    outside = await assist(razorpay.shop, step)
    message_id = await writes(razorpay.shop, UNDERSTOOD, ai=True)(2.5)
    for minute in tries:
        # Before and after every try: at no moment is the message neither read nor held.
        await later(razorpay.shop, razorpay, minute - 0.5)
        await work(razorpay.shop, outside, minute, policy)
        await razorpay.messages(minute + 0.1)
    assert razorpay.sent == []
    assert (await job_of(razorpay.shop, message_id)).state == "fell_back"
    message = await stored(razorpay.shop, message_id)
    assert message.review_reasons == message.ai_review_reasons == ["model_gave_no_answer"]
    assert (message.pause_state, message.contact_stopped) == ("waiting", False)
    assert message.pause_due_at is not None
    (why,) = (await shown(razorpay.shop, message_id)).explanation.why_a_person
    assert why == explanation.WHY[ReviewReason.MODEL_GAVE_NO_ANSWER]

    # The person ends it, and nobody else.
    await read_by_a_person(razorpay.shop, message_id, tries[-1] + 5)
    for minute in (tries[-1] + 20, tries[-1] + 40):
        await later(razorpay.shop, razorpay, minute)
    assert len(razorpay.sent) == 1


async def test_nobody_else_waits_while_a_provider_is_silent(razorpay: Razorpay) -> None:  # noqa: F811
    await razorpay.first_message()
    await assist(razorpay.shop, failure(Kind.TIMEOUT))
    await writes(razorpay.shop, UNDERSTOOD, ai=True)(10)

    async def sent(phone: str | None = razorpay.phone, account_id: str | None = None) -> int:
        async with another_order(razorpay.shop, account_id=account_id) as other:
            second = Razorpay(other, phone=phone)
            await second.link_is_ready()
            await second.messages(30)
            return len(second.sent)

    assert await sent() == 0, "the same person, about another purchase"
    assert await sent(phone=OTHER_PHONE) == 1, "another customer of the shop"
    assert await sent(account_id=f"acc_{razorpay.shop.order_id}") == 1, "another shop"


async def test_razorpay_is_not_asked_again_and_again_while_a_word_waits(
    shop: Shop,  # noqa: F811
    razorpay: Razorpay,  # noqa: F811
) -> None:
    razorpay.phone = WORLD_PHONE
    async with world_of_another_order(shop) as world:
        await world.intake(2)
        await world.execute(3)
        await assist(world.shop)
        await writes(world.shop, UNDERSTOOD, ai=True)(3.5)
        asked: list[str] = []
        ask = world.razorpay.fetch_payment_customer

        async def counted(payment_id: str) -> Any:
            asked.append(payment_id)
            return await ask(payment_id)

        world.razorpay.fetch_payment_customer = counted  # type: ignore[method-assign]
        for minute in (4, 7, 10, 13):
            await world.deliver(minute)
        assert (kinds(world), asked) == ([], [])


async def test_when_the_modes_cannot_be_read_only_this_customer_waits(razorpay: Razorpay) -> None:  # noqa: F811
    """Recovery without AI must not depend on a table of the AI."""
    await razorpay.first_message()
    await assist(razorpay.shop)
    await writes(razorpay.shop, UNDERSTOOD, ai=True)(10)

    async def rename(now: str, then: str) -> None:
        async with razorpay.shop.sessions.begin() as session:
            await session.execute(text(f"ALTER TABLE {now} RENAME TO {then}"))

    async with another_order(razorpay.shop) as other:
        stranger = Razorpay(other, phone=OTHER_PHONE)
        await stranger.link_is_ready()
        await rename("ai_part_modes", "ai_part_modes_away")
        try:
            await stranger.messages(30)
            await razorpay.reminders(MORNING)
        finally:
            await rename("ai_part_modes_away", "ai_part_modes")
        assert (len(stranger.sent), len(razorpay.sent)) == (1, 1)


# --- Where nothing may change. --------------------------------------------------------------------


@pytest.mark.parametrize("mode", [AIMode.SHADOW, AIMode.RECORDED, AIMode.OFF])
async def test_a_model_without_an_effect_holds_nothing(razorpay: Razorpay, mode: AIMode) -> None:  # noqa: F811
    await razorpay.link_is_ready()
    await choose(razorpay.shop, assisting(FakeProvider()), mode)
    message_id = await writes(razorpay.shop, UNDERSTOOD, ai=True)(2.5)
    await razorpay.messages(3)
    assert len(razorpay.sent) == 1
    assert (await shown(razorpay.shop, message_id)).contact == "goes_on"


async def test_a_clear_stop_stays_whatever_the_model_says(razorpay: Razorpay) -> None:  # noqa: F811
    await razorpay.link_is_ready()
    outside = await assist(razorpay.shop, FOUND_NOTHING)
    message_id = await writes(razorpay.shop, "No, please stop", ai=True)(2.5)
    await work(razorpay.shop, outside, 4)
    assert (await stored(razorpay.shop, message_id)).contact_stopped is True
    for minute in (20, 40):
        await later(razorpay.shop, razorpay, minute)
    assert razorpay.sent == []


async def test_a_refusal_stays_with_the_person_whatever_the_model_says(razorpay: Razorpay) -> None:  # noqa: F811
    await razorpay.link_is_ready()
    outside = await assist(razorpay.shop, quoting())
    message_id = await writes(razorpay.shop, REFUSAL, ai=True)(2.5)
    await work(razorpay.shop, outside, 4)
    assert (await stored(razorpay.shop, message_id)).review_reasons == ["unsure_stop"]
    await later(razorpay.shop, razorpay, 20)
    assert razorpay.sent == []


async def test_switched_off_a_person_reads_what_the_model_did_not(razorpay: Razorpay) -> None:  # noqa: F811
    await razorpay.link_is_ready()
    await assist(razorpay.shop)
    message_id = await writes(razorpay.shop, UNDERSTOOD, ai=True)(2.5)
    await razorpay.messages(3)
    assert razorpay.sent == []
    assert await close_waiting_jobs(razorpay.shop.sessions, now=at(4)) >= 1
    async with razorpay.shop.sessions() as session:
        job = await session.scalar(
            select(CustomerMessageAIJob).where(CustomerMessageAIJob.message_id == message_id)
        )
    assert job is not None and job.reason == "switched_off"
    # Until T-178 the rules acted alone here, and nobody looked for the stop any more.
    for minute in (6, 8):
        await later(razorpay.shop, razorpay, minute)
    assert razorpay.sent == []
    await read_by_a_person(razorpay.shop, message_id, 10)
    for minute in (20, 40):
        await later(razorpay.shop, razorpay, minute)
    assert len(razorpay.sent) == 1
