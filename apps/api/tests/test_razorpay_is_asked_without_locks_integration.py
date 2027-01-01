"""While Razorpay is asked about a payment nobody waits for it, and its answer never beats the news.

The check of a payment held the payment for as long as Razorpay took to answer (T-180, b and d).
Now the question is stored, Razorpay is asked without a lock, and then the answer is stored. So
something can happen in between, and this file lets it happen. Real PostgreSQL, invented payments,
no call to Razorpay.
"""

import asyncio
import re
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, field, replace
from datetime import timedelta
from typing import Any, cast
from uuid import UUID

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models.order_registration import OrderRegistration
from app.db.models.payment import PaymentStateTransition
from app.db.models.payment_lab import PaymentLabRun
from app.db.models.payment_truth import (
    PaymentTruthReconciliationState,
    PaymentTruthSnapshotRecord,
)
from app.integrations.razorpay.orders import (
    RazorpayOrder,
    RazorpayOrderPayment,
    RazorpayOrderProviderError,
)
from app.services import (
    missing_payment_service,
    payment_check_service,
    payment_locks,
    payment_truth_reconciliation,
)
from app.services.order_registration_service import check_registered_orders
from app.services.payment_check_service import QUESTION_STAYS_OPEN, check_purchase_payments_now
from app.services.payment_lab_provider_verification import (
    verify_payment_lab_provider_evidence_batch,
)
from app.services.payment_truth_reconciliation import (
    PaymentTruthReconciliationResult,
    reconcile_payment_truth_batch,
)
from app.services.recovery_action_executor import (
    RecoveryActionNotDueError,
    RecoveryActionNotExecutableError,
)
from app.services.recovery_limits import load_purchase_recovery_limits
from tests.test_a_join_beside_a_waiting_case_integration import (
    CLAIMS_A_CASE,
    due_minute,
    look_again,
    outage,
)
from tests.test_a_join_beside_the_ledger_worker_integration import (
    LOCKS_ACTION_OR_CASE,
    Meeting,
    nothing_is_left_open,
    stopping,
)
from tests.test_a_payment_event_beside_a_recovery_integration import (
    LOCKS_A_PAYMENT,
    meet,
    stored,
)
from tests.test_customer_message_integration import say
from tests.test_order_registration_integration import register
from tests.test_payment_check_schedule_integration import listed
from tests.test_purchase_recovery_integration import (
    AMOUNT,
    FakeOrders,
    Shop,
    at,
    mark_orders_checked,
    shop,
)
from tests.test_recovery_decision_integration import intake, my_case
from tests.test_refund_finality_integration import answer_of, money, refund

__all__ = ["shop", "stopping"]
pytestmark = pytest.mark.asyncio
Sessions = async_sessionmaker[AsyncSession]
LOCKS_THE_CHECKS = re.compile(r"FROM payment_truth_reconciliation_state\b.*\bFOR UPDATE", re.S)


@dataclass
class Razorpay(FakeOrders):
    """It answers when ``meanwhile`` is over. Nobody may have a transaction open then."""

    payments: tuple[RazorpayOrderPayment, ...] = ()
    sessions: Sessions | None = None
    meanwhile: Callable[[], Awaitable[object]] | None = None
    asked: int = 0
    open_transactions: list[int] = field(default_factory=list)

    async def _look(self) -> None:
        assert self.sessions is not None
        async with self.sessions() as session:
            self.open_transactions.append(
                await session.scalar(
                    text(
                        "SELECT count(*) FROM pg_stat_activity"
                        " WHERE datname = current_database() AND backend_type = 'client backend'"
                        " AND pid <> pg_backend_pid() AND xact_start IS NOT NULL"
                    )
                )
                or 0
            )

    async def fetch_order_payments(self, order_id: str) -> tuple[RazorpayOrderPayment, ...]:
        self.asked += 1
        await self._look()
        if self.meanwhile is not None:
            meanwhile, self.meanwhile = self.meanwhile, None
            async with asyncio.timeout(20):
                await meanwhile()
        return self.payments

    async def fetch_order(self, order_id: str) -> RazorpayOrder:
        await self._look()
        return await super().fetch_order(order_id)


def razorpay(shop: Shop, *said: tuple[str, str]) -> Razorpay:
    return Razorpay(
        payments=tuple(listed(shop, name, status) for name, status in said),
        sessions=shop.sessions,
    )


async def check(shop: Shop, provider: Razorpay, minute: float) -> PaymentTruthReconciliationResult:
    attempt = await shop.attempt("a")
    return await reconcile_payment_truth_batch(
        shop.sessions,
        provider=cast(Any, provider),
        reference_time=at(minute),
        batch_size=10,
        payment_attempt_ids=[attempt.id],
    )


async def ask_lab(shop: Shop, provider: Razorpay, minute: float) -> str:
    result = await verify_payment_lab_provider_evidence_batch(
        shop.sessions, provider=cast(Any, provider), reference_time=at(minute), batch_size=100
    )
    assert result.failures == 0
    return "projected" if result.projected else "nothing"


async def truth(shop: Shop, name: str = "a") -> tuple[str, str | None, int, int]:
    """State of the payment, its truth, the versions of the truth and the events that count."""
    attempt = await shop.attempt(name)
    snapshot = PaymentTruthSnapshotRecord
    async with shop.sessions() as session:
        states = (
            await session.scalars(
                select(snapshot.state)
                .where(snapshot.payment_attempt_id == attempt.id)
                .order_by(snapshot.version)
            )
        ).all()
        events = await session.scalar(
            select(func.count()).where(PaymentStateTransition.payment_attempt_id == attempt.id)
        )
    return attempt.current_state, states[-1] if states else None, len(states), events or 0


async def checks(shop: Shop) -> PaymentTruthReconciliationState:
    attempt = await shop.attempt("a")
    async with shop.sessions() as session:
        return await session.get_one(PaymentTruthReconciliationState, attempt.id)


# --- Nobody waits for Razorpay. ---


async def test_no_transaction_is_open_while_the_payment_and_its_order_are_asked_about(
    shop: Shop,
) -> None:
    await shop.webhook("a", "failed", 0)
    provider = razorpay(shop, ("a", "captured"), ("b", "failed"))
    assert (await check(shop, provider, 3)).projected == 1
    # Both questions of the first check: the payments, and once the order.
    assert (provider.asked, provider.order_reads) == (1, 1)
    assert provider.open_transactions == [0, 0]
    assert (await truth(shop))[0] == "captured"
    assert (await shop.attempt("b")).current_state == "failed"
    assert (await shop.purchase()).status == "paid"


async def test_no_transaction_is_open_while_the_lab_asks(shop: Shop) -> None:
    await shop.add_lab_run()
    provider = razorpay(shop, ("a", "failed"), ("b", "captured"))
    assert await ask_lab(shop, provider, 3) == "projected"
    assert (provider.asked, provider.open_transactions) == (1, [0])
    assert (await shop.purchase()).status == "paid"


async def is_stopped(shop: Shop) -> bool:
    purchase = await shop.purchase()
    async with shop.sessions() as session:
        limits = await load_purchase_recovery_limits(
            session, purchase_id=purchase.id, account_id=shop.account_id
        )
    return limits.customer_asked_to_stop


async def test_a_stop_does_not_wait_for_razorpay(shop: Shop) -> None:
    case_id = await shop.failed_case()
    action_id = await shop.plan(case_id)
    await mark_orders_checked(shop)
    provider = razorpay(shop, ("a", "failed"))

    async def meanwhile() -> None:
        async with asyncio.timeout(10):
            await say(shop, "STOP", 3)
        assert await is_stopped(shop)

    provider.meanwhile = meanwhile
    await check(shop, provider, 3)
    assert await is_stopped(shop)
    # The rules refuse the step now, or the stop has ended it already.
    with suppress(RecoveryActionNotExecutableError):
        await shop.send_link(action_id, 4)
    assert shop.links.calls == []


async def test_no_link_is_made_while_razorpay_is_asked_whether_it_is_paid(shop: Shop) -> None:
    case_id = await shop.failed_case()
    action_id = await shop.plan(case_id)
    await mark_orders_checked(shop)
    provider = razorpay(shop, ("a", "captured"))

    async def meanwhile() -> None:
        with pytest.raises(RecoveryActionNotDueError):
            await shop.send_link(action_id, 3)

    provider.meanwhile = meanwhile
    await check(shop, provider, 3)
    with pytest.raises(RecoveryActionNotExecutableError):
        await shop.send_link(action_id, 4)
    assert shop.links.calls == []
    after = await stored(shop, case_id)
    assert (after.state, after.transitions, after.truths) == ("captured", 2, [1, 2])


async def test_the_link_is_only_postponed(shop: Shop) -> None:
    """Without an answer, for example after a crash, it is made when the question is over."""
    action_id = await shop.plan(await shop.failed_case())
    await mark_orders_checked(shop)
    await crash_while_asking(shop, 3)
    with pytest.raises(RecoveryActionNotDueError):
        await shop.send_link(action_id, 3.5)
    await shop.send_link(action_id, 4.1)
    assert len(shop.links.links) == 1


# --- An older answer never beats what was stored meanwhile. ---


async def test_an_older_answer_changes_nothing_after_a_newer_event(shop: Shop) -> None:
    """Before, "captured" and then an old "failed" would have made the two contradict each other."""
    await shop.webhook("a", "authorized", 0)
    await mark_orders_checked(shop)
    provider = razorpay(shop, ("a", "failed"))
    provider.meanwhile = lambda: shop.webhook("a", "captured", 3.1)
    await check(shop, provider, 3)
    assert await truth(shop) == ("captured", "payment_confirmed", 2, 2)
    # Nobody may take the unused answer for a fresh one.
    assert (await checks(shop)).last_success_at is None

    # It is asked about again when it is due after the event.
    provider.payments = (listed(shop, "a", "captured"),)
    await check(shop, provider, 5.2)
    assert provider.asked == 2
    assert (await truth(shop))[:2] == ("captured", "payment_confirmed")
    assert (await checks(shop)).last_success_at == at(5.2)


async def test_silence_changes_nothing_after_a_newer_event(shop: Shop) -> None:
    await shop.webhook("a", "failed", 0)
    await mark_orders_checked(shop)
    provider = razorpay(shop)

    async def meanwhile() -> None:
        await shop.webhook("a", "authorized", 3.1)
        raise RazorpayOrderProviderError("no answer", retryable=True)

    provider.meanwhile = meanwhile
    assert (await check(shop, provider, 3)).unavailable == 1
    # "No answer" is evidence about the payment as it was. It would have hidden the late success.
    assert await truth(shop) == ("authorized", "late_authorization", 2, 2)
    provider.payments = (listed(shop, "a", "captured"),)
    assert (await check(shop, provider, 5.2)).projected == 1
    assert (await truth(shop))[:2] == ("captured", "late_authorization")


async def test_an_answer_that_is_ahead_of_the_event_counts(shop: Shop) -> None:
    """The event tells of the failure, and Razorpay already says that it was paid after all."""
    await shop.webhook("a", "failed", 0)
    await mark_orders_checked(shop)
    provider = razorpay(shop, ("a", "failed"), ("b", "captured"))
    provider.meanwhile = lambda: shop.webhook("b", "failed", 3.1)
    assert (await check(shop, provider, 3)).projected == 1
    assert await truth(shop, "b") == ("captured", "late_authorization", 2, 2)
    assert (await shop.purchase()).status == "paid"


async def test_an_older_answer_does_not_take_a_refund_back(shop: Shop) -> None:
    """A refund of a part changes no state. Its time shows that the answer is older."""
    await shop.webhook("a", "captured", 0)
    await mark_orders_checked(shop)
    provider = Razorpay(payments=(answer_of(shop, "a", 0),), sessions=shop.sessions)
    half = AMOUNT // 2
    provider.meanwhile = lambda: refund(
        shop, "a", "processed", 3.1, amount=half, told=half, refund_id="a", made=3.1
    )
    await check(shop, provider, 3)
    assert provider.asked == 1
    assert await money(shop, "a") == ("captured", half, 0, 0)


@pytest.mark.parametrize("asks", ["the check", "the lab"])
async def test_an_older_answer_about_another_payment_of_the_order(shop: Shop, asks: str) -> None:
    await shop.webhook("a", "failed", 0)
    if asks == "the lab":
        await shop.add_lab_run()
    await mark_orders_checked(shop)
    provider = razorpay(shop, ("a", "failed"), ("b", "failed"))
    provider.meanwhile = lambda: shop.webhook("b", "captured", 3.1)
    await (check if asks == "the check" else ask_lab)(shop, provider, 3)
    assert await truth(shop, "b") == ("captured", "payment_confirmed", 1, 1)
    assert (await truth(shop))[:2] == ("failed", "payment_failed")
    purchase = await shop.purchase()
    assert (purchase.status, purchase.paid_provider_payment_id) == ("paid", shop.payment_id("b"))


# --- One question at a time. ---


async def crash_while_asking(shop: Shop, minute: float) -> Razorpay:
    """The worker dies while it waits for the answer."""
    provider, waits = razorpay(shop, ("a", "captured")), asyncio.Event()

    async def forever() -> None:
        waits.set()
        await asyncio.Event().wait()

    provider.meanwhile = forever
    asking = asyncio.ensure_future(check(shop, provider, minute))
    await asyncio.wait_for(waits.wait(), 20)
    asking.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asking
    await nothing_is_left_open(shop)
    return provider


async def test_a_second_worker_does_not_ask_too(shop: Shop) -> None:
    await shop.webhook("a", "failed", 0)
    await mark_orders_checked(shop)
    provider = razorpay(shop, ("a", "captured"))

    async def meanwhile() -> None:
        assert (await check(shop, provider, 3)).provider_calls == 0
        # Also when an event makes the payment due again.
        await shop.webhook("a", "authorized", 3.1)
        assert (await check(shop, provider, 3.2)).provider_calls == 0

    provider.meanwhile = meanwhile
    await check(shop, provider, 3)
    assert provider.asked == 1
    assert (await truth(shop))[0] == "captured"
    await check(shop, provider, 5.4)
    assert provider.asked == 2


async def test_two_lab_workers_ask_once(shop: Shop) -> None:
    await shop.add_lab_run()
    provider = razorpay(shop, ("a", "captured"))
    await asyncio.wait_for(
        asyncio.gather(ask_lab(shop, provider, 3), ask_lab(shop, provider, 3)), 30
    )
    assert provider.asked == 1
    assert await truth(shop) == ("captured", "payment_confirmed", 1, 1)


async def test_after_a_crash_the_payment_is_asked_about_again(shop: Shop) -> None:
    await shop.webhook("a", "failed", 0)
    await mark_orders_checked(shop)
    provider = await crash_while_asking(shop, 3)
    assert (await truth(shop))[0] == "failed"
    await check(shop, provider, 3.5)
    assert provider.asked == 1
    await check(shop, provider, 3 + QUESTION_STAYS_OPEN / timedelta(minutes=1) + 0.1)
    assert provider.asked == 2
    assert (await truth(shop))[2:] == (2, 2)


async def test_an_answer_that_could_not_be_stored_is_stored_once_later(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    await shop.webhook("a", "failed", 0)
    await mark_orders_checked(shop)
    provider = razorpay(shop, ("a", "captured"))
    with monkeypatch.context() as broken:
        broken.setattr(payment_truth_reconciliation, "_finish_checks", None)
        broken.setattr(
            payment_truth_reconciliation, "_record_provider_success", _the_connection_is_lost
        )
        assert (await check(shop, provider, 3)).persistence_failures == 1
    assert await truth(shop) == ("failed", "payment_failed", 1, 1)
    await check(shop, provider, 4.1)
    assert (await truth(shop))[2:] == (2, 2)
    assert (await shop.purchase()).status == "paid"


def _the_connection_is_lost(*_args: object, **_kwargs: object) -> None:
    raise ConnectionError("lost")


async def test_a_wish_for_one_more_check_is_not_lost(shop: Shop) -> None:
    """The wish came after the question. So its answer may be too old for the one who wished."""
    await shop.webhook("a", "failed", 0)
    await mark_orders_checked(shop)
    provider = razorpay(shop, ("a", "failed"))
    await check(shop, provider, 3)
    assert (await checks(shop)).next_retry_at == at(5)

    async def meanwhile() -> None:
        async with shop.sessions.begin() as session:
            await check_purchase_payments_now(
                session, purchase_id=(await shop.purchase()).id, now=at(6.1)
            )

    provider.meanwhile = meanwhile
    await check(shop, provider, 6)
    assert (await checks(shop)).next_retry_at == at(6.1)


@pytest.mark.parametrize("first_says", ["nothing", "captured"])
async def test_an_answer_whose_question_was_asked_again(shop: Shop, first_says: str) -> None:
    """The first answer took longer than a question stays open. The second one is stored by then."""
    await shop.webhook("a", "failed", 0)
    await mark_orders_checked(shop)
    second = razorpay(shop, ("a", "failed"))
    first = razorpay(shop, *([("a", "captured")] if first_says == "captured" else []))
    before: list[tuple[str, str | None, int, int]] = []

    async def meanwhile() -> None:
        await check(shop, second, 4.1)
        before.append(await truth(shop))

    first.meanwhile = meanwhile
    await check(shop, first, 3)
    assert (first.asked, second.asked) == (1, 1)
    if first_says == "captured":
        # It is ahead, so it counts, whatever came first.
        assert (await truth(shop))[0] == "captured"
        assert (await shop.purchase()).status == "paid"
    else:
        # "Not listed" is older than the answer that lists it.
        assert await truth(shop) == before[0]
    # The time of the newer question stands.
    assert (await checks(shop)).last_attempt_at == at(4.1)


@pytest.mark.parametrize("silent", ["the payments", "the order"])
async def test_a_question_without_an_end_counts_as_no_answer(
    shop: Shop, monkeypatch: pytest.MonkeyPatch, silent: str
) -> None:
    await shop.webhook("a", "failed", 0)
    provider = razorpay(shop, ("a", "captured"))
    monkeypatch.setattr(payment_check_service, "ANSWER_WITHIN", timedelta(seconds=0.3))

    async def never(_order_id: str) -> None:
        await asyncio.Event().wait()

    name = "fetch_order_payments" if silent == "the payments" else "fetch_order"
    monkeypatch.setattr(provider, name, never)
    async with asyncio.timeout(20):
        result = await check(shop, provider, 3)
    control = await checks(shop)
    if silent == "the payments":
        assert (result.unavailable, result.persistence_failures) == (1, 0)
        assert (control.consecutive_failures, control.last_failure_at) == (1, at(3))
        assert (
            control.next_retry_at == at(3) + payment_truth_reconciliation.DEFAULT_RETRY_BASE_DELAY
        )
    else:
        # As with every other error of this question: the payment is stored, the order asked again.
        assert (result.projected, control.consecutive_failures) == (1, 0)
        assert (await truth(shop))[0] == "captured"
        assert (await shop.purchase()).merchant_reference_checked_at is None


async def test_a_question_of_the_lab_ends_too(shop: Shop, monkeypatch: pytest.MonkeyPatch) -> None:
    run_id = await shop.add_lab_run()
    provider = razorpay(shop)
    monkeypatch.setattr(payment_check_service, "ANSWER_WITHIN", timedelta(seconds=0.3))
    provider.meanwhile = asyncio.Event().wait
    async with asyncio.timeout(10):
        result = await verify_payment_lab_provider_evidence_batch(
            shop.sessions, provider=cast(Any, provider), reference_time=at(3), batch_size=100
        )
    assert result.failures == 1
    async with shop.sessions() as session:
        assert (await session.get_one(PaymentLabRun, run_id)).provider_evidence_checked_at == at(3)


# --- Orders that a shop reported, and payments that only a link names. ---


@pytest.mark.parametrize("reader", ["a reported order", "a missing payment"])
async def test_an_older_answer_about_an_order_is_left_out(shop: Shop, reader: str) -> None:
    await shop.webhook("a", "authorized", 0)
    await mark_orders_checked(shop)
    provider = razorpay(shop, ("a", "failed"))
    provider.meanwhile = lambda: shop.webhook("a", "captured", 3.1)
    if reader == "a reported order":
        await register(shop, shop.order_id, 1)
        async with shop.sessions() as session:
            mine = await session.scalars(
                select(OrderRegistration.id).where(OrderRegistration.account_id == shop.account_id)
            )
        result = await check_registered_orders(
            shop.sessions,
            provider=cast(Any, provider),
            reference_time=at(3),
            own_account_id=shop.account_id,
            registration_ids=mine.all(),
        )
        assert (result.payments_stored, result.unavailable) == (0, 0)
    else:
        question = missing_payment_service._Question(shop.payment_id("a"), (shop.order_id,), False)
        assert (
            await missing_payment_service._ask(shop.sessions, cast(Any, provider), question, at(3))
            is None
        )
    assert provider.asked == 1
    assert set(provider.open_transactions) == {0}
    assert await truth(shop) == ("captured", "payment_confirmed", 2, 2)
    # The check of the payment itself asks again.
    provider.payments = (listed(shop, "a", "captured"),)
    assert (await check(shop, provider, 5.2)).provider_calls == 1
    assert (await truth(shop))[:2] == ("captured", "payment_confirmed")


# --- Meetings with the storing of an answer. ---


@pytest.mark.parametrize("first", ["the event", "the answer"])
async def test_an_event_and_an_answer_never_end_each_other(
    shop: Shop, stopping: tuple[Meeting, Sessions], first: str
) -> None:
    case_id = await shop.failed_case()
    await shop.plan(case_id)
    await mark_orders_checked(shop)
    meeting, sessions = stopping
    stopped, provider = replace(shop, sessions=sessions), razorpay(shop, ("a", "captured"))
    # The event comes when Razorpay has already answered.
    if first == "the answer":
        meeting.at = LOCKS_ACTION_OR_CASE
        done = await meet(
            shop, meeting, check(stopped, provider, 3), shop.webhook("a", "captured", 3.1)
        )
    else:
        meeting.at = LOCKS_A_PAYMENT
        answered = asyncio.Event()
        provider.meanwhile = answered.wait
        checking = asyncio.ensure_future(check(shop, provider, 3))
        async with asyncio.timeout(20):
            while not provider.asked:
                await asyncio.sleep(0.01)
        event = asyncio.ensure_future(stopped.webhook("a", "captured", 3.1))
        try:
            await asyncio.wait_for(meeting.holds.wait(), 20)
            answered.set()
            done = await meet(shop, meeting, event, checking)
        finally:
            answered.set()
            meeting.go_on.set()
            await asyncio.wait({event, checking}, timeout=30)
    assert not [item for item in done if isinstance(item, BaseException)], done
    after = await stored(shop, case_id)
    # Both say the same. Each is written down once, and nothing is counted twice.
    assert (after.state, after.transitions) == ("captured", 3)
    assert after.truths == list(range(1, len(after.truths) + 1))
    assert (await truth(shop))[1] == "late_authorization"
    assert (after.payments, after.live_actions) == (1, [])


@pytest.mark.parametrize("first", ["the check", "the round"])
async def test_a_check_and_a_round_over_waiting_cases_never_end_each_other(
    shop: Shop, stopping: tuple[Meeting, Sessions], first: str
) -> None:
    """T-180, d: the round holds the case and wants the row of the checks. It needs two workers."""
    async with outage(shop):
        await shop.webhook("a", "failed", 0)
        await shop.allow_contact()
        await intake(shop, 2)
        case_id = await my_case(shop)
        # Checked once, so there is a row that both want.
        await check(shop, razorpay(shop, ("a", "failed")), 3)
        # The case is decided anew with that answer. From then on it waits for the same reasons,
        # and only then the round asks about the payments with the case in hand.
        await look_again(shop.sessions, case_id, await due_minute(shop, case_id))
        minute = await due_minute(shop, case_id)
        meeting, sessions = stopping
        stopped, provider = replace(shop, sessions=sessions), razorpay(shop, ("a", "captured"))
        if first == "the check":
            meeting.at = LOCKS_THE_CHECKS
            done = await meet(
                shop,
                meeting,
                check(stopped, provider, minute),
                look_again(shop.sessions, case_id, minute),
            )
        else:
            meeting.at = CLAIMS_A_CASE
            done = await meet(
                shop,
                meeting,
                look_again(sessions, case_id, minute),
                check(shop, provider, minute),
            )
    assert not [item for item in done if isinstance(item, BaseException)], done
    assert provider.asked == 1
    after = await stored(shop, case_id)
    assert (after.state, after.payments) == ("captured", 1)
    assert (await shop.purchase()).status == "paid"


# --- Several events at once. ---


async def test_many_events_at_once_count_once_each(shop: Shop) -> None:
    case_id = await shop.failed_case()
    await mark_orders_checked(shop)
    provider = razorpay(shop, ("a", "captured"), ("b", "captured"))
    told = await asyncio.wait_for(
        asyncio.gather(
            shop.webhook("a", "authorized", 3),
            shop.webhook("a", "captured", 3.1),
            shop.webhook("b", "authorized", 3.1),
            shop.webhook("b", "captured", 3.2),
            check(shop, provider, 3),
            shop.replan(case_id, 3),
            return_exceptions=True,
        ),
        60,
    )
    assert not [item for item in told if isinstance(item, BaseException)], told
    await nothing_is_left_open(shop)
    for name, first_event in (("a", 1), ("b", 0)):
        state, _, versions, events = await truth(shop, name)
        assert state == "captured"
        # The answer about a payment counts too, if it came before its events.
        assert first_event + 2 <= events <= first_event + 3
        assert versions <= events
    after = await stored(shop, case_id)
    assert (after.payments, after.credits, after.links) == (2, 0, 0)


async def test_a_case_that_appears_while_an_event_waits_is_locked_too(
    shop: Shop, stopping: tuple[Meeting, Sessions], monkeypatch: pytest.MonkeyPatch
) -> None:
    await shop.webhook("a", "failed", 0)
    meeting, sessions = stopping
    meeting.at = LOCKS_A_PAYMENT
    locked: list[list[UUID]] = []
    real = payment_locks._lock

    async def lock(session: AsyncSession, recovery: Any) -> None:
        locked.append(list(recovery.cases))
        await real(session, recovery)

    monkeypatch.setattr(payment_locks, "_lock", lock)
    opened, told = await meet(
        shop,
        meeting,
        replace(shop, sessions=sessions).open_case("a", 1),
        shop.webhook("a", "captured", 3),
    )
    assert not isinstance(opened, BaseException), opened
    assert not isinstance(told, BaseException), told
    case_id = opened.recovery_case.id
    # First nothing was there. Then the payment was given back and taken after its case.
    assert locked == [[], [case_id]]
    after = await stored(shop, case_id)
    assert (after.state, after.transitions, after.truths) == ("captured", 2, [1, 2])


async def test_the_lab_leaves_an_older_answer_alone(shop: Shop) -> None:
    run_id = await shop.add_lab_run()
    provider = razorpay(shop, ("a", "failed"))
    provider.meanwhile = lambda: shop.webhook("a", "authorized", 3.1)
    assert await ask_lab(shop, provider, 3) == "nothing"
    assert (await truth(shop))[2:] == (1, 1)
    async with shop.sessions() as session:
        run = await session.get_one(PaymentLabRun, run_id)
    assert (run.status, run.provider_evidence_checked_at) == ("completed", at(3))
