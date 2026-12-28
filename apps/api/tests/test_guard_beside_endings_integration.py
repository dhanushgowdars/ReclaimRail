"""B3 and C3 together on the real records: the guard and promises beside endings, the queue of
exceptions and abandoned orders. Neither calls the other yet. A later batch joins them.
"""

from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db.models.customer_message import CustomerMessage
from app.domain.abandoned.rules import CheckoutState
from app.domain.customer_messages.ai_modes import AIMode
from app.domain.customer_messages.baseline import read_by_rules
from app.domain.customer_messages.claims import ClaimKind
from app.domain.exceptions.rules import ExceptionReason
from app.domain.guard.verdict import GuardReason, IntendedAction, Verdict
from app.domain.promises.promise import Promise, PromiseReason, PromiseState
from app.domain.purchase_endings.late_payments import LatePaymentReason
from app.domain.purchase_endings.reports import StopReason
from app.domain.recovery.models import RecoveryChannel
from app.services.abandoned_checkout_service import AbandonedInMemory
from app.services.collect_guard_service import PurchaseName, Question
from app.services.customer_message_service import resolve_customer_message
from app.services.exception_queue_service import ShadowAnswersInMemory
from app.services.payment_promise_service import (
    PaymentPromises,
    PromiseMessage,
    PromisesInMemory,
    StoredPayments,
)
from app.services.purchase_ending_service import PurchaseReportsInMemory, look_for_late_payments
from tests.purchase_status_entry import entry
from tests.test_collect_guard_integration import Clock, ask, everything, guard_of, hold_from, ready
from tests.test_customer_message_integration import say
from tests.test_exceptions_and_endings_integration import SECRET, look, look_for, stop_of, told
from tests.test_order_registration_integration import Orders, orders, register
from tests.test_payment_promises import reading, three
from tests.test_purchase_recovery_integration import Shop, at, shop

__all__ = ["orders", "shop"]  # Shared fixtures.

STOP = "enough of this now, I will pay on 1st"
CHARGE, REMIND = IntendedAction.CHARGE, IntendedAction.SEND_REMINDER


@pytest.mark.asyncio
async def test_a_cancelled_purchase_needs_the_stop_check_beside_the_guard(
    shop: Shop, orders: Orders
) -> None:
    """The guard does not know the shop's reports yet. Whoever joins the two has to ask both."""
    await register(shop, orders.create(shop.order_id), 0)
    await orders.check(0.5)
    await ready(shop)
    reports = PurchaseReportsInMemory()
    client = TestClient(entry(reports, account_id=shop.account_id, secret=SECRET))
    assert told(client, shop, 1, "cancelled") == 202
    assert await stop_of(shop, reports) is StopReason.CANCELLED
    # The gap: alone, the guard sees nothing against it.
    assert (await ask(shop)).verdict is Verdict.ALLOW

    # The customer pays all the same. Both sides see it, each in its way.
    await shop.webhook("b", "captured", 4)
    async with shop.sessions() as session:
        late = await look_for_late_payments(session, store=reports, now=at(5))
    assert [item.reason for item in late.newly_open] == [LatePaymentReason.PAID_AND_CANCELLED]
    assert (await ask(shop, 5)).reason is GuardReason.ALREADY_PAID


@pytest.mark.asyncio
async def test_an_abandoned_order_gives_no_other_agent_a_permission(
    shop: Shop, orders: Orders
) -> None:
    await register(shop, orders.create(shop.order_id), 0)
    await orders.check(62)
    found = await look_for(shop, AbandonedInMemory(), 63)
    assert found.counts.states[CheckoutState.ABANDONED] >= 1
    for action in (CHARGE, REMIND):
        assert (await ask(shop, 63, action)).verdict is Verdict.WAIT


@pytest.mark.asyncio
async def test_the_queue_and_the_guard_agree_on_a_planned_step_and_an_open_message(
    shop: Shop,
) -> None:
    action_id = await shop.plan(await ready(shop), approval_threshold_minor=1)
    assert (await look(shop, ShadowAnswersInMemory(), 3, action_id)).person_decides
    assert (await ask(shop)).reason is GuardReason.ALREADY_RUNNING
    await say(shop, "I already paid", 3.5)
    before = await everything(shop)
    answer = await look(shop, ShadowAnswersInMemory(), 4, action_id)
    assert ExceptionReason.CUSTOMER_MESSAGE_OPEN in answer.shadow_reasons
    assert (await ask(shop, 4)).reason is GuardReason.MESSAGE_WAITS
    assert await everything(shop) == before


def question_of(shop: Shop) -> Question:
    return Question(
        shop.account_id, "agent", PurchaseName(shop.order_id), REMIND, RecoveryChannel.SMS
    )


async def promise_of(shop: Shop, promises: PaymentPromises, message_id: UUID) -> Promise:
    seen = reading(STOP, "I will pay on 1st", (ClaimKind.STOP_CONTACT, "enough of this"))
    promise = await promises.consider(
        PromiseMessage(message_id, shop.account_id, (await shop.purchase()).id, STOP, at(2)),
        by_rules=read_by_rules(STOP),
        answers=three(seen),
        mode=AIMode.SHADOW,
        now=at(2),
    )
    assert promise is not None
    return promise


@pytest.mark.asyncio
async def test_a_stop_that_only_a_reading_saw_waits_for_a_person_twice(shop: Shop) -> None:
    """The open acceptance blocker of AR-14, as far as it is protected and where that ends."""
    await ready(shop)
    await say(shop, STOP, 2)
    # 1. The written rules saw no stop, but they did not understand everything. All contact waits,
    #    with the AI off as well.
    assert (await ask(shop, action=REMIND)).reason is GuardReason.MESSAGE_WAITS

    promises = PaymentPromises(PromisesInMemory(), StoredPayments(shop.sessions))
    async with shop.sessions.begin() as session:
        message_id = (
            await session.scalars(
                select(CustomerMessage.id).where(CustomerMessage.account_id == shop.account_id)
            )
        ).one()
        promise = await promise_of(shop, promises, message_id)
        await resolve_customer_message(
            session,
            message_id=message_id,
            operator_id="asha",
            reason="read it",
            resolved_at=at(2.5),
        )
    # 2. That person is done with the message. The promise waits for a person too, and shows it.
    assert (promise.state, promise.noticed) == (
        PromiseState.NEEDS_PERSON,
        PromiseReason.STOP_FIRST,
    )
    guard = guard_of(shop, Clock(), promise_hold=hold_from(promises))
    question = question_of(shop)
    assert (await guard.ask(question)).reason is GuardReason.PROMISED

    # 3. Here the protection ends: if both overlook it, contact can go on. So a person has to be
    #    shown what was noticed, and how often this happens has to be measured, before activation.
    await promises.decide(
        promise.promise_id,
        account_id=shop.account_id,
        expected_version=promise.version,
        day=None,
        operator_id="asha",
        now=at(2.8),
    )
    assert (await guard.ask(question)).verdict is Verdict.ALLOW
