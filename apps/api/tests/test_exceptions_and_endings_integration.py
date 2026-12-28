"""Exceptions, notices, endings and abandoned orders on the real records of the product.

PostgreSQL and the real services. Razorpay is a stand-in in memory, nothing is sent, and what will
later stand in tables of its own is kept in memory (AR-06, AR-08, AR-10, AR-16).
"""

import hashlib
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text, update

from app.api.routes.customer_messages import message_signature
from app.db.models.order_registration import OrderRegistration
from app.db.models.payment import PaymentAttempt
from app.db.models.recovery import RecoveryAction, RecoveryCase
from app.db.models.webhook import WebhookEvent
from app.domain.abandoned.rules import CheckoutState
from app.domain.exceptions.rules import Agreement, ExceptionReason, ShadowAnswer, count
from app.domain.purchase_endings.late_payments import LatePaymentReason
from app.domain.purchase_endings.reports import StopReason, why_not_to_ask
from app.services.abandoned_checkout_service import (
    AbandonedInMemory,
    AbandonedLook,
    look_for_abandoned_checkouts,
)
from app.services.approval_notice_service import (
    LinkAnswer,
    NoticeRules,
    NoticesInMemory,
    NoticeState,
    OpenedLink,
    Question,
    SimulatedTransport,
    load_question,
    open_link,
    prepare_notice,
    send_due_notices,
    take_link,
)
from app.services.exception_queue_service import (
    ShadowAnswersInMemory,
    compare,
    load_current_step,
    look_at_waiting_steps,
)
from app.services.order_registration_service import RegistrationDecision
from app.services.purchase_ending_service import (
    PurchaseKey,
    PurchaseReportsInMemory,
    load_payments,
    load_standing,
    look_for_late_payments,
    purchase_is_known,
)
from app.services.recovery_approval_service import (
    RecoveryApprovalConflictError,
    RecoveryApprovalDecision,
    RecoveryApprovalDecisionDisposition,
    decide_recovery_approval,
)
from app.services.recovery_stop_service import activate_recovery_stop, release_recovery_stop
from tests.purchase_status_entry import PATH, entry
from tests.test_order_registration_integration import Orders, decide, number, orders, register
from tests.test_original_order_recovery_integration import World, ready, world
from tests.test_purchase_recovery_integration import AMOUNT, Shop, at, shop
from tests.test_safe_core_integration import approval_of, approve, waiting_for_approval

__all__ = ["orders", "ready", "shop", "world"]  # Shared fixtures.

SECRET = "a signing secret that only these tests use"
RULES = NoticeRules(key="n" * 40, page_url="https://ops.example/approvals")
HOUR = timedelta(hours=1)


async def dispute(shop: Shop, name: str = "a") -> None:
    async with shop.sessions.begin() as session:
        session.add(
            WebhookEvent(
                id=uuid4(),
                provider="razorpay",
                provider_event_id=f"evt_{uuid4().hex}",
                event_type="payment.dispute.created",
                account_id=shop.account_id,
                payload={"payload": {"dispute": {"entity": {"payment_id": shop.payment_id(name)}}}},
                payload_sha256=uuid4().hex * 2,
                processing_status="received",
                delivery_count=1,
                first_received_at=at(2),
                last_received_at=at(2),
            )
        )


async def money_rows(shop: Shop) -> str:
    """Every record a person or a rule decides by, as one hash."""
    async with shop.sessions() as session:
        found = []
        for table in ("recovery_actions", "recovery_approvals", "recovery_cases", "purchases"):
            rows = await session.scalars(text(f"SELECT t::text FROM {table} t ORDER BY id"))  # noqa: S608
            found.append([str(row) for row in rows])
    return hashlib.sha256(json.dumps(found).encode()).hexdigest()


async def look(
    shop: Shop, store: ShadowAnswersInMemory, minute: float, action_id: UUID
) -> ShadowAnswer:
    async with shop.sessions() as session:
        queue = await look_at_waiting_steps(session, store=store, now=at(minute))
        assert not session.new and not session.dirty
    (answer,) = [item for item in queue.answers if item.action_id == action_id]
    return answer


# --- Exceptions beside today's rule. -----------------------------------------------------------


@pytest.mark.asyncio
async def test_the_second_opinion_changes_nothing_and_today_still_asks(shop: Shop) -> None:
    _, action_id = await waiting_for_approval(shop)
    store, before = ShadowAnswersInMemory(), await money_rows(shop)
    answer = await look(shop, store, 3, action_id)
    assert (answer.agreement, answer.shadow_reasons) == (Agreement.ONLY_TODAY, ())
    assert answer.person_decides and answer.today_reasons == ("amount_threshold",)
    await look(shop, store, 4, action_id)
    assert len([item for item in store.answers.values() if item.action_id == action_id]) == 1
    assert await money_rows(shop) == before
    # "Not needed" is only an opinion: without the person nothing is sent.
    assert (await approval_of(shop, action_id)).status == "pending"
    assert shop.links.calls == []
    assert await approve(shop, action_id, 5) is RecoveryApprovalDecisionDisposition.DECIDED


@pytest.mark.asyncio
async def test_a_dispute_makes_an_exception_of_the_same_step(shop: Shop) -> None:
    _, action_id = await waiting_for_approval(shop)
    store = ShadowAnswersInMemory()
    first = await look(shop, store, 3, action_id)
    await dispute(shop)
    second = await look(shop, store, 4, action_id)
    assert second.shadow_reasons == (ExceptionReason.DISPUTE,)
    # The approval does not hold the dispute as a fact. The answer notices it all the same.
    assert first.evidence_sha256 != second.evidence_sha256
    assert second.agreement is Agreement.BOTH_ASK
    assert len(await store.between(at(0), at(4))) == 1


@pytest.mark.asyncio
async def test_a_step_that_today_lets_pass_is_compared_too(shop: Shop) -> None:
    case_id = await shop.failed_case()
    action_id = await shop.plan(case_id)
    store = ShadowAnswersInMemory()
    assert (await look(shop, store, 3, action_id)).agreement is Agreement.NEITHER
    await dispute(shop)
    missed = await look(shop, store, 4, action_id)
    assert missed.agreement is Agreement.ONLY_SHADOW and not missed.person_decides


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["captured", "authorized"])
async def test_money_that_may_have_arrived_is_the_first_reason(shop: Shop, state: str) -> None:
    _, action_id = await waiting_for_approval(shop)
    await shop.webhook("b", state, 2.5)
    async with shop.sessions() as session:
        step = await load_current_step(session, action_id=action_id, as_of=at(3))
    assert step is not None
    answer = compare(step, limit_minor=1_000_000, looked_at=at(3))
    assert answer.shadow_reasons[0] is ExceptionReason.POSSIBLE_DOUBLE_PAYMENT


@pytest.mark.asyncio
async def test_a_payment_without_a_decided_truth_is_not_clear(shop: Shop) -> None:
    _, action_id = await waiting_for_approval(shop)
    async with shop.sessions.begin() as session:
        await session.execute(
            text(
                "UPDATE payment_truth_snapshots SET state = 'manual_investigation_required' "
                "WHERE payment_attempt_id IN "
                "(SELECT id FROM payment_attempts WHERE account_id = :account)"
            ),
            {"account": shop.account_id},
        )
    answer = await look(shop, ShadowAnswersInMemory(), 3, action_id)
    assert answer.shadow_reasons == (ExceptionReason.EVIDENCE_INCOMPLETE,)


@pytest.mark.asyncio
async def test_an_address_that_can_be_paid_is_a_possible_double_payment(ready: World) -> None:
    async with ready.shop.sessions() as session:
        action_id = (await ready.address()).recovery_action_id
        step = await load_current_step(session, action_id=action_id, as_of=at(5))
    assert step is not None and step.facts.money_may_have_arrived is True


@pytest.mark.asyncio
async def test_facts_that_come_back_count_as_they_are_now(shop: Shop) -> None:
    _, action_id = await waiting_for_approval(shop)
    store = ShadowAnswersInMemory()
    first = await look(shop, store, 3, action_id)
    other = replace(
        first,
        evidence_sha256="f" * 64,
        shadow_reasons=(ExceptionReason.CUSTOMER_MESSAGE_OPEN,),
        looked_at=at(4),
    )
    assert await store.save(other)
    await look(shop, store, 5, action_id)
    kept = await store.between(at(0), at(9))
    assert len(kept) == 2 and count(kept).would_be_asked == 0
    assert len(await store.between(at(4.5), at(9))) == 1


@pytest.mark.asyncio
async def test_a_report_of_an_order_that_is_not_checked_is_not_clear(
    shop: Shop, orders: Orders
) -> None:
    _, action_id = await waiting_for_approval(shop)
    await register(shop, orders.create(shop.order_id), 2.5)
    answer = await look(shop, ShadowAnswersInMemory(), 3, action_id)
    assert answer.shadow_reasons == (ExceptionReason.EVIDENCE_INCOMPLETE,)
    # Reported again with another amount: now a person has to say which one is right.
    await register(shop, shop.order_id, 3, amount=1)
    answer = await look(shop, ShadowAnswersInMemory(), 4, action_id)
    assert ExceptionReason.CONFLICTING_EVIDENCE in answer.shadow_reasons


# --- The notice about a real approval. ---------------------------------------------------------


class Desk:
    def __init__(self, shop: Shop, action_id: UUID) -> None:
        self.shop, self.action_id, self.minute = shop, action_id, 3.0
        self.store, self.transport = NoticesInMemory(), SimulatedTransport()

    async def ask(self, approval_id: UUID) -> Question | None:
        async with self.shop.sessions() as session:
            return await load_question(session, approval_id=approval_id, now=at(self.minute))

    async def decide(self, question: Question) -> RecoveryApprovalDecisionDisposition:
        """As the entry of A4 has to do it: the same function as always, in one transaction."""
        async with self.shop.sessions.begin() as session:
            result = await decide_recovery_approval(
                session,
                approval_id=question.approval_id,
                decision=RecoveryApprovalDecision.APPROVE,
                reviewer_id="asha",
                reason="Looked at the facts",
                expected_version=question.version,
                decided_at=at(self.minute),
            )
        return result.disposition

    async def take(self, token: str) -> OpenedLink:
        return await take_link(
            self.store,
            token,
            decision=RecoveryApprovalDecision.APPROVE,
            reviewer_id="asha",
            ask=self.ask,
            decide=self.decide,
            now=at(self.minute),
        )

    async def notify(self) -> str:
        approval = await approval_of(self.shop, self.action_id)
        notice = await prepare_notice(
            self.store, approval.id, ask=self.ask, rules=RULES, now=at(self.minute)
        )
        assert notice is not None
        await send_due_notices(
            self.store,
            transport=self.transport,
            ask=self.ask,
            rules=RULES,
            clock=lambda: at(self.minute),
        )
        return RULES.token(notice.notice_id)


@pytest.mark.asyncio
async def test_one_notice_leads_to_one_decision(shop: Shop) -> None:
    _, action_id = await waiting_for_approval(shop)
    desk = Desk(shop, action_id)
    token = await desk.notify()
    assert await desk.notify() == token and len(desk.transport.messages) == 1
    text_sent = desk.transport.messages[0].text
    approval = await approval_of(shop, action_id)
    for secret in (shop.order_id, shop.payment_id("a"), shop.account_id, str(approval.id)):
        assert secret not in text_sent

    # In an emergency nobody can approve. The link is not used up by the try.
    async with shop.sessions.begin() as session:
        stop = await activate_recovery_stop(
            session,
            account_id=shop.account_id,
            reason="test",
            activated_by="asha",
            activated_at=at(3),
        )
    with pytest.raises(RecoveryApprovalConflictError):
        await desk.take(token)
    async with shop.sessions.begin() as session:
        await release_recovery_stop(
            session, stop_id=stop.id, reason="over", released_by="asha", released_at=at(3.5)
        )
    desk.minute = 4
    assert (await desk.take(token)).answer is LinkAnswer.TAKEN
    assert (await approval_of(shop, action_id)).status == "approved"
    assert (await desk.take(token)).answer is LinkAnswer.TAKEN_BEFORE
    again = await open_link(desk.store, token, ask=desk.ask, now=at(5))
    assert again.answer is LinkAnswer.ALREADY_USED


@pytest.mark.asyncio
@pytest.mark.parametrize("what", ["payment", "failure", "dispute", "decided"])
async def test_any_news_about_the_purchase_kills_the_link(shop: Shop, what: str) -> None:
    _, action_id = await waiting_for_approval(shop)
    desk = Desk(shop, action_id)
    token = await desk.notify()
    if what == "payment":
        await shop.webhook("b", "captured", 3.5)
    elif what == "failure":
        await shop.webhook("b", "failed", 3.5)
    elif what == "dispute":
        await dispute(shop)
    else:
        await approve(shop, action_id, 3.5)
    before = (await approval_of(shop, action_id)).version
    desk.minute = 4
    taken = await desk.take(token)
    assert taken.answer is LinkAnswer.NOT_VALID and taken.question is None
    (notice,) = desk.store.notices.values()
    assert notice.state is NoticeState.ENDED
    assert (await approval_of(shop, action_id)).version == before


# --- Endings of a purchase. --------------------------------------------------------------------


def told_body(shop: Shop, sequence: int, status: str, **more: Any) -> bytes:
    return json.dumps(
        {
            "version": 1,
            "event_id": str(UUID(int=sequence)),
            "purchase_number": number(shop),
            "sequence": sequence,
            "status": status,
            "occurred_at": at(sequence).isoformat(),
            **more,
        }
    ).encode()


def told(
    client: TestClient, shop: Shop, sequence: int, status: str, *, secret: str = SECRET, **more: Any
) -> int:
    body = told_body(shop, sequence, status, **more)
    stamp = str(int(datetime.now(UTC).timestamp()))
    signature = message_signature(secret, account_id=shop.account_id, timestamp=stamp, body=body)
    headers = {
        "X-ReclaimRail-Account": shop.account_id,
        "X-ReclaimRail-Timestamp": stamp,
        "X-ReclaimRail-Signature": signature,
    }
    return client.post(PATH, content=body, headers=headers).status_code


async def stop_of(shop: Shop, reports: PurchaseReportsInMemory) -> StopReason | None:
    found = await load_standing(reports, PurchaseKey(shop.account_id, number(shop)))
    return why_not_to_ask(found, amount_minor=AMOUNT, currency="INR")


@pytest.mark.asyncio
@pytest.mark.parametrize("payment_first", [False, True])
async def test_a_payment_for_a_cancelled_purchase_is_stored_and_a_person_sees_it(
    shop: Shop, orders: Orders, payment_first: bool
) -> None:
    await register(shop, orders.create(shop.order_id), 0)
    await orders.check(0.5)
    await shop.webhook("a", "failed", 1)
    reports = PurchaseReportsInMemory()
    client = TestClient(entry(reports, account_id=shop.account_id, secret=SECRET))
    assert told(client, shop, 1, "cancelled", secret="another secret") == 401
    assert await stop_of(shop, reports) is None

    if payment_first:
        await shop.webhook("a", "captured", 2)
    assert told(client, shop, 2, "cancelled") == 202
    assert told(client, shop, 2, "cancelled") == 200
    # An older report comes late. It does not bring the purchase back.
    older = {"amount_minor": AMOUNT, "currency": "INR"}
    assert told(client, shop, 1, "amount_changed", **older) == 202
    assert await stop_of(shop, reports) is StopReason.CANCELLED
    if not payment_first:
        async with shop.sessions() as session:
            nothing = await look_for_late_payments(session, store=reports, now=at(3))
        assert nothing.newly_open == ()
        await shop.webhook("a", "captured", 4)

    # The payment is stored exactly as without a cancellation.
    attempt = await shop.attempt("a")
    assert attempt.current_state == "captured"
    before = await money_rows(shop)
    async with shop.sessions() as session:
        first = await look_for_late_payments(session, store=reports, now=at(5))
        second = await look_for_late_payments(session, store=reports, now=at(6))
        key = PurchaseKey(shop.account_id, number(shop))
        assert await purchase_is_known(session, key)
        assert not await purchase_is_known(session, PurchaseKey("acc_other", number(shop)))
        assert await load_payments(session, PurchaseKey("acc_other", number(shop))) == ()
    (late,) = first.newly_open
    assert second.newly_open == () and len(reports.late) == 1
    assert (late.reason, late.payment.payment_id) == (
        LatePaymentReason.PAID_AND_CANCELLED,
        shop.payment_id("a"),
    )
    assert await money_rows(shop) == before


@pytest.mark.asyncio
async def test_a_payment_on_the_old_order_after_a_new_amount_goes_to_a_person(
    shop: Shop, orders: Orders
) -> None:
    await register(shop, orders.create(shop.order_id), 0)
    await orders.check(0.5)
    reports = PurchaseReportsInMemory()
    client = TestClient(entry(reports, account_id=shop.account_id, secret=SECRET))
    money = {"amount_minor": AMOUNT + 5_000, "currency": "INR"}
    assert told(client, shop, 1, "amount_changed", **money) == 202
    assert await stop_of(shop, reports) is StopReason.AMOUNT_CHANGED
    await shop.webhook("a", "captured", 4)
    async with shop.sessions() as session:
        found = await look_for_late_payments(session, store=reports, now=at(5))
    assert [item.reason for item in found.newly_open] == [LatePaymentReason.PAID_ANOTHER_AMOUNT]


# --- Orders that nobody tried to pay. ----------------------------------------------------------


async def look_for(shop: Shop, store: AbandonedInMemory, minute: float) -> AbandonedLook:
    async with shop.sessions() as session:
        return await look_for_abandoned_checkouts(
            session, store=store, endings=PurchaseReportsInMemory(), after=HOUR, now=at(minute)
        )


async def rows_of(shop: Shop) -> list[int]:
    async with shop.sessions() as session:
        return [
            await session.scalar(select(func.count()).select_from(table)) or 0
            for table in (RecoveryCase, RecoveryAction)
        ]


@pytest.mark.asyncio
async def test_an_order_nobody_tried_to_pay_is_listed_and_nobody_is_reminded(
    shop: Shop, orders: Orders
) -> None:
    before, store = await rows_of(shop), AbandonedInMemory()
    await register(shop, orders.create(shop.order_id), 0)
    await orders.check(1)
    assert (await look_for(shop, store, 30)).counts.states[CheckoutState.NOT_YET] >= 1
    # The time is over, but Razorpay was not asked since.
    unsure = await look_for(shop, store, 61)
    assert unsure.counts.states[CheckoutState.NOT_SURE] >= 1 and store.kept == {}

    await orders.check(62)
    found = await look_for(shop, store, 63)
    (entry_,) = found.newly_noticed
    assert (entry_.order_id, entry_.amount_minor) == (shop.order_id, AMOUNT)
    assert found.counts.abandoned_minor["INR"] >= AMOUNT
    assert (await look_for(shop, store, 64)).newly_noticed == ()
    # A list only: no case, no step, no payment, and Razorpay was not asked for it.
    assert await rows_of(shop) == before
    async with shop.sessions() as session:
        assert not await session.scalar(
            select(func.count()).where(PaymentAttempt.provider_order_id == shop.order_id)
        )

    # The customer comes back after all. The entry stays and says so.
    await shop.webhook("a", "failed", 70)
    assert [item.later for item in (await look_for(shop, store, 71)).changed] == [
        CheckoutState.TRIED
    ]
    assert (await look_for(shop, store, 72)).changed == ()
    await shop.webhook("b", "captured", 73)
    assert [item.later for item in (await look_for(shop, store, 74)).changed] == [
        CheckoutState.PAID
    ]
    assert len(store.kept) == 1


@pytest.mark.asyncio
async def test_a_silent_razorpay_is_no_proof_that_nobody_tried(shop: Shop, orders: Orders) -> None:
    store = AbandonedInMemory()
    await register(shop, orders.create(shop.order_id), 0)
    await orders.check(1)
    await orders.check(62)
    async with shop.sessions.begin() as session:
        await session.execute(
            update(OrderRegistration)
            .where(OrderRegistration.account_id == shop.account_id)
            .values(consecutive_failures=1)
        )
    await look_for(shop, store, 63)
    assert store.kept == {}


@pytest.mark.asyncio
async def test_a_new_question_makes_the_old_answer_old(shop: Shop, orders: Orders) -> None:
    store = AbandonedInMemory()
    await register(shop, orders.create(shop.order_id), 0)
    await orders.check(1)
    await orders.check(62)
    async with shop.sessions.begin() as session:
        # What "check again" of a person does.
        await session.execute(
            update(OrderRegistration)
            .where(OrderRegistration.account_id == shop.account_id)
            .values(checking_since=at(63))
        )
    await look_for(shop, store, 64)
    assert store.kept == {}


@pytest.mark.asyncio
async def test_a_try_on_a_dismissed_order_still_counts(shop: Shop, orders: Orders) -> None:
    store, other = AbandonedInMemory(), f"order_other{uuid4().hex[:12]}"
    await register(shop, orders.create(shop.order_id), 0)
    # The shop named another amount than Razorpay, so this order is refused and never joined.
    await register(shop, orders.create(other), 1, amount=AMOUNT + 1)
    await orders.check(2)
    await shop.webhook("b", "failed", 3, order_id=other)
    await decide(shop, other, RegistrationDecision.DISMISS, 4)
    await orders.check(62)
    found = await look_for(shop, store, 63)
    assert store.kept == {} and found.counts.states[CheckoutState.TRIED] >= 1


@pytest.mark.asyncio
async def test_a_try_on_any_order_of_the_purchase_counts(shop: Shop, orders: Orders) -> None:
    store, other = AbandonedInMemory(), f"order_other{uuid4().hex[:12]}"
    await register(shop, orders.create(shop.order_id), 0)
    await register(shop, orders.create(other), 1)
    await orders.check(2)
    await orders.check(62)
    await shop.webhook("b", "failed", 61, order_id=other)
    await look_for(shop, store, 63)
    assert store.kept == {}
