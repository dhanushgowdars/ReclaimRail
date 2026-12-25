"""One polite reminder, only while it is safe and wanted. Runs against PostgreSQL.

The story starts at 20:30 in India. The first message leaves at once, so the reminder is
due at 02:33 and waits for 09:00 the next morning, minute 750.
"""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import timedelta
from types import SimpleNamespace
from typing import cast
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from app.db.models.contact_permission import ContactPermission
from app.db.models.payment import PaymentAttempt
from app.db.models.recovery import RecoveryAction, RecoveryAuditEvent, RecoveryCase
from app.db.models.webhook import WebhookEvent
from app.domain.recovery import DEFAULT_REMINDER_POLICY, ContactHoursPolicy, RecoveryChannel
from app.integrations.razorpay.orders import (
    RazorpayOrderPayment,
    RazorpayOrderProvider,
    RazorpayOrderProviderError,
)
from app.integrations.razorpay.payment_customers import RazorpayPaymentCustomerProvider
from app.integrations.razorpay.payment_link_notifications import (
    RazorpayPaymentLinkNotificationError,
    RazorpayPaymentLinkNotificationProvider,
)
from app.services.contact_permission_service import (
    ContactAnswerError,
    ContactKey,
    record_operator_answer,
)
from app.services.pre_contact_check import Clock, PreContactProviders
from app.services.recovery_action_batch import run_recovery_action_batch
from app.services.recovery_message_batch import (
    RecoveryMessageBatchResult,
    run_recovery_message_batch,
)
from app.services.recovery_reminder_service import (
    RecoveryReminderBatchResult,
    ReminderProviders,
    run_recovery_reminder_batch,
)
from app.services.recovery_stop_service import release_recovery_stop
from tests.test_purchase_recovery_integration import AMOUNT, KEY, Shop, at, run_intake, shop
from tests.test_safe_core_integration import stop

__all__ = ["shop"]

MORNING = 750
PHONE = "+919876543210"


class WorkerDied(BaseException):
    """The process disappears. Nothing after this line runs."""


@dataclass
class Razorpay:
    """What Razorpay would say about orders, contacts and messages."""

    shop: Shop
    phone: str | None = PHONE
    payments: tuple[RazorpayOrderPayment, ...] = ()
    orders_fail: bool = False
    # Razorpay leaves out a payment that it told us about before.
    hides_known_payments: bool = False
    asked: list[str] = field(default_factory=list)
    before_orders: Callable[[], Awaitable[None]] | None = None
    sent: list[str] = field(default_factory=list)
    send_problem: BaseException | None = None
    before_contact: Callable[[], Awaitable[None]] | None = None
    # None: messages leave at any hour, as in the simulations.
    hours: ContactHoursPolicy | None = None

    async def fetch_order_payments(self, order_id: str) -> tuple[RazorpayOrderPayment, ...]:
        self.asked.append(order_id)
        if self.before_orders is not None:
            hook, self.before_orders = self.before_orders, None
            await hook()
        if self.orders_fail:
            raise RazorpayOrderProviderError("unavailable", retryable=True)
        if self.hides_known_payments:
            return self.payments
        async with self.shop.sessions() as session:
            known = await session.execute(
                select(PaymentAttempt.provider_payment_id, PaymentAttempt.current_state).where(
                    PaymentAttempt.provider_order_id == order_id
                )
            )
        return (*(payment(name, state, order_id) for name, state in known), *self.payments)

    async def fetch_payment_customer(self, payment_id: str) -> SimpleNamespace:
        if self.before_contact is not None:
            hook, self.before_contact = self.before_contact, None
            await hook()
        return SimpleNamespace(contact=self.phone, email="void@razorpay.com")

    async def send_notification(self, *, payment_link_id: str, medium: object) -> None:
        self.sent.append(payment_link_id)
        if self.send_problem is not None:
            raise self.send_problem

    async def messages(
        self, minute: float, *, key: ContactKey | None = KEY, clock: Clock | None = None
    ) -> RecoveryMessageBatchResult:
        return await run_recovery_message_batch(
            self.shop.sessions,
            customer_provider=cast(RazorpayPaymentCustomerProvider, self),
            notification_provider=cast(RazorpayPaymentLinkNotificationProvider, self),
            payment_providers=PreContactProviders(
                links=self.shop.links.provider, orders=cast(RazorpayOrderProvider, self)
            ),
            clock=clock,
            reference_time=at(minute),
            batch_size=100,
            contact_key=key,
            reminder_policy=DEFAULT_REMINDER_POLICY,
            contact_hours=self.hours,
        )

    async def reminders(
        self, minute: float, *, key: ContactKey | None = KEY, clock: Clock | None = None
    ) -> RecoveryReminderBatchResult:
        result = await run_recovery_reminder_batch(
            self.shop.sessions,
            providers=ReminderProviders(
                links=self.shop.links.provider,
                orders=cast(RazorpayOrderProvider, self),
                customers=cast(RazorpayPaymentCustomerProvider, self),
                notifications=cast(RazorpayPaymentLinkNotificationProvider, self),
            ),
            clock=clock,
            reference_time=at(minute),
            batch_size=100,
            contact_key=key,
            contact_hours=self.hours,
        )
        assert result.failed_case_ids == []
        return result

    async def link_is_ready(self) -> UUID:
        """A failed payment and a link. The first message is due."""
        await self.shop.webhook("a", "failed", 0)
        await self.shop.allow_contact()
        (case_id,) = await run_intake(self.shop, 2)
        await run_recovery_action_batch(
            self.shop.sessions, provider=self.shop.links.provider, reference_time=at(2)
        )
        return case_id

    async def first_message(self) -> UUID:
        """A failed payment, a link and one accepted message."""
        case_id = await self.link_is_ready()
        await self.messages(3)
        assert len(self.sent) == 1
        return case_id


@pytest.fixture
def razorpay(shop: Shop) -> Razorpay:  # noqa: F811
    return Razorpay(shop)


def payment(name: str, status: str, order_id: str = "order_x") -> RazorpayOrderPayment:
    return RazorpayOrderPayment.model_validate(
        {
            "id": name if name.startswith("pay_") else f"pay_{name}",
            "amount": AMOUNT,
            "currency": "INR",
            "status": status,
            "order_id": order_id,
            "method": "upi",
            "created_at": int(at(100).timestamp()),
        }
    )


async def state(shop: Shop, case_id: UUID) -> tuple[str | None, str | None]:  # noqa: F811
    case = await shop.case(case_id)
    return case.reminder_status, case.reminder_reason


async def answer(
    shop: Shop,  # noqa: F811
    case_id: UUID,
    *,
    granted: bool,
    minute: float,
    key: ContactKey | None = KEY,
) -> None:
    async with shop.sessions.begin() as session:
        await record_operator_answer(
            session,
            recovery_case_id=case_id,
            granted=granted,
            channel=RecoveryChannel.SMS if granted else None,
            operator_id="Asha",
            reason="Customer phoned the shop",
            recorded_at=at(minute),
            key=key,
        )
    # The database stamps real time; the story plays in the past.
    async with shop.sessions.begin() as session:
        await session.execute(
            update(RecoveryCase).where(RecoveryCase.id == case_id).values(updated_at=at(minute - 5))
        )


@pytest.mark.asyncio
async def test_one_reminder_goes_out_in_the_morning_for_the_same_link(razorpay: Razorpay) -> None:
    case_id = await razorpay.first_message()
    case = await razorpay.shop.case(case_id)
    assert (case.reminder_status, case.reminder_due_at) == ("waiting", at(MORNING))

    assert (await razorpay.reminders(MORNING - 1)).checked == 0
    assert (await razorpay.reminders(MORNING)).sent == 1
    for minute in (MORNING + 1, MORNING + 600, MORNING + 5000):
        assert (await razorpay.reminders(minute)).checked == 0

    (link_id,) = razorpay.shop.links.links
    assert razorpay.sent == [link_id, link_id]
    assert razorpay.shop.links.calls.count("create") == 1
    case = await razorpay.shop.case(case_id)
    assert (case.status, case.reminder_status, case.reminder_reason) == ("waiting", "sent", None)
    async with razorpay.shop.sessions() as session:
        reminder = (
            await session.scalars(
                select(RecoveryAction).where(
                    RecoveryAction.recovery_case_id == case_id,
                    RecoveryAction.reminder_of_action_id.is_not(None),
                )
            )
        ).one()
        events = list(
            await session.scalars(
                select(RecoveryAuditEvent.event_type).where(
                    RecoveryAuditEvent.recovery_case_id == case_id,
                    RecoveryAuditEvent.event_type.startswith("reminder."),
                )
            )
        )
    assert reminder.status == "succeeded"
    assert PHONE not in str(reminder.recipient_fingerprints)
    assert sorted(events) == ["reminder.sent", "reminder.started"]


async def pays_on_the_order(razorpay: Razorpay, case_id: UUID) -> None:
    await razorpay.shop.webhook("b", "captured", 100)


async def says_stop(razorpay: Razorpay, case_id: UUID) -> None:
    await answer(razorpay.shop, case_id, granted=False, minute=100)


async def link_expires(razorpay: Razorpay, case_id: UUID) -> None:
    (link,) = razorpay.shop.links.links.values()
    link["status"] = "expired"


async def has_no_phone(razorpay: Razorpay, case_id: UUID) -> None:
    razorpay.phone = None


async def disputes_the_payment(razorpay: Razorpay, case_id: UUID) -> None:
    async with razorpay.shop.sessions.begin() as session:
        session.add(
            WebhookEvent(
                id=uuid4(),
                provider="razorpay",
                provider_event_id=f"evt_{uuid4().hex}",
                event_type="payment.dispute.created",
                account_id=razorpay.shop.account_id,
                provider_created_at=at(100),
                payload={
                    "payload": {
                        "dispute": {"entity": {"payment_id": razorpay.shop.payment_id("a")}}
                    }
                },
                payload_sha256=uuid4().hex * 2,
                processing_status="processed",
                delivery_count=1,
                first_received_at=at(100),
                last_received_at=at(100),
            )
        )


async def case_is_closed(razorpay: Razorpay, case_id: UUID) -> None:
    async with razorpay.shop.sessions.begin() as session:
        await session.execute(
            update(RecoveryCase)
            .where(RecoveryCase.id == case_id)
            .values(status="cancelled", closed_at=at(100), close_reason="test")
        )


async def link_ends_in_an_hour(razorpay: Razorpay, case_id: UUID) -> None:
    async with razorpay.shop.sessions.begin() as session:
        await session.execute(
            update(RecoveryAction)
            .where(
                RecoveryAction.recovery_case_id == case_id,
                RecoveryAction.action_type == "create_payment_link",
            )
            .values(provider_action_expires_at=at(MORNING + 60))
        )


async def link_is_newer_than_the_message(razorpay: Razorpay, case_id: UUID) -> None:
    async with razorpay.shop.sessions.begin() as session:
        await session.execute(
            update(RecoveryAction)
            .where(
                RecoveryAction.recovery_case_id == case_id,
                RecoveryAction.action_type == "create_payment_link",
            )
            .values(completed_at=at(30))
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (link_is_newer_than_the_message, "link_not_active"),
        (pays_on_the_order, "purchase_paid"),
        (says_stop, "permission_withdrawn"),
        (link_expires, "link_not_active"),
        (link_ends_in_an_hour, "link_ends_soon"),
        (has_no_phone, "no_contact_details"),
        (disputes_the_payment, "dispute_reported"),
        (case_is_closed, "case_closed"),
    ],
)
async def test_a_reason_that_stays_ends_the_reminder(
    razorpay: Razorpay, change: Callable[[Razorpay, UUID], Awaitable[None]], reason: str
) -> None:
    case_id = await razorpay.first_message()
    await change(razorpay, case_id)

    assert (await razorpay.reminders(MORNING)).sent == 0
    assert await state(razorpay.shop, case_id) == ("skipped", reason)
    assert (await razorpay.reminders(MORNING + 600)).checked == 0
    assert len(razorpay.sent) == 1


async def razorpay_is_down(razorpay: Razorpay, case_id: UUID) -> Callable[[], Awaitable[None]]:
    razorpay.orders_fail = True

    async def end() -> None:
        razorpay.orders_fail = False

    return end


async def payment_is_authorized(razorpay: Razorpay, case_id: UUID) -> Callable[[], Awaitable[None]]:
    razorpay.payments = (payment("late", "authorized"),)

    async def end() -> None:
        razorpay.payments = (payment("late", "failed"),)

    return end


async def recovery_is_stopped(razorpay: Razorpay, case_id: UUID) -> Callable[[], Awaitable[None]]:
    stop_id = await stop(razorpay.shop, razorpay.shop.account_id, 100)

    async def end() -> None:
        async with razorpay.shop.sessions.begin() as session:
            await release_recovery_stop(
                session, stop_id=stop_id, reason="ok", released_by="Asha", released_at=at(MORNING)
            )

    return end


async def person_is_needed(razorpay: Razorpay, case_id: UUID) -> Callable[[], Awaitable[None]]:
    async def put(status: str) -> None:
        async with razorpay.shop.sessions.begin() as session:
            await session.execute(
                update(RecoveryCase).where(RecoveryCase.id == case_id).values(status=status)
            )

    await put("escalated")
    return lambda: put("waiting")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (razorpay_is_down, "razorpay_unavailable"),
        (payment_is_authorized, "payment_being_checked"),
        (recovery_is_stopped, "rules_refused"),
        (person_is_needed, "waiting_for_person"),
    ],
)
async def test_a_reason_that_may_pass_only_postpones_it(
    razorpay: Razorpay,
    change: Callable[[Razorpay, UUID], Awaitable[Callable[[], Awaitable[None]]]],
    reason: str,
) -> None:
    case_id = await razorpay.first_message()
    end = await change(razorpay, case_id)

    for minute in (MORNING, MORNING + 15, MORNING + 30):
        assert (await razorpay.reminders(minute)).postponed == 1
        assert await state(razorpay.shop, case_id) == ("waiting", reason)
    assert len(razorpay.sent) == 1
    async with razorpay.shop.sessions() as session:
        assert (
            await session.scalar(
                select(func.count()).where(
                    RecoveryAuditEvent.recovery_case_id == case_id,
                    RecoveryAuditEvent.event_type == "reminder.postponed",
                )
            )
            == 1
        )

    await end()
    assert (await razorpay.reminders(MORNING + 45)).sent == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("what", ["pays", "says stop"])
async def test_a_change_while_razorpay_is_being_asked_stops_the_reminder(
    razorpay: Razorpay, what: str
) -> None:
    case_id = await razorpay.first_message()

    async def meanwhile() -> None:
        if what == "pays":
            await razorpay.shop.webhook("b", "captured", MORNING)
        else:
            await answer(razorpay.shop, case_id, granted=False, minute=MORNING)

    razorpay.before_contact = meanwhile
    assert (await razorpay.reminders(MORNING)).sent == 0
    assert len(razorpay.sent) == 1
    assert (await state(razorpay.shop, case_id))[0] in {"skipped", "waiting"}
    assert (await razorpay.reminders(MORNING + 15)).sent == 0
    assert (await state(razorpay.shop, case_id))[0] == "skipped"


@pytest.mark.asyncio
async def test_a_stop_during_the_first_message_stops_that_message_too(razorpay: Razorpay) -> None:
    async def meanwhile() -> None:
        async with razorpay.shop.sessions() as session:
            case_id = await session.scalar(
                select(RecoveryCase.id).where(
                    RecoveryCase.purchase_id == (await razorpay.shop.purchase()).id
                )
            )
        assert case_id is not None
        await answer(razorpay.shop, case_id, granted=False, minute=3)

    razorpay.before_contact = meanwhile
    with pytest.raises(AssertionError):
        await razorpay.first_message()
    assert razorpay.sent == []


@pytest.mark.asyncio
async def test_two_workers_send_one_reminder(razorpay: Razorpay) -> None:
    await razorpay.first_message()
    results = await asyncio.gather(*(razorpay.reminders(MORNING) for _ in range(4)))
    assert sum(item.sent for item in results) == 1
    assert len(razorpay.sent) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("problem", "reason"),
    [
        (
            RazorpayPaymentLinkNotificationError("no", retryable=False, status_code=400),
            "message_not_accepted",
        ),
        (RazorpayPaymentLinkNotificationError("late", retryable=True), "delivery_unknown"),
        (WorkerDied(), "delivery_unknown"),
    ],
)
async def test_a_reminder_is_tried_once_whatever_happens(
    razorpay: Razorpay, problem: BaseException, reason: str
) -> None:
    case_id = await razorpay.first_message()
    razorpay.send_problem = problem
    if isinstance(problem, WorkerDied):
        with pytest.raises(WorkerDied):
            await razorpay.reminders(MORNING)
    else:
        assert (await razorpay.reminders(MORNING)).not_accepted == 1
    razorpay.send_problem = None

    for minute in (MORNING + 20, MORNING + 60):
        await razorpay.messages(minute)
        await razorpay.reminders(minute)
    assert len(razorpay.sent) == 2
    assert await state(razorpay.shop, case_id) == ("skipped", reason)
    assert (await razorpay.shop.case(case_id)).status == "waiting"


@pytest.mark.asyncio
@pytest.mark.parametrize("handed_over", [True, False])
async def test_a_first_message_cut_off_by_a_crash_is_settled(
    razorpay: Razorpay, handed_over: bool
) -> None:
    """Before this, the case stayed "executing" for ever."""

    async def die() -> None:
        raise WorkerDied

    if handed_over:
        razorpay.send_problem = WorkerDied()
    else:
        razorpay.before_contact = die
    with pytest.raises(WorkerDied):
        await razorpay.first_message()
    razorpay.send_problem = None
    (case_id,) = await run_intake(razorpay.shop, 4)
    assert (await razorpay.shop.case(case_id)).status == "executing"

    await razorpay.messages(20)

    # It may have arrived, so it is never sent again. Otherwise it is sent now.
    assert len(razorpay.sent) == 1
    case = await razorpay.shop.case(case_id)
    assert (case.status, case.reminder_status) == ("waiting", "waiting")
    await razorpay.messages(40)
    assert len(razorpay.sent) == 1


@pytest.mark.asyncio
async def test_a_stop_covers_the_same_person_on_every_purchase(razorpay: Razorpay) -> None:
    """The next failed payment of someone who said stop leads to no message."""
    shop = razorpay.shop  # noqa: F811
    case_id = await razorpay.first_message()
    await answer(shop, case_id, granted=False, minute=10)

    async def another_customer_order(phone: str) -> Razorpay:
        other = Shop(
            sessions=shop.sessions, account_id=shop.account_id, order_id=f"order_{uuid4().hex}"
        )
        razorpay = Razorpay(other, phone=phone)
        try:
            await razorpay.first_message()
        except AssertionError:
            assert razorpay.sent == []
        finally:
            other.account_id = "the first shop cleans up the shared account"
            await other.cleanup()
        return razorpay

    # The same number written another way is the same person.
    assert (await another_customer_order("098765 43210")).sent == []
    assert len((await another_customer_order("+919811111111")).sent) == 1


@pytest.mark.asyncio
async def test_without_the_key_nobody_is_contacted(
    razorpay: Razorpay,
) -> None:
    case_id = await razorpay.first_message()
    assert (await razorpay.reminders(MORNING, key=None)).sent == 0
    assert await state(razorpay.shop, case_id) == ("skipped", "permission_cannot_be_checked")


@pytest.mark.asyncio
async def test_a_stop_under_an_older_key_stops_everyone(razorpay: Razorpay) -> None:
    case_id = await razorpay.first_message()
    async with razorpay.shop.sessions.begin() as session:
        session.add(
            ContactPermission(
                account_id=razorpay.shop.account_id,
                contact_fingerprint="a" * 64,
                fingerprint_key_id="0" * 16,
                decision="withdrawn",
                source="operator",
                evidence="Recorded with the old key",
                recorded_by="Asha",
                recorded_at=at(10),
            )
        )
    assert (await razorpay.reminders(MORNING)).sent == 0
    assert await state(razorpay.shop, case_id) == ("skipped", "permission_cannot_be_checked")


@pytest.mark.asyncio
async def test_no_permission_means_no_link_and_a_later_yes_starts_recovery(
    razorpay: Razorpay,
) -> None:
    shop = razorpay.shop  # noqa: F811
    await shop.webhook("a", "failed", 0)
    (case_id,) = await run_intake(shop, 2)
    case = await shop.case(case_id)
    assert (case.status, case.customer_contact_allowed) == ("waiting", False)
    with pytest.raises(ContactAnswerError):
        await answer(shop, case_id, granted=True, minute=5, key=None)

    await answer(shop, case_id, granted=True, minute=5)
    await run_intake(shop, 6)
    await run_recovery_action_batch(
        shop.sessions, provider=shop.links.provider, reference_time=at(6)
    )
    await razorpay.messages(7)
    assert len(razorpay.sent) == 1


@pytest.mark.asyncio
async def test_a_yes_in_the_order_does_not_undo_a_stop(razorpay: Razorpay) -> None:
    shop = razorpay.shop  # noqa: F811
    await shop.webhook("a", "failed", 0)
    (case_id,) = await run_intake(shop, 2)
    await answer(shop, case_id, granted=False, minute=3)
    await shop.allow_contact(4)
    await run_intake(shop, 5)
    assert (await shop.case(case_id)).status == "waiting"

    await answer(shop, case_id, granted=True, minute=6)
    await run_intake(shop, 7)
    assert (await shop.case(case_id)).status == "ready"


@pytest.mark.asyncio
async def test_recovery_without_permission_ends_after_a_day(razorpay: Razorpay) -> None:
    shop = razorpay.shop  # noqa: F811
    await shop.webhook("a", "failed", 0)
    (case_id,) = await run_intake(shop, 2)
    await run_intake(shop, 2 + 24 * 60 - 1)
    assert (await shop.case(case_id)).status == "waiting"
    await run_intake(shop, 2 + 24 * 60)
    case = await shop.case(case_id)
    assert (case.status, case.close_reason) == ("exhausted", "no_contact_permission")
    assert shop.links.calls == []


@pytest.mark.asyncio
async def test_the_database_refuses_a_second_reminder(razorpay: Razorpay) -> None:
    case_id = await razorpay.first_message()
    await razorpay.reminders(MORNING)
    async with razorpay.shop.sessions.begin() as session:
        case = await session.get_one(RecoveryCase, case_id)
        case.reminder_status, case.reminder_due_at = "waiting", at(MORNING) + timedelta(minutes=5)
        case.reminder_reason = None
    # The contact limit already says no. Take that away too and the database still refuses.
    result = await razorpay.reminders(MORNING + 10)
    assert result.sent == 0
    assert (await state(razorpay.shop, case_id)) == ("skipped", "contact_limit_reached")
    async with razorpay.shop.sessions() as session:
        reminder = (
            await session.scalars(
                select(RecoveryAction).where(
                    RecoveryAction.recovery_case_id == case_id,
                    RecoveryAction.reminder_of_action_id.is_not(None),
                )
            )
        ).one()
        values = {
            column.key: getattr(reminder, column.key)
            for column in RecoveryAction.__table__.columns
            if column.key not in {"id", "sequence_number", "idempotency_key"}
        }
        session.add(
            RecoveryAction(id=uuid4(), sequence_number=99, idempotency_key="another", **values)
        )
        with pytest.raises(IntegrityError):
            await session.flush()
