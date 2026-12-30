"""Time left, the permission just before a letter, and what became of it (AR-01, AR-12, AR-14).

The real services against PostgreSQL. Razorpay and the shop are stand-ins in memory, so this is a
simulation and no evidence about Razorpay or about any letter.
"""

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import httpx2
import pytest
import pytest_asyncio
from sqlalchemy import select, text, update
from sqlalchemy.exc import IntegrityError

from app.api.routes import shop_letters
from app.api.routes.customer_messages import message_signature
from app.core.config import get_settings
from app.core.database import get_session_factory
from app.db.models.contact_permission import ContactPermission
from app.db.models.original_order import MerchantDelivery, ResumeSession
from app.db.models.recovery import (
    RecoveryAction,
    RecoveryApproval,
    RecoveryAuditEvent,
    RecoveryCase,
)
from app.domain.recovery import ContactHours, ContactHoursPolicy
from app.domain.recovery.original_order import PageAnswer
from app.domain.recovery.shop_letters import (
    OutcomeReceipt,
    OutcomeReport,
    PermissionAnswer,
    PermissionQuestion,
    permission_signature,
)
from app.integrations.shop_messages import ShopMessenger
from app.services.contact_permission_service import ContactKey, Recipient
from app.services.customer_message_service import MessageFinding
from app.services.original_order_address import lock_address
from app.services.recovery_action_batch import run_recovery_action_batch
from app.services.recovery_approval_service import (
    RecoveryApprovalDecision,
    decide_recovery_approval,
)
from app.services.recovery_limits import load_purchase_recovery_limits
from app.services.recovery_stop_service import activate_recovery_stop
from app.services.shop_delivery_service import _too_late_to_write
from app.services.shop_letter_service import LetterDesk, take_outcome
from app.webhook_main import create_webhook_app
from tests.test_a_possible_stop_holds_the_person_integration import (
    NOT_UNDERSTOOD,
    SAYS_PAID,
    read_by_a_person,
    unread,
)
from tests.test_customer_message_ai_integration import clean_queue, say
from tests.test_original_order_recovery_integration import (
    SHOP_SECRET,
    SHOP_URL,
    World,
    ready,
    reported,
)
from tests.test_original_order_recovery_integration import world as world
from tests.test_purchase_recovery_integration import KEY, at, shop

__all__ = ["clean_queue", "ready", "shop"]
pytestmark = pytest.mark.asyncio

SECOND = 1 / 60
# The address is made at minute 3, so it ends at minute 63.
LAST_MINUTE = 48


async def intents(world: World) -> list[MerchantDelivery]:
    async with world.shop.sessions() as session:
        return list(
            await session.scalars(
                select(MerchantDelivery)
                .where(
                    MerchantDelivery.account_id == world.shop.account_id,
                    MerchantDelivery.kind == "recovery.intent",
                )
                .order_by(MerchantDelivery.sequence)
            )
        )


async def contacts(world: World) -> int:
    async with world.shop.sessions() as session:
        limits = await load_purchase_recovery_limits(
            session,
            purchase_id=(await world.shop.purchase()).id,
            account_id=world.shop.account_id,
        )
    return limits.customer_message_count


async def ask(
    world: World,
    minute: float,
    *,
    event_id: UUID | None = None,
    account_id: str | None = None,
    hours: ContactHoursPolicy | None = None,
    key: Any = KEY,
) -> PermissionAnswer | None:
    question = PermissionQuestion(
        event_id=event_id or (await intents(world))[-1].id, question_id=uuid4()
    )
    answer = await LetterDesk(world.shop.sessions, world.rules, hours, key).may_write(
        question, account_id=account_id or world.shop.account_id, clock=lambda: at(minute)
    )
    assert answer is None or answer.question_id == question.question_id
    return answer


async def said(world: World, minute: float, **changes: Any) -> tuple[str, str | None]:
    answer = await ask(world, minute, **changes)
    assert answer is not None
    return answer.answer.value, answer.reason and answer.reason.value


async def tell(
    world: World,
    minute: float,
    outcome: str,
    reason: str | None = None,
    *,
    event_id: UUID | None = None,
    account_id: str | None = None,
) -> str | None:
    report = OutcomeReport.model_validate(
        {
            "event_id": event_id or (await intents(world))[0].id,
            "outcome": outcome,
            "reason": reason,
        }
    )
    async with world.shop.sessions.begin() as session:
        receipt: OutcomeReceipt | None = await take_outcome(
            session, report, account_id=account_id or world.shop.account_id, now=at(minute)
        )
    return receipt and receipt.status


async def history(world: World) -> list[tuple[str, dict[str, Any]]]:
    async with world.shop.sessions() as session:
        events = await session.scalars(
            select(RecoveryAuditEvent)
            .where(
                RecoveryAuditEvent.recovery_case_id == await world.case_id(),
                RecoveryAuditEvent.event_type.like("action.pay_address.letter%"),
            )
            .order_by(RecoveryAuditEvent.sequence_number)
        )
        return [
            (event.event_type.removeprefix("action.pay_address."), event.event_data)
            for event in events
        ]


# --- Fifteen minutes (AR-01). ---------------------------------------------------------------------


@pytest_asyncio.fixture
async def waiting(world: World) -> AsyncIterator[World]:
    """The address exists. The shop has not heard of it."""
    await world.intake(2)
    await world.execute(3)
    yield world


async def test_with_exactly_15_minutes_left_the_word_leaves(waiting: World) -> None:
    assert (await waiting.deliver(LAST_MINUTE)).confirmed == 1
    assert len(waiting.server.got) == 1


async def test_with_a_second_less_nobody_hears_of_the_address(waiting: World) -> None:
    assert (await waiting.deliver(LAST_MINUTE + SECOND)).held_back == 1
    assert waiting.server.got == []
    address, (delivery,) = await waiting.address(), await intents(waiting)
    assert (address.state, address.close_reason) == ("closed", "too_little_time")
    assert (delivery.status, delivery.attempt_count) == ("cancelled", 0)
    case = await waiting.shop.case(address.recovery_case_id)
    assert (case.last_customer_contact_at, await contacts(waiting)) == (None, 0)
    assert case.status not in ("escalated", "closed"), "the rules decide anew"

    # They do: a new address, and a full hour for the customer.
    await waiting.intake(60)
    await waiting.execute(61)
    assert (await waiting.deliver(62)).confirmed == 1
    assert (await waiting.address()).expires_at == at(121)
    assert await contacts(waiting) == 1


async def test_each_address_that_ends_like_this_was_a_try(waiting: World) -> None:
    minute = 3.0
    for _ in range(3):
        assert (await waiting.deliver(minute + 46)).held_back == 1
        minute += 60
        await waiting.intake(minute - 1)
        await waiting.execute(minute)
    assert len(await waiting.rows(ResumeSession)) == 3
    assert waiting.server.got == []


async def test_after_an_unknown_answer_the_repeats_end_but_not_the_address(waiting: World) -> None:
    waiting.server.mode = "silent"
    assert (await waiting.deliver(LAST_MINUTE - 1)).repeated == 1
    waiting.server.mode = "confirm"
    await waiting.deliver(LAST_MINUTE + 1)
    (delivery,) = await intents(waiting)
    assert (delivery.status, delivery.problem) == ("needs_person", "too_little_time")
    assert len(waiting.server.got) == 1 and await contacts(waiting) == 1
    # The customer may have the letter. So the address works until its end, and is the only one.
    for minute in (50, 60):
        await waiting.intake(minute)
        await waiting.execute(minute + 1)
        await waiting.deliver(minute + 2)
    assert len(await waiting.rows(ResumeSession)) == 1
    assert (await waiting.open(62.5)).answer is PageAnswer.OPEN


async def test_a_second_worker_leaves_a_running_try_alone(waiting: World) -> None:
    """One worker sends at exactly 15:00. Another one looks a second later, before the answer."""
    (delivery,) = await intents(waiting)
    answers = waiting.server.handle

    async def looks_meanwhile(request: httpx2.Request) -> httpx2.Response:
        now = at(LAST_MINUTE + SECOND)
        async with waiting.shop.sessions.begin() as session:
            assert delivery.resume_session_id is not None
            found = await lock_address(session, delivery.resume_session_id, now=now)
            assert found is not None
            await _too_late_to_write(session, found, delivery_id=delivery.id, now=now)
        return answers(request)

    waiting.server.handle = looks_meanwhile  # type: ignore[method-assign,assignment]
    assert (await waiting.deliver(LAST_MINUTE)).confirmed == 1
    (delivery,) = await intents(waiting)
    assert (delivery.status, delivery.problem) == ("confirmed", None)


async def test_an_address_needs_more_time_than_the_minimum() -> None:
    settings = get_settings().model_copy(
        update={
            "original_order_recovery_enabled": True,
            "original_order_address_minutes": 15,
            "original_order_minimum_minutes_left": 15,
        }
    )
    problem = "original_order_minimum_minutes_left must be shorter than the time of an address"
    assert problem in settings.original_order_problems()
    longer = settings.model_copy(update={"original_order_address_minutes": 16})
    assert problem not in longer.original_order_problems()


# --- May the shop write now? (AR-12) --------------------------------------------------------------


async def test_the_letter_of_a_counted_contact_may_leave_for_a_minute(ready: World) -> None:
    before = await ready.shop.case(await ready.case_id())
    assert await contacts(ready) == 1
    answer = await ask(ready, 5)
    assert answer is not None and answer.answer.value == "write"
    assert (answer.answered_at, answer.valid_until) == (at(5), at(6))
    # Asking changes nothing.
    after = await ready.shop.case(await ready.case_id())
    assert (after.version, after.updated_at) == (before.version, before.updated_at)
    assert await contacts(ready) == 1 and await history(ready) == []


@pytest.mark.parametrize(
    ("minute", "seconds"), [(47, 60), (47.5, 30), (48, 0), (48 + SECOND, None), (62, None)]
)
async def test_a_permission_never_reaches_into_the_last_15_minutes(
    ready: World, minute: float, seconds: int | None
) -> None:
    answer = await ask(ready, minute)
    assert answer is not None
    if seconds is None:
        assert (answer.answer.value, answer.reason) == ("do_not_write", "too_little_time")
        return
    assert answer.valid_until == at(minute) + timedelta(seconds=seconds)


@pytest.mark.parametrize(
    ("minute", "seconds"), [(28, 60), (29.5, 29), (30 - SECOND, 0), (30, None), (29.99, None)]
)
async def test_a_permission_never_reaches_beyond_the_contact_hours(
    ready: World, minute: float, seconds: int | None
) -> None:
    """The tests begin at 15:00 UTC, which is 20:30 in India. The hours there end at 21:00."""
    hours = ContactHoursPolicy(ContactHours("Asia/Kolkata", 9, 21))
    answer = await ask(ready, minute, hours=hours)
    assert answer is not None
    if seconds is None:
        assert (answer.answer.value, answer.reason) == ("do_not_write", "outside_contact_hours")
        return
    assert answer.valid_until == at(minute) + timedelta(seconds=seconds)


@pytest.mark.parametrize(
    ("hours", "now", "end"),
    [
        (ContactHours("Asia/Kolkata", 9, 21), "2026-08-26T10:00", "2026-08-26T15:30"),
        (ContactHours("UTC", 9, 24), "2026-08-26T23:59", "2026-08-27T00:00"),
        (ContactHours("UTC", 0, 24), "2026-08-26T10:00", None),
        # The clocks go back that night: the hours end at the wall clock of the shop.
        (ContactHours("Europe/Berlin", 0, 21), "2026-10-24T23:00", "2026-10-25T20:00"),
    ],
)
async def test_the_end_of_the_hours(hours: ContactHours, now: str, end: str | None) -> None:
    def utc(moment: str) -> datetime:
        return datetime.fromisoformat(moment).replace(tzinfo=UTC)

    assert hours.closes_at(utc(now)) == (utc(end) if end else None)


async def stopped_elsewhere(world: World) -> None:
    (person,) = Recipient(phone="+919999999999").fingerprints(KEY)
    async with world.shop.sessions.begin() as session:
        session.add(
            ContactPermission(
                account_id=world.shop.account_id,
                contact_fingerprint=person,
                fingerprint_key_id=KEY.key_id,
                decision="withdrawn",
                source="customer_message",
                evidence="another purchase",
                recorded_by="test",
                recorded_at=at(4.5),
            )
        )


async def yes_is_gone(world: World) -> None:
    async with world.shop.sessions.begin() as session:
        await session.execute(
            text("DELETE FROM contact_permissions WHERE account_id = :account"),
            {"account": world.shop.account_id},
        )


async def emergency(world: World) -> None:
    async with world.shop.sessions.begin() as session:
        await activate_recovery_stop(
            session,
            account_id=world.shop.account_id,
            reason=f"test {world.shop.account_id}",
            activated_by="test",
            activated_at=at(4.5),
        )


async def opened_and_reported(world: World) -> None:
    await world.open(4.5)
    await world.report("b", 4.6)


Change = Callable[[World], Awaitable[object]]
REFUSED: list[tuple[Change, str, str]] = [
    (lambda w: say(w.shop, "STOP", 4.5), "do_not_write", "customer_stopped"),
    (stopped_elsewhere, "do_not_write", "customer_stopped"),
    (yes_is_gone, "do_not_write", "no_permission"),
    (lambda w: w.shop.webhook("a", "captured", 4.5), "do_not_write", "paid"),
    (opened_and_reported, "do_not_write", "payment_on_its_way"),
    (
        lambda w: reported(w.shop, order_id=f"order_new{w.shop.order_id[-20:]}", minute=4.5),
        "do_not_write",
        "replaced",
    ),
    (lambda w: tell(w, 4.5, "written"), "do_not_write", "already_told"),
    (lambda w: unread(w.shop, NOT_UNDERSTOOD, 4.5), "ask_again", "message_unread"),
    (lambda w: say(w.shop, SAYS_PAID, 4.5), "ask_again", "on_hold"),
    (emergency, "ask_again", "on_hold"),
]


@pytest.mark.parametrize(("change", "answer", "reason"), REFUSED)
async def test_what_happened_since_the_word_left_stops_the_letter(
    ready: World, change: Change, answer: str, reason: str
) -> None:
    await change(ready)
    assert await said(ready, 5) == (answer, reason)
    # No answer of the desk writes anything down.
    assert (await ready.address()).close_reason is None


async def test_without_the_key_nobody_can_be_recognised(ready: World) -> None:
    assert await said(ready, 5, key=None) == ("do_not_write", "no_permission")
    assert await said(ready, 5, key=ContactKey(b"another key")) == ("do_not_write", "needs_person")


async def test_a_yes_of_a_person_that_was_taken_back(world: World) -> None:
    await world.intake(2, approval_threshold_minor=100)
    approval_id = await decided_yes(world)
    await run_recovery_action_batch(
        world.shop.sessions,
        provider=world.shop.links.provider,
        reference_time=at(3),
        original_order=world.rules,
        approval_threshold_minor=100,
    )
    assert (await world.deliver(4)).confirmed == 1
    # Used for this address, it counts as long as the address.
    assert await said(world, 5) == ("write", None)
    async with world.shop.sessions.begin() as session:
        await session.execute(
            update(RecoveryApproval)
            .where(RecoveryApproval.id == approval_id)
            .values(status="invalidated", invalidated_at=at(4.5), invalidation_reason="Taken back")
        )
    assert await said(world, 5) == ("do_not_write", "needs_person")


async def decided_yes(world: World) -> UUID:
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
        return approval.id


async def test_after_a_harmless_message_the_letter_may_leave(ready: World) -> None:
    message_id = await unread(ready.shop, NOT_UNDERSTOOD, 4.5)
    assert await said(ready, 5) == ("ask_again", "message_unread")
    await read_by_a_person(ready.shop, message_id, 6, MessageFinding.HARMLESS)
    assert await said(ready, 7) == ("write", None)


async def test_a_message_that_a_person_did_not_call_harmless(ready: World) -> None:
    message_id = await unread(ready.shop, NOT_UNDERSTOOD, 4.5)
    await read_by_a_person(ready.shop, message_id, 6)
    assert await said(ready, 7) == ("do_not_write", "needs_person")


async def test_an_unknown_event_and_a_foreign_shop_hear_nothing(waiting: World) -> None:
    event_id = (await intents(waiting))[0].id
    # It never left, so the shop cannot know it.
    assert await ask(waiting, 4) is None
    assert await tell(waiting, 4, "written") is None
    await waiting.deliver(4)
    for changes in ({"event_id": uuid4()}, {"account_id": "acc_other", "event_id": event_id}):
        assert await ask(waiting, 5, **changes) is None
        assert await tell(waiting, 5, "written", **changes) is None


# --- What became of the letter? (AR-14) -----------------------------------------------------------


@pytest.mark.parametrize("outcome", ["written", "unclear"])
async def test_a_letter_that_may_have_left_stays_a_contact(ready: World, outcome: str) -> None:
    assert await tell(ready, 5, outcome) == "accepted"
    assert [await tell(ready, minute, outcome) for minute in (6, 7)] == ["already_known"] * 2
    assert await history(ready) == [
        (
            f"letter_{outcome}",
            {
                "resume_session_id": str((await ready.address()).id),
                "reported_by": "shop",
                "reason": None,
                "counts_as_contact": True,
            },
        )
    ]
    assert await contacts(ready) == 1
    assert (await ready.shop.case(await ready.case_id())).last_customer_contact_at == at(4)
    assert (await ready.address()).state == "ready"
    for minute in (10, 40, 62):
        await ready.deliver(minute)
    assert len(ready.server.got) == 1


async def test_no_word_at_all_stays_a_contact(ready: World) -> None:
    await ready.look(64)
    await ready.intake(80)
    await ready.execute(81)
    await ready.deliver(82)
    assert (len(ready.server.got), await contacts(ready)) == (1, 1), "four hours between contacts"


async def test_a_letter_that_was_never_written_gives_the_contact_back_once(ready: World) -> None:
    before = await ready.shop.case(await ready.case_id())
    assert await tell(ready, 9, "not_written", "too_old") == "accepted"
    address, (delivery,) = await ready.address(), await intents(ready)
    assert (address.state, address.close_reason) == ("closed", "not_written")
    assert (delivery.status, delivery.outcome, delivery.returned_contact_at) == (
        "confirmed",
        "not_written",
        at(4),
    )
    case = await ready.shop.case(address.recovery_case_id)
    assert (await contacts(ready), case.last_customer_contact_at) == (0, None)
    assert case.version > before.version and case.next_action_at == at(24)
    # Who the customer is stays: a stop on another order still finds this one.
    async with ready.shop.sessions() as session:
        action = await session.get_one(RecoveryAction, address.recovery_action_id)
    assert action.delivery_started_at is None and action.recipient_fingerprints

    for minute in (10, 11):
        assert await tell(ready, minute, "not_written", "too_old") == "already_known"
    assert await contacts(ready) == 0
    assert (await ready.shop.case(address.recovery_case_id)).version == case.version
    assert [name for name, _ in await history(ready)] == ["letter_not_written"]

    # The rules decide anew, after a while and for one new letter only.
    await ready.intake(20)
    assert len(await ready.rows(ResumeSession)) == 1
    await ready.intake(25)
    await ready.execute(26)
    assert (await ready.deliver(27)).confirmed == 1
    first, second = await intents(ready)
    assert (first.id != second.id, await contacts(ready)) == (True, 1)
    assert await said(ready, 28) == ("write", None)
    assert await said(ready, 28, event_id=first.id) == ("do_not_write", "already_told")


async def test_letters_that_never_leave_end_after_three_tries(ready: World) -> None:
    minute = 4.0
    for number in range(1, 4):
        event_id = (await intents(ready))[-1].id
        assert await tell(ready, minute + 1, "not_written", "too_old", event_id=event_id)
        minute += 30
        await ready.intake(minute - 2)
        await ready.execute(minute - 1)
        await ready.deliver(minute)
        assert len(await intents(ready)) == min(number + 1, 3)
    assert await contacts(ready) == 0


async def test_an_address_that_somebody_opened_stays_and_counts(ready: World) -> None:
    assert (await ready.open(5)).answer is PageAnswer.OPEN
    assert await tell(ready, 6, "not_written", "too_old") == "accepted"
    assert (await ready.address()).state == "opened"
    assert await contacts(ready) == 1
    ((_, data),) = await history(ready)
    assert data["counts_as_contact"] is True


async def test_a_press_that_razorpay_could_not_answer_is_somebody_too(ready: World) -> None:
    """The page did not open. But who pressed has the link, so somebody was told."""
    ready.razorpay.broken = True
    assert (await ready.open(5)).answer is PageAnswer.CANNOT_CHECK
    ready.razorpay.broken = False
    assert await tell(ready, 6, "not_written", "too_old") == "accepted"
    address = await ready.address()
    assert (address.state, address.opened_at) == ("ready", None)
    assert await contacts(ready) == 1
    # No second letter, while they can use this one.
    await ready.intake(25)
    await ready.execute(26)
    await ready.deliver(27)
    assert len(await intents(ready)) == 1 == len(ready.server.got)


@pytest.mark.parametrize(
    ("first", "then"),
    [
        (("written", None), ("not_written", "too_old")),
        (("unclear", None), ("not_written", "too_old")),
        (("not_written", "too_old"), ("written", None)),
        (("not_written", "too_old"), ("unclear", None)),
        (("not_written", "too_old"), ("not_written", "paid")),
    ],
)
async def test_two_different_reports_never_free_a_second_letter(
    ready: World, first: tuple[str, str | None], then: tuple[str, str | None]
) -> None:
    event_id = (await intents(ready))[0].id
    assert await tell(ready, 5, *first) == "accepted"
    if first[0] == "not_written":
        # The next word is prepared already when the shop contradicts itself.
        await ready.intake(25)
        await ready.execute(26)
    for minute in (26.5, 26.6):
        assert await tell(ready, minute, *then, event_id=event_id) == "conflict"
    assert await tell(ready, 26.7, *first, event_id=event_id) == "already_known"
    (delivery, *_) = await intents(ready)
    assert (delivery.outcome, delivery.outcome_reason) == first, "the first word stays"
    assert delivery.outcome_conflict_at == at(26.5) and delivery.returned_contact_at is None
    names = [name for name, _ in await history(ready)]
    assert names.count("letter_reports_disagree") == 1

    assert await contacts(ready) == 1
    for minute in (27, 60, 90, 120):
        await ready.deliver(minute)
        await ready.look(minute + 1)
        await ready.intake(minute + 2)
        await ready.execute(minute + 3)
    assert len(ready.server.got) == 1
    if first[0] == "not_written":
        assert (await ready.shop.case(await ready.case_id())).status == "escalated"


async def test_a_contradiction_after_the_second_letter_counts_both(ready: World) -> None:
    event_id = (await intents(ready))[0].id
    await tell(ready, 5, "not_written", "too_old")
    await ready.intake(25)
    await ready.execute(26)
    assert (await ready.deliver(27)).confirmed == 1
    assert await tell(ready, 28, "written", event_id=event_id) == "conflict"
    assert await contacts(ready) == 2
    case = await ready.shop.case(await ready.case_id())
    assert (case.status, case.last_customer_contact_at) == ("escalated", at(27))
    assert await said(ready, 29) == ("do_not_write", "needs_person")


@pytest.mark.parametrize("outcome", [("written", None), ("not_written", "too_old")])
async def test_a_report_also_proves_that_the_word_arrived(
    waiting: World, outcome: tuple[str, str | None]
) -> None:
    """Our worker never got the answer of the shop."""
    waiting.server.mode = "silent"
    assert (await waiting.deliver(4)).repeated == 1
    assert await tell(waiting, 4.5, *outcome) == "accepted"
    (delivery,) = await intents(waiting)
    assert (delivery.status, delivery.confirmed_at) == ("confirmed", at(4.5))
    waiting.server.mode = "confirm"
    for minute in (6, 10, 30):
        await waiting.deliver(minute)
    assert len(waiting.server.got) == 1


async def test_a_report_after_the_last_try_needs_no_person_any_more(waiting: World) -> None:
    waiting.server.mode = "silent"
    minute = 4.0
    for pause in (1, 3, 5, 10, 15, 0):
        await waiting.deliver(minute)
        minute += pause + 0.1
    assert (await intents(waiting))[0].status == "needs_person"
    assert await tell(waiting, 45, "written") == "accepted"
    (delivery,) = await intents(waiting)
    assert (delivery.status, delivery.problem) == ("confirmed", None)


async def test_a_report_that_comes_during_the_try(waiting: World) -> None:
    """The shop writes and reports before our worker has stored its answer."""
    handle = waiting.server.handle

    class Transport(httpx2.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
            answer = handle(request)
            assert await tell(waiting, 4.1, "written") == "accepted"
            return answer

    result = await waiting.deliver(4, messenger=ShopMessenger(SHOP_URL, transport=Transport()))
    assert result.failed == 0
    (delivery,) = await intents(waiting)
    assert (delivery.status, delivery.outcome, delivery.confirmed_at) == (
        "confirmed",
        "written",
        at(4.1),
    )


async def test_two_workers_take_one_report(ready: World) -> None:
    answers = await asyncio.gather(
        *(tell(ready, 5, "not_written", "too_old") for _ in range(4)), return_exceptions=True
    )
    assert sorted(map(str, answers)) == ["accepted", *["already_known"] * 3]
    assert await contacts(ready) == 0 and len(await history(ready)) == 1


async def test_two_different_reports_at_once(ready: World) -> None:
    answers = await asyncio.gather(
        tell(ready, 5, "not_written", "too_old"), tell(ready, 5, "written")
    )
    assert sorted(map(str, answers)) == ["accepted", "conflict"]
    assert await contacts(ready) == 1


async def test_a_report_and_an_opening_at_once(ready: World) -> None:
    """Whichever comes first: an address that somebody uses is never taken back as unwritten."""
    page, receipt = await asyncio.gather(ready.open(5), tell(ready, 5, "not_written", "too_old"))
    address = await ready.address()
    assert receipt == "accepted"
    # The report can also come while Razorpay is asked. Then somebody is there already.
    assert (address.state, await contacts(ready)) in (
        [("opened", 1)] if page.answer is PageAnswer.OPEN else [("closed", 0), ("ready", 1)]
    )


async def test_the_database_keeps_the_first_word(ready: World) -> None:
    await tell(ready, 5, "unclear")
    for change in (
        {"outcome": "written"},
        {"outcome": None, "outcome_at": None},
        {"outcome_at": at(6)},
        {"returned_contact_at": at(4)},
        {"outcome": "not_written", "outcome_reason": "paid", "returned_contact_at": at(4)},
    ):
        with pytest.raises(IntegrityError):
            async with ready.shop.sessions.begin() as session:
                await session.execute(
                    update(MerchantDelivery)
                    .where(MerchantDelivery.account_id == ready.shop.account_id)
                    .values(**change)
                )


# --- The entry. -----------------------------------------------------------------------------------


@pytest_asyncio.fixture
async def client(
    ready: World, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[tuple[httpx2.AsyncClient, dict[str, Any]]]:
    """The service that the shop really calls. Its database and clock are those of the test."""
    monkeypatch.setenv(
        "RECLAIMRAIL_MERCHANT_MESSAGE_KEYS",
        json.dumps({ready.shop.account_id: SHOP_SECRET, "acc_other": "o" * 32}),
    )
    get_settings.cache_clear()
    application = create_webhook_app()
    state = {"minute": 5.0}
    desk = LetterDesk(ready.shop.sessions, ready.rules, None, KEY)
    application.dependency_overrides[shop_letters.get_letter_desk] = lambda: desk
    application.dependency_overrides[get_session_factory] = lambda: ready.shop.sessions
    application.dependency_overrides[shop_letters.get_clock] = lambda: lambda: at(state["minute"])
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=application), base_url="http://test"
    ) as found:
        yield found, state
    get_settings.cache_clear()


async def post(
    client: httpx2.AsyncClient, path: str, content: dict[str, Any], *, account: str, key: str
) -> httpx2.Response:
    body, stamp = json.dumps(content).encode(), str(int(datetime.now(UTC).timestamp()))
    return await client.post(
        path,
        content=body,
        headers={
            "X-ReclaimRail-Account": account,
            "X-ReclaimRail-Timestamp": stamp,
            "X-ReclaimRail-Signature": message_signature(
                key, account_id=account, timestamp=stamp, body=body
            ),
        },
    )


async def test_the_answer_is_signed_for_this_question(
    ready: World, client: tuple[httpx2.AsyncClient, dict[str, Any]]
) -> None:
    http, _ = client
    account = ready.shop.account_id
    question = {"event_id": str((await intents(ready))[0].id), "question_id": str(uuid4())}
    path = "/merchant/delivery-permission"
    answer = await post(http, path, question, account=account, key=SHOP_SECRET)
    assert answer.status_code == 200
    said = PermissionAnswer.model_validate_json(answer.content)
    assert (said.answer.value, str(said.question_id)) == ("write", question["question_id"])
    expected = permission_signature(
        SHOP_SECRET,
        account_id=account,
        question_id=said.question_id,
        timestamp=answer.headers["X-ReclaimRail-Timestamp"],
        body=answer.content,
    )
    assert answer.headers["X-ReclaimRail-Signature"] == expected

    assert (await post(http, path, question, account=account, key="x" * 32)).status_code == 401
    foreign = await post(http, path, question, account="acc_other", key="o" * 32)
    unknown = await post(
        http, path, question | {"event_id": str(uuid4())}, account=account, key=SHOP_SECRET
    )
    assert foreign.status_code == unknown.status_code == 404
    assert foreign.content == unknown.content
    wrong = await post(http, path, question | {"phone": "99"}, account=account, key=SHOP_SECRET)
    assert wrong.status_code == 422 and "99" not in wrong.text


async def test_the_entry_for_reports(
    ready: World, client: tuple[httpx2.AsyncClient, dict[str, Any]]
) -> None:
    http, _ = client
    account, path = ready.shop.account_id, "/merchant/delivery-outcome"
    report = {"event_id": str((await intents(ready))[0].id), "outcome": "written", "reason": None}
    assert (await post(http, path, report, account=account, key="x" * 32)).status_code == 401
    foreign = await post(http, path, report, account="acc_other", key="o" * 32)
    assert foreign.status_code == 404
    bad = await post(http, path, report | {"reason": "paid"}, account=account, key=SHOP_SECRET)
    assert bad.status_code == 422
    other = report | {"outcome": "not_written", "reason": "paid"}
    statuses = [
        (await post(http, path, each, account=account, key=SHOP_SECRET)).status_code
        for each in (report, report, other, report)
    ]
    assert statuses == [202, 200, 409, 200]
    # The contradiction stays on record although its answer was an error.
    assert (await intents(ready))[0].outcome_conflict_at is not None


async def test_without_the_switch_no_letter_is_permitted(
    ready: World, client: tuple[httpx2.AsyncClient, dict[str, Any]]
) -> None:
    http, _ = client
    http._transport.app.dependency_overrides.pop(shop_letters.get_letter_desk)  # type: ignore[attr-defined]
    question = {"event_id": str((await intents(ready))[0].id), "question_id": str(uuid4())}
    answer = await post(
        http,
        "/merchant/delivery-permission",
        question,
        account=ready.shop.account_id,
        key=SHOP_SECRET,
    )
    assert answer.status_code == 503
