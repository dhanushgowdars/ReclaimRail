"""Nothing leaves before a fresh look at Razorpay. Runs against PostgreSQL.

The first message is due at minute 3. The reminder is checked by the same code, so the most
important cases run for both.
"""

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from datetime import datetime, timedelta
from typing import cast
from uuid import UUID

import pytest
from sqlalchemy import select, update

from app.db.models.payment import PaymentAttempt
from app.db.models.recovery import RecoveryAction, RecoveryAuditEvent, RecoveryCase
from app.integrations.razorpay.orders import RazorpayOrderProvider
from app.services.pre_contact_check import (
    EVIDENCE_MAX_AGE,
    KnownFacts,
    PreContactProblem,
    PreContactProviders,
    ask_razorpay,
    judge_answer,
    next_try,
)
from tests.test_purchase_recovery_integration import Shop, at, shop
from tests.test_recovery_reminder_integration import (
    MORNING,
    Razorpay,
    answer,
    disputes_the_payment,
    payment,
    razorpay,
    state,
)
from tests.test_safe_core_integration import stop

__all__ = ["razorpay", "shop"]

Change = Callable[[Razorpay, UUID], Awaitable[None]]


async def message_of(shop: Shop, case_id: UUID) -> RecoveryAction:  # noqa: F811
    async with shop.sessions() as session:
        return (
            await session.scalars(
                select(RecoveryAction).where(
                    RecoveryAction.recovery_case_id == case_id,
                    RecoveryAction.action_type == "send_recovery_message",
                    RecoveryAction.reminder_of_action_id.is_(None),
                )
            )
        ).one()


async def history(shop: Shop, case_id: UUID) -> list[tuple[str, str | None]]:  # noqa: F811
    async with shop.sessions() as session:
        events = await session.scalars(
            select(RecoveryAuditEvent)
            .where(
                RecoveryAuditEvent.recovery_case_id == case_id,
                RecoveryAuditEvent.event_type.startswith("action.recovery_message."),
            )
            .order_by(RecoveryAuditEvent.sequence_number)
        )
        return [
            (item.event_type.rsplit(".", 1)[1], item.event_data.get("reason")) for item in events
        ]


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["captured", "authorized", "refunded"])
async def test_a_payment_without_a_notice_stops_the_first_message(
    razorpay: Razorpay,  # noqa: F811
    status: str,
) -> None:
    case_id = await razorpay.link_is_ready()
    razorpay.payments = (payment("silent", status),)
    result = await razorpay.messages(3)

    assert (razorpay.sent, result.postponed, result.failures) == ([], 1, ())
    message = await message_of(razorpay.shop, case_id)
    assert (message.status, message.execute_after) == ("scheduled", at(8))
    assert message.execution_attempt_count == 0, "a message that was put off is no attempt"
    assert (message.delivery_started_at, message.last_error) == (
        None,
        "Not sent: payment_being_checked",
    )
    assert (await razorpay.messages(7)).discovered == 0

    razorpay.payments = ()
    assert (await razorpay.messages(8)).succeeded == 1
    assert await history(razorpay.shop, case_id) == [
        ("started", None),
        ("postponed", "payment_being_checked"),
        ("started", None),
        ("checked", None),
        ("succeeded", None),
    ]


@pytest.mark.asyncio
async def test_a_payment_on_a_second_known_order_stops_both_messages(
    razorpay: Razorpay,  # noqa: F811
) -> None:
    """The shop told us about the second order when a try on it failed. Then it was paid."""
    second = f"{razorpay.shop.order_id}_2"
    paid = payment("second_paid", "captured", second)

    async def fetch(order_id: str) -> tuple[object, ...]:
        found = await original(order_id)
        return (*found, paid) if order_id == second and silent_payment else found

    original, silent_payment = razorpay.fetch_order_payments, True
    razorpay.fetch_order_payments = fetch  # type: ignore[method-assign, assignment]
    case_id = await razorpay.link_is_ready()
    await razorpay.shop.webhook(
        "b",
        "failed",
        2.5,
        order_id=second,
        extra={"error_reason": "insufficient_funds", "notes": {"purchase_id": "P-1"}},
    )
    async with razorpay.shop.sessions.begin() as session:
        purchase_id = await session.scalar(
            select(PaymentAttempt.purchase_id).where(
                PaymentAttempt.provider_payment_id == razorpay.shop.payment_id("a")
            )
        )
        await session.execute(
            update(PaymentAttempt)
            .where(PaymentAttempt.provider_payment_id == razorpay.shop.payment_id("b"))
            .values(purchase_id=purchase_id)
        )
    await razorpay.messages(3)
    assert second in razorpay.asked
    assert (razorpay.sent, (await message_of(razorpay.shop, case_id)).status) == ([], "scheduled")

    silent_payment = False
    await razorpay.messages(8)
    assert len(razorpay.sent) == 1
    silent_payment = True
    assert (await razorpay.reminders(MORNING + 10)).sent == 0
    assert await state(razorpay.shop, case_id) == ("waiting", "payment_being_checked")


async def _razorpay_is_down(razorpay: Razorpay) -> None:  # noqa: F811
    razorpay.orders_fail = True


async def _a_known_payment_is_missing(razorpay: Razorpay) -> None:  # noqa: F811
    razorpay.hides_known_payments = True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("trouble", "reason"),
    [
        (_razorpay_is_down, "razorpay_unavailable"),
        (_a_known_payment_is_missing, "answer_incomplete"),
    ],
)
async def test_silence_and_half_answers_never_count_as_not_paid(
    razorpay: Razorpay,  # noqa: F811
    trouble: Callable[[Razorpay], Awaitable[None]],
    reason: str,
) -> None:
    case_id = await razorpay.link_is_ready()
    await trouble(razorpay)
    waits, now = [], 3.0
    for _ in range(6):
        assert (await razorpay.messages(now)).postponed == 1
        due = (await message_of(razorpay.shop, case_id)).execute_after
        assert due is not None
        waits.append((due - at(now)).total_seconds() / 60)
        now += waits[-1]
    assert waits == [5, 10, 20, 40, 60, 60]
    assert razorpay.sent == []

    # The link ends after 24 hours. Then a person sees the case, and nothing asks any more.
    async with razorpay.shop.sessions.begin() as session:
        await session.execute(
            update(RecoveryAction)
            .where(
                RecoveryAction.recovery_case_id == case_id,
                RecoveryAction.action_type == "create_payment_link",
            )
            .values(provider_action_expires_at=at(now + 30))
        )
    result = await razorpay.messages(now)
    assert (result.postponed, result.permanent_failures) == (0, 1)
    message, case = await message_of(razorpay.shop, case_id), await razorpay.shop.case(case_id)
    assert (message.status, message.last_error, case.status) == (
        "failed",
        f"Not sent: {reason}",
        "escalated",
    )
    asked = len(razorpay.asked)
    assert (await razorpay.messages(now + 600)).discovered == 0
    assert (len(razorpay.asked), razorpay.sent) == (asked, [])


@pytest.mark.asyncio
async def test_a_payment_without_an_order_can_never_be_called_checked(
    razorpay: Razorpay,  # noqa: F811
) -> None:
    case_id = await razorpay.link_is_ready()
    await razorpay.shop.webhook("b", "failed", 2.5, extra={"error_reason": "incorrect_pin"})
    async with razorpay.shop.sessions.begin() as session:
        await session.execute(
            update(PaymentAttempt)
            .where(PaymentAttempt.provider_payment_id == razorpay.shop.payment_id("b"))
            .values(provider_order_id=None)
        )
    await razorpay.messages(3)
    assert razorpay.sent == []
    assert (await message_of(razorpay.shop, case_id)).last_error == "Not sent: answer_incomplete"


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["expired", "cancelled"])
async def test_no_message_about_a_link_that_is_over(
    razorpay: Razorpay,  # noqa: F811
    status: str,
) -> None:
    case_id = await razorpay.link_is_ready()
    (link,) = razorpay.shop.links.links.values()
    link["status"] = status
    assert (await razorpay.messages(3)).permanent_failures == 1
    assert (razorpay.sent, (await razorpay.shop.case(case_id)).status) == ([], "escalated")
    assert (await history(razorpay.shop, case_id))[-1] == ("not_sent", "link_not_active")


async def _pays_with_a_notice(razorpay: Razorpay, case_id: UUID) -> None:  # noqa: F811
    await razorpay.shop.webhook("b", "captured", 3)


async def _tries_again_and_fails(razorpay: Razorpay, case_id: UUID) -> None:  # noqa: F811
    await razorpay.shop.webhook("b", "failed", 3, extra={"error_reason": "incorrect_pin"})


async def _says_stop(razorpay: Razorpay, case_id: UUID) -> None:  # noqa: F811
    await answer(razorpay.shop, case_id, granted=False, minute=3)


async def _operator_stops(razorpay: Razorpay, case_id: UUID) -> None:  # noqa: F811
    await stop(razorpay.shop, None, 3)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    [
        _pays_with_a_notice,
        _tries_again_and_fails,
        _says_stop,
        _operator_stops,
        disputes_the_payment,
    ],
)
async def test_a_change_while_razorpay_is_asked_stops_the_first_message(
    razorpay: Razorpay,  # noqa: F811
    change: Change,
) -> None:
    case_id = await razorpay.link_is_ready()
    razorpay.before_orders = lambda: change(razorpay, case_id)
    await razorpay.messages(3)
    assert (razorpay.before_orders, razorpay.sent) == (None, [])
    assert (await message_of(razorpay.shop, case_id)).delivery_started_at is None


def _ticking(*minutes_and_seconds: tuple[float, float]) -> Callable[[], datetime]:
    times: Iterator[datetime] = iter(
        [at(minute) + timedelta(seconds=seconds) for minute, seconds in minutes_and_seconds]
    )
    last = at(minutes_and_seconds[-1][0]) + timedelta(seconds=minutes_and_seconds[-1][1])
    return lambda: next(times, last)


@pytest.mark.asyncio
@pytest.mark.parametrize(("seconds", "sent"), [(10, 1), (10.001, 0)])
async def test_an_old_answer_is_not_used(
    razorpay: Razorpay,  # noqa: F811
    seconds: float,
    sent: int,
) -> None:
    case_id = await razorpay.link_is_ready()
    # The turn starts, Razorpay is asked, and then the message would leave.
    await razorpay.messages(3, clock=_ticking((3, 0), (3, 1), (3, 1 + seconds)))
    assert len(razorpay.sent) == sent
    message = await message_of(razorpay.shop, case_id)
    if sent:
        # The real moment is stored, not the moment at which the batch started.
        assert message.delivery_started_at == at(3) + timedelta(seconds=1 + seconds)
        assert (
            await razorpay.reminders(
                MORNING + 5, clock=_ticking((MORNING + 5, 0), (MORNING + 5, 0), (MORNING + 5, 11))
            )
        ).sent == 0
        assert await state(razorpay.shop, case_id) == ("waiting", "razorpay_unavailable")
    else:
        assert message.last_error == "Not sent: answer_too_old"


@pytest.mark.asyncio
async def test_two_workers_send_one_first_message(razorpay: Razorpay) -> None:  # noqa: F811
    await razorpay.link_is_ready()
    await asyncio.gather(*(razorpay.messages(3) for _ in range(4)))
    assert len(razorpay.sent) == 1, "a second worker must neither send nor break its batch"


@pytest.mark.asyncio
async def test_a_crash_while_asking_sends_nothing_and_loses_nothing(
    razorpay: Razorpay,  # noqa: F811
) -> None:
    class WorkerDied(BaseException):
        pass

    async def die() -> None:
        raise WorkerDied

    case_id = await razorpay.link_is_ready()
    razorpay.before_orders = die
    with pytest.raises(WorkerDied):
        await razorpay.messages(3)
    assert razorpay.sent == []
    assert (await message_of(razorpay.shop, case_id)).status == "executing"
    for minute in (60, 61, 62):
        await razorpay.messages(minute)
    assert len(razorpay.sent) == 1


@pytest.mark.asyncio
async def test_a_slow_worker_cannot_send_after_another_one_took_over(
    razorpay: Razorpay,  # noqa: F811
) -> None:
    await razorpay.link_is_ready()

    async def others_finish_first() -> None:
        # The first worker is so slow that its claim ran out.
        for minute in (60, 61):
            await razorpay.messages(minute)

    razorpay.before_orders = others_finish_first
    result = await razorpay.messages(3)
    assert (len(razorpay.sent), result.succeeded, result.skipped) == (1, 0, 1)


@pytest.mark.asyncio
async def test_an_order_nobody_told_us_about_stays_invisible_and_we_say_so(
    razorpay: Razorpay,  # noqa: F811
) -> None:
    """The known limit. The history says how much was visible, not that nobody paid."""
    case_id = await razorpay.link_is_ready()
    await razorpay.messages(3)
    assert len(razorpay.sent) == 1
    assert set(razorpay.asked) == {razorpay.shop.order_id}
    async with razorpay.shop.sessions() as session:
        checked = (
            await session.scalars(
                select(RecoveryAuditEvent.event_data).where(
                    RecoveryAuditEvent.recovery_case_id == case_id,
                    RecoveryAuditEvent.event_type == "action.recovery_message.checked",
                )
            )
        ).one()
        due = await session.scalar(
            select(RecoveryCase.reminder_due_at).where(RecoveryCase.id == case_id)
        )
    assert (checked["visibility"], checked["orders_checked"]) == ("known_orders_only", 1)
    assert due == at(MORNING)


# ---- the rules without a database -----------------------------------------------------------

FACTS = KnownFacts(
    purchase_id=UUID(int=1), link_id="plink", link_expires_at=at(100), orders={"order": ()}
)


@pytest.mark.asyncio
async def test_a_razorpay_that_never_answers_is_given_up(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "app.services.pre_contact_check.EVIDENCE_MAX_AGE", timedelta(milliseconds=20)
    )

    class Silent:
        async def fetch_payment_link(self, link_id: str) -> None:
            await asyncio.sleep(30)

    silent = cast(RazorpayOrderProvider, Silent())
    answered = await ask_razorpay(
        PreContactProviders(links=cast(object, silent), orders=silent),  # type: ignore[arg-type]
        FACTS,
        clock=lambda: at(0),
    )
    assert answered.problem is PreContactProblem.RAZORPAY_UNAVAILABLE
    assert judge_answer(answered, FACTS, now=at(0)) is PreContactProblem.RAZORPAY_UNAVAILABLE


def test_waiting_never_goes_past_the_end_of_the_link() -> None:
    assert next_try(FACTS, times_before=0, now=at(0)) == at(5)
    assert next_try(FACTS, times_before=0, now=at(95)) is None
    assert next_try(FACTS, times_before=99, now=at(39)) == at(99)
    assert timedelta(seconds=10) == EVIDENCE_MAX_AGE
