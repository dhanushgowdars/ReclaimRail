"""A message that a model should read is never lost and never waits without end (T-178).

A worker dies, a provider is silent, somebody switches the AI off: each time contact goes on waiting
until a person has read the message. No model is asked. The answers are prepared here, the clock is
handed over, and Razorpay is a stand-in. The services and the database are the real ones.
"""

import asyncio
from collections.abc import Callable
from datetime import timedelta
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.db.models.customer_message import CustomerMessageAIJob, CustomerMessageReading
from app.db.models.payment_promise import AIPartModeRecord
from app.domain.customer_messages.ai_modes import AIMode, AIPart
from app.services.awaited_readings import hold_what_is_still_to_be_read
from app.services.customer_message_ai_modes import AIModes
from app.services.customer_message_ai_service import (
    LEASE_MARGIN,
    AIReadingPolicy,
    JobResult,
    OutsideReader,
    close_waiting_jobs,
    hand_over_abandoned_readings,
)
from app.services.customer_message_limits import MessageLimits
from app.services.customer_message_service import (
    IncomingCustomerMessage,
    MessageConflictError,
    count_customer_messages,
    ingest_customer_message,
    list_customer_messages,
)
from app.services.payment_promise_store import StoredModes
from app.workers import recovery_message_worker
from tests.test_a_possible_stop_holds_the_person_integration import (
    OTHER_PHONE,
    another_order,
    later,
)
from tests.test_contact_waits_for_the_model_integration import (
    FOUND_A_STOP,
    FOUND_NOTHING,
    assist,
    writes,
)
from tests.test_customer_message_ai_integration import (
    FakeProvider,
    Kind,
    attempts_of,
    choose,
    clean_queue,
    failure,
    job_of,
    say,
    stored,
    work,
)
from tests.test_customer_message_integration import RETENTION, resolve
from tests.test_message_assist_integration import (
    UNDERSTOOD,
    MovedMeanwhile,
    assisting,
    every_gate,
    readings,
)
from tests.test_purchase_recovery_integration import Shop, at, shop
from tests.test_recovery_reminder_integration import Razorpay, razorpay

__all__ = ["clean_queue", "razorpay", "shop"]
pytestmark = pytest.mark.asyncio

WAITS = ["model_gave_no_answer"]
LEASE = (AIReadingPolicy().timeout + LEASE_MARGIN) / timedelta(minutes=1)
OVER = 2.5 + 60  # ``say`` gives a reading one hour.


class Dies(FakeProvider):
    """The process ends in the middle of a request, or right after the answer came."""

    def __init__(self, *steps: object, times: int = 99) -> None:
        super().__init__(*steps)
        self.times = times

    async def ask(self, **given: Any) -> Any:
        answer = await super().ask(**given)
        if len(self.prompts) <= self.times:
            raise asyncio.CancelledError
        return answer


async def held_message(
    world: Razorpay, provider: FakeProvider | None = None
) -> tuple[UUID, OutsideReader]:
    """A payment link is ready, and the customer writes something that the rules understand."""
    await world.link_is_ready()
    outside = assisting(provider or FakeProvider())
    await choose(world.shop, outside, AIMode.ASSIST)
    message_id = await writes(world.shop, UNDERSTOOD, ai=True)(2.5)
    assert (await stored(world.shop, message_id)).review_reasons == []
    return message_id, outside


async def open_messages(shop: Shop, minute: float) -> list[UUID]:  # noqa: F811
    async with shop.sessions() as session:
        found = await list_customer_messages(
            session, viewed_at=at(minute), open_only=True, account_id=shop.account_id
        )
        # The total of the pages counts them in the same way.
        assert len(found) == await count_customer_messages(
            session, viewed_at=at(minute), open_only=True, account_id=shop.account_id
        )
        return [item.message_id for item in found]


async def hand_over(shop: Shop, minute: float) -> int:  # noqa: F811
    return await hand_over_abandoned_readings(shop.sessions, now=at(minute))


async def is_with_a_person_until_they_decide(
    world: Razorpay, message_id: UUID, minute: float
) -> None:
    """Held for as long as nobody looks, and one message leaves after a person has read it."""
    message = await stored(world.shop, message_id)
    assert message.review_reasons == message.ai_review_reasons == WAITS
    assert (message.pause_state, message.contact_stopped) == ("waiting", False)
    assert message.pause_due_at is not None
    assert await open_messages(world.shop, minute) == [message_id]
    for later_on in (20, 40):
        await later(world.shop, world, minute + later_on)
    assert world.sent == []
    await resolve(world.shop, message_id, minute + 45)
    for later_on in (65, 85):
        await later(world.shop, world, minute + later_on)
    assert len(world.sent) == 1


# --- The worker of the readings is gone. ----------------------------------------------------------


async def test_dead_before_it_began(razorpay: Razorpay) -> None:  # noqa: F811
    message_id, _ = await held_message(razorpay)
    assert await hand_over(razorpay.shop, OVER - 0.1) == 0
    assert await open_messages(razorpay.shop, OVER - 0.1) == []
    # A person sees it from this moment on, also if nobody hands it over.
    assert await open_messages(razorpay.shop, OVER) == [message_id]
    await later(razorpay.shop, razorpay, OVER)
    assert razorpay.sent == []
    assert await hand_over(razorpay.shop, OVER) == 1
    job = await job_of(razorpay.shop, message_id)
    assert (job.state, job.reason) == ("fell_back", "gave_up_after:waiting")
    assert await hand_over(razorpay.shop, OVER + 1) == 0
    await is_with_a_person_until_they_decide(razorpay, message_id, OVER + 1)


async def test_dead_during_the_request_and_nobody_starts_again(razorpay: Razorpay) -> None:  # noqa: F811
    message_id, dying = await held_message(razorpay, Dies(FOUND_A_STOP))
    with pytest.raises(asyncio.CancelledError):
        await work(razorpay.shop, dying, OVER - 1)
    # Its time is over. But the lease says that somebody may still be at work.
    assert await hand_over(razorpay.shop, OVER) == 0
    assert await open_messages(razorpay.shop, OVER) == []
    over = OVER - 1 + LEASE
    assert await hand_over(razorpay.shop, over) == 1
    job = await job_of(razorpay.shop, message_id)
    assert (job.state, job.lease_token) == ("fell_back", None)
    (attempt,) = await attempts_of(razorpay.shop, job.id)
    assert (attempt.outcome, attempt.failure) == ("unknown", "worker_disappeared")
    await is_with_a_person_until_they_decide(razorpay, message_id, over + 1)


async def test_an_answer_that_was_never_stored_is_asked_for_again(razorpay: Razorpay) -> None:  # noqa: F811
    """It dies after the answer came. Another worker starts, and the stop is found after all."""
    message_id, outside = await held_message(razorpay, Dies(FOUND_A_STOP, times=1))
    with pytest.raises(asyncio.CancelledError):
        await work(razorpay.shop, outside, 4)
    assert await work(razorpay.shop, outside, 4.5) is None, "the lease still runs"
    await later(razorpay.shop, razorpay, 5)
    assert razorpay.sent == []
    assert await work(razorpay.shop, outside, 4 + LEASE) is JobResult.COMPARED
    message = await stored(razorpay.shop, message_id)
    assert message.review_reasons == ["unsure_stop"]
    assert len(await attempts_of(razorpay.shop, (await job_of(razorpay.shop, message_id)).id)) == 2


async def test_every_worker_dies_and_the_number_of_requests_has_an_end(
    razorpay: Razorpay,  # noqa: F811
) -> None:
    dying = Dies()
    message_id, outside = await held_message(razorpay, dying)
    for number in range(3):
        with pytest.raises(asyncio.CancelledError):
            await work(razorpay.shop, outside, 4 + 2 * number)
    assert await work(razorpay.shop, outside, 10) is JobResult.FELL_BACK
    assert len(dying.prompts) == 3
    await is_with_a_person_until_they_decide(razorpay, message_id, 11)


async def test_the_worker_that_writes_to_customers_hands_it_over(
    razorpay: Razorpay,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    message_id, _ = await held_message(razorpay)
    settings = Settings(app_env="test", customer_message_pause_hours=5)
    monkeypatch.setattr(recovery_message_worker, "utc_now", lambda: at(OVER + 1))
    assert await recovery_message_worker.hand_over(razorpay.shop.sessions, settings) == 1
    message = await stored(razorpay.shop, message_id)
    assert (message.review_reasons, message.pause_due_at) == (WAITS, at(OVER + 1 + 5 * 60))

    async def fails(*_: object, **__: object) -> int:
        raise RuntimeError("the database is away")

    monkeypatch.setattr(recovery_message_worker, "hand_over_abandoned_readings", fails)
    assert await recovery_message_worker.hand_over(razorpay.shop.sessions, settings) == 0


# --- Who is first. --------------------------------------------------------------------------------


async def test_five_at_once_hand_it_over_once(razorpay: Razorpay) -> None:  # noqa: F811
    message_id, outside = await held_message(razorpay)
    done = await asyncio.gather(
        *(hand_over(razorpay.shop, OVER) for _ in range(3)),
        *(close_waiting_jobs(razorpay.shop.sessions, now=at(OVER)) for _ in range(2)),
        work(razorpay.shop, outside, OVER),
    )
    assert sum(item is JobResult.FELL_BACK or item == 1 for item in done) == 1
    await is_with_a_person_until_they_decide(razorpay, message_id, OVER + 1)


async def test_a_person_need_not_wait_and_a_late_answer_changes_nothing(
    razorpay: Razorpay,  # noqa: F811
) -> None:
    await razorpay.link_is_ready()
    ids: list[UUID] = []

    async def meanwhile() -> None:
        await resolve(razorpay.shop, ids[0], 4)

    late = assisting(MovedMeanwhile(meanwhile))
    await choose(razorpay.shop, late, AIMode.ASSIST)
    ids.append(await writes(razorpay.shop, UNDERSTOOD, ai=True)(2.5))
    # The model finds a stop, after a person has read the message and found none.
    assert await work(razorpay.shop, late, 4) is JobResult.TOO_LATE
    message = await stored(razorpay.shop, ids[0])
    assert (message.pause_state, message.review_reasons) == ("resolved", WAITS)
    job = await job_of(razorpay.shop, ids[0])
    assert (job.state, job.reason) == ("fell_back", "a_person_was_faster")
    assert late.reader.name not in await readings(razorpay.shop, ids[0])
    assert await hand_over(razorpay.shop, OVER) == 0
    with pytest.raises(MessageConflictError):
        await resolve(razorpay.shop, ids[0], OVER)
    for minute in (20, 40):
        await later(razorpay.shop, razorpay, minute)
    assert len(razorpay.sent) == 1


async def test_a_late_answer_after_the_hand_over_changes_nothing(razorpay: Razorpay) -> None:  # noqa: F811
    await razorpay.link_is_ready()

    async def meanwhile() -> None:
        assert await hand_over(razorpay.shop, OVER + LEASE) == 1

    late = assisting(MovedMeanwhile(meanwhile))
    await choose(razorpay.shop, late, AIMode.ASSIST)
    message_id = await writes(razorpay.shop, UNDERSTOOD, ai=True)(2.5)
    assert await work(razorpay.shop, late, OVER - 0.5) is JobResult.TOO_LATE
    await is_with_a_person_until_they_decide(razorpay, message_id, OVER + LEASE + 1)


# --- Somebody changes the mode. -------------------------------------------------------------------


async def change(shop: Shop, **values: object) -> None:  # noqa: F811
    async with shop.sessions.begin() as session:
        await session.execute(
            update(AIPartModeRecord)
            .where(AIPartModeRecord.account_id == shop.account_id)
            .values(version=AIPartModeRecord.version + 1, **values)
        )


async def by_the_shop(world: Razorpay, outside: OutsideReader) -> None:
    await change(world.shop, mode="off")
    assert await work(world.shop, outside, 4) is JobResult.FELL_BACK


async def by_the_shop_and_the_worker_is_gone(world: Razorpay, _: OutsideReader) -> None:
    await change(world.shop, mode="off")
    await later(world.shop, world, 4)
    assert world.sent == []
    assert await hand_over(world.shop, OVER) == 1


async def by_the_setting(world: Razorpay, _: OutsideReader) -> None:
    assert await close_waiting_jobs(world.shop.sessions, now=at(4)) == 1


async def to_shadow(world: Razorpay, outside: OutsideReader) -> None:
    await change(world.shop, mode="shadow")
    assert await work(world.shop, outside, 4) is JobResult.COMPARED


async def by_the_system_and_the_notice_was_read(world: Razorpay, outside: OutsideReader) -> None:
    await change(world.shop, mode="shadow", open_notice="too_many_answers_refused")
    async with world.shop.sessions.begin() as session:
        (version,) = (
            await session.scalars(
                select(AIPartModeRecord.version).where(
                    AIPartModeRecord.account_id == world.shop.account_id
                )
            )
        ).all()
        await AIModes(StoredModes(session)).close_notice(
            world.shop.account_id,
            AIPart.MESSAGE_READER,
            expected_version=version,
            by="asha",
            now=at(3.5),
        )
    await later(world.shop, world, 4)
    assert world.sent == []
    assert await work(world.shop, outside, 4) is JobResult.COMPARED


@pytest.mark.parametrize(
    "switched_off",
    [
        by_the_shop,
        by_the_shop_and_the_worker_is_gone,
        by_the_setting,
        to_shadow,
        by_the_system_and_the_notice_was_read,
    ],
)
async def test_no_switch_ends_the_wait(
    razorpay: Razorpay,  # noqa: F811
    switched_off: Callable[[Razorpay, OutsideReader], Any],
) -> None:
    message_id, outside = await held_message(razorpay, FakeProvider(FOUND_NOTHING))
    await switched_off(razorpay, outside)
    await is_with_a_person_until_they_decide(razorpay, message_id, OVER + 1)


async def test_switched_off_while_the_model_reads(razorpay: Razorpay) -> None:  # noqa: F811
    """The worker with the new setting closes nothing that the old one still works on."""
    await razorpay.link_is_ready()

    async def meanwhile() -> None:
        await change(razorpay.shop, mode="off")
        assert await close_waiting_jobs(razorpay.shop.sessions, now=at(4.5)) == 0

    outside = assisting(MovedMeanwhile(meanwhile))
    await choose(razorpay.shop, outside, AIMode.ASSIST)
    message_id = await writes(razorpay.shop, UNDERSTOOD, ai=True)(2.5)
    await work(razorpay.shop, outside, 4)
    await is_with_a_person_until_they_decide(razorpay, message_id, 5)


async def test_an_installation_that_only_compares_holds_nobody(razorpay: Razorpay) -> None:  # noqa: F811
    await razorpay.link_is_ready()
    await assist(razorpay.shop)
    message_id = (
        await say(razorpay.shop, UNDERSTOOD, 2.5, ai=True, model_may_add_care=False)
    ).message_id
    assert (await job_of(razorpay.shop, message_id)).holds_contact is False
    await razorpay.messages(3)
    assert len(razorpay.sent) == 1
    assert await hand_over(razorpay.shop, OVER) == 0


async def test_after_the_setting_is_raised_nothing_leaves_before_the_answer(
    razorpay: Razorpay,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The message came in while the installation only compared. The reading worker is gone."""
    await razorpay.link_is_ready()
    await assist(razorpay.shop)
    message_id = (
        await say(razorpay.shop, UNDERSTOOD, 2.5, ai=True, model_may_add_care=False)
    ).message_id
    settings = Settings(app_env="test").model_copy(update={"customer_message_ai_mode": "assist"})
    monkeypatch.setattr(recovery_message_worker, "utc_now", lambda: at(3))
    assert await recovery_message_worker.hand_over(razorpay.shop.sessions, settings) == 0
    await razorpay.messages(3)
    assert razorpay.sent == []
    assert await hand_over(razorpay.shop, OVER) == 1
    await is_with_a_person_until_they_decide(razorpay, message_id, OVER + 1)


async def test_the_setting_is_raised_and_the_budget_is_used_up(razorpay: Razorpay) -> None:  # noqa: F811
    """The first look at the job ends it before any request. It waits for a person all the same."""
    await razorpay.link_is_ready()
    outside = await assist(razorpay.shop)
    message_id = (
        await say(razorpay.shop, UNDERSTOOD, 2.5, ai=True, model_may_add_care=False)
    ).message_id
    nothing_left = AIReadingPolicy(limits=MessageLimits(ai_calls_per_shop=0))
    assert await work(razorpay.shop, outside, 4, nothing_left) is JobResult.FELL_BACK
    assert (await job_of(razorpay.shop, message_id)).attempt_count == 0
    await is_with_a_person_until_they_decide(razorpay, message_id, 5)


async def test_when_nobody_can_say_who_chose_it_what_is_unread_waits(
    razorpay: Razorpay,  # noqa: F811
) -> None:
    message_id = (
        await say(razorpay.shop, UNDERSTOOD, 2.5, ai=True, model_may_add_care=False)
        if await razorpay.shop.failed_case()
        else None
    )
    assert message_id is not None
    assert await hold_what_is_still_to_be_read(razorpay.shop.sessions) == 0, "nobody chose it"
    async with razorpay.shop.sessions.begin() as session:
        await session.execute(text("ALTER TABLE ai_part_modes RENAME TO ai_part_modes_away"))
    try:
        assert await hold_what_is_still_to_be_read(razorpay.shop.sessions) == 1
    finally:
        async with razorpay.shop.sessions.begin() as session:
            await session.execute(text("ALTER TABLE ai_part_modes_away RENAME TO ai_part_modes"))


@pytest.mark.parametrize("first", ["the_message", "the_choice"])
async def test_a_message_beside_the_choice_of_a_person_is_held(
    razorpay: Razorpay,  # noqa: F811
    first: str,
) -> None:
    """One of the two waits for the other, so one of them sees it."""
    await razorpay.shop.failed_case()
    outside = assisting(FakeProvider())
    await choose(razorpay.shop, outside, AIMode.SHADOW)

    async def message(session: AsyncSession) -> UUID:
        return (
            await ingest_customer_message(
                session,
                account_id=razorpay.shop.account_id,
                message=IncomingCustomerMessage(
                    message_id="beside",
                    order_id=razorpay.shop.order_id,
                    channel="whatsapp",
                    text=UNDERSTOOD,
                    sent_at=at(3),
                ),
                received_at=at(3),
                retention=RETENTION,
                compare_with_ai=timedelta(hours=1),
            )
        ).message_id

    async def choice(session: AsyncSession) -> None:
        await let_it_assist(session, razorpay.shop, outside)

    begins, follows = (message, choice) if first == "the_message" else (choice, message)

    async def second() -> object:
        async with razorpay.shop.sessions.begin() as session:
            return await follows(session)

    async with razorpay.shop.sessions.begin() as session:
        one: object = await begins(session)
        other = asyncio.create_task(second())
        await asyncio.sleep(0.05)
        assert not other.done()
    two = await other
    message_id = one if isinstance(one, UUID) else two
    assert isinstance(message_id, UUID)
    assert (await job_of(razorpay.shop, message_id)).holds_contact is True


async def let_it_assist(session: AsyncSession, shop: Shop, outside: OutsideReader) -> None:  # noqa: F811
    await AIModes(
        StoredModes(session), ceiling=AIMode.ASSIST, gates=every_gate(outside.version)
    ).set_mode(
        shop.account_id,
        AIPart.MESSAGE_READER,
        AIMode.ASSIST,
        reader_version=outside.version,
        expected_version=1,
        by="asha",
        reason="a test",
        now=at(2.8),
    )


async def test_what_waits_already_holds_contact_once_the_shop_lets_a_model_help(
    razorpay: Razorpay,  # noqa: F811
) -> None:
    await razorpay.link_is_ready()
    message_id = await writes(razorpay.shop, UNDERSTOOD, ai=True)(2.5)
    outside = assisting(FakeProvider(FOUND_A_STOP))
    await choose(razorpay.shop, outside, AIMode.SHADOW)
    async with razorpay.shop.sessions.begin() as session:
        await let_it_assist(session, razorpay.shop, outside)
    await razorpay.messages(3)
    assert razorpay.sent == []
    assert await work(razorpay.shop, outside, 4) is JobResult.COMPARED
    assert (await stored(razorpay.shop, message_id)).review_reasons == ["unsure_stop"]


# --- Nobody else. ---------------------------------------------------------------------------------


async def test_other_customers_and_shops_go_on(razorpay: Razorpay) -> None:  # noqa: F811
    message_id, _ = await held_message(razorpay, FakeProvider(failure(Kind.TIMEOUT)))

    async def sent(phone: str | None, account_id: str | None = None) -> int:
        async with another_order(razorpay.shop, account_id=account_id) as other:
            second = Razorpay(other, phone=phone)
            await second.link_is_ready()
            await second.messages(OVER + 1)
            return len(second.sent)

    assert await sent(OTHER_PHONE) == 1, "another customer of the shop"
    assert await sent(razorpay.phone, f"acc_{razorpay.shop.order_id}") == 1, "another shop"
    assert await hand_over(razorpay.shop, OVER) == 1
    assert await sent(OTHER_PHONE) == 1, "a person reads the first message now"
    await is_with_a_person_until_they_decide(razorpay, message_id, OVER + 1)


async def test_one_that_fails_holds_up_no_other_and_stays_held(
    razorpay: Razorpay,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services import customer_message_ai_service as service

    first, _ = await held_message(razorpay)
    second = await writes(razorpay.shop, UNDERSTOOD, ai=True)(2.6)
    give = service.give_to_a_person

    async def fails_once(session: Any, *, message_id: UUID, **more: Any) -> None:
        if message_id == first:
            raise RuntimeError("something is wrong with this one")
        await give(session, message_id=message_id, **more)

    monkeypatch.setattr(service, "give_to_a_person", fails_once)
    assert await hand_over(razorpay.shop, OVER + 1) == 1
    assert (await stored(razorpay.shop, second)).review_reasons == WAITS
    # The job and its message change together, or not at all.
    assert (await job_of(razorpay.shop, first)).state == "queued"
    assert set(await open_messages(razorpay.shop, OVER + 1)) == {first, second}
    monkeypatch.undo()
    assert await hand_over(razorpay.shop, OVER + 2) == 1
    async with razorpay.shop.sessions() as session:
        assert (
            await session.scalar(
                select(func.count())
                .select_from(CustomerMessageAIJob)
                .where(CustomerMessageAIJob.state.in_(["queued", "running"]))
            )
        ) == 0
        assert await session.scalar(select(func.count()).select_from(CustomerMessageReading)) >= 2
