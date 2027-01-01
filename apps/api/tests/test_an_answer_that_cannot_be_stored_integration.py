"""An answer of Razorpay that does not fit what is stored is counted, and it hides nothing else.

Before (T-184) it was asked for about once a minute without an end and nobody was told. And one
payment of the order that could not be stored kept the answer about the payment itself from being
stored, so a capture stayed unseen. Real PostgreSQL, invented payments, no call to Razorpay.
"""

from collections.abc import Callable
from dataclasses import replace
from typing import Any, cast

import pytest
from sqlalchemy import func, select

from app.db.models.payment_truth import PaymentEvidenceRecord, PaymentTruthReconciliationState
from app.db.models.recovery import RecoveryCase
from app.db.models.webhook import WebhookEvent
from app.domain.guard.verdict import GuardReason, Verdict
from app.integrations.razorpay.orders import RazorpayOrderPayment, RazorpayOrderProviderError
from app.services import payment_truth_reconciliation as reconciliation
from app.services.order_registration_service import store_order_payments
from app.services.payment_check_service import check_purchase_payments_now
from app.services.payment_truth_reconciliation import (
    DEFAULT_MAX_ATTEMPTS,
    PaymentTruthReconciliationResult,
    reconcile_payment_truth_batch,
    request_payment_checks,
    versions_of_order,
)
from app.services.purchase_evidence import load_purchase_facts
from app.services.recovery_purchase_view import _checks_of
from tests.test_collect_guard_integration import ask, ready
from tests.test_payment_check_schedule_integration import DAY, HOUR, listed
from tests.test_purchase_recovery_integration import AMOUNT, Shop, at, mark_orders_checked, shop
from tests.test_razorpay_is_asked_without_locks_integration import (
    Razorpay,
    check,
    checks,
    razorpay,
    truth,
)

__all__ = ["shop"]
pytestmark = pytest.mark.asyncio
Broken = Callable[[str], None]


def other_amount(shop: Shop, name: str) -> RazorpayOrderPayment:
    """A capture that contradicts the stored amount of this payment. It can never be stored."""
    return listed(shop, name, "captured").model_copy(update={"amount_minor": AMOUNT + 1})


async def two_failed(shop: Shop, own: str = "captured") -> Razorpay:
    """Both payments of the order are stored as failed. The answer about "b" does not fit."""
    await shop.webhook("a", "failed", 0)
    await shop.webhook("b", "failed", 0.1)
    await mark_orders_checked(shop)
    return replace(razorpay(shop), payments=(listed(shop, "a", own), other_amount(shop, "b")))


async def every_minute(shop: Shop, provider: Razorpay, start: float, end: float) -> None:
    minute = start
    while minute < end:
        await check(shop, provider, minute)
        minute += 1


async def use_up(
    shop: Shop, provider: Razorpay, start: float = 3, tries: int = DEFAULT_MAX_ATTEMPTS
) -> float:
    """Returns the minute of the last quick try."""
    for number in range(tries):
        minute = start + number * 6
        assert (await check(shop, provider, minute)).persistence_failures == 1
    return minute


@pytest.fixture
def cannot_store(shop: Shop, monkeypatch: pytest.MonkeyPatch) -> Broken:
    """A fault of the database for one payment, as often as it is tried."""
    real, broken = reconciliation.project_provider_payment, set[str]()

    async def project(session: Any, **said: Any) -> Any:
        if said["payment"].payment_id in broken:
            raise ConnectionError("lost")
        return await real(session, **said)

    monkeypatch.setattr(reconciliation, "project_provider_payment", project)
    return lambda name: broken.add(shop.payment_id(name))


# --- It hides nothing else. ---


async def test_a_capture_is_seen_although_another_payment_cannot_be_stored(shop: Shop) -> None:
    provider = await two_failed(shop)
    result = await check(shop, provider, 3)
    assert (result.projected, result.persistence_failures, result.unavailable) == (1, 1, 0)
    assert await truth(shop) == ("captured", "late_authorization", 2, 2)
    purchase = await shop.purchase()
    assert (purchase.status, purchase.paid_provider_payment_id) == ("paid", shop.payment_id("a"))
    # Nothing of what does not fit is stored, not even as a refused event.
    assert (await shop.attempt("b")).amount_minor == AMOUNT
    assert (await truth(shop, "b"))[0] == "failed"
    async with shop.sessions() as session:
        assert not await session.scalar(
            select(func.count())
            .select_from(WebhookEvent)
            .where(WebhookEvent.provider_event_id.like(f"provider-api:{shop.payment_id('b')}%"))
        )
    # The new version of the payment does not take the count or the pause away.
    control = await checks(shop)
    assert (control.attempt_count, control.payment_state_version) == (1, 2)
    await check(shop, provider, 3.1)
    assert provider.asked == 1
    await check(shop, provider, 6)
    assert (await checks(shop)).attempt_count == 2


async def test_another_payment_is_seen_too(shop: Shop, cannot_store: Broken) -> None:
    """A later payment of the same order, when an earlier one fails with an error."""
    await shop.webhook("a", "failed", 0)
    await mark_orders_checked(shop)
    cannot_store("b")
    provider = razorpay(shop, ("a", "failed"), ("b", "failed"), ("c", "captured"))
    result = await check(shop, provider, 3)
    assert (result.projected, result.persistence_failures) == (1, 1)
    assert (await truth(shop, "c"))[0] == "captured"
    assert (await shop.purchase()).status == "paid"


async def test_an_order_that_cannot_be_stored_hides_no_payment(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    await shop.webhook("a", "failed", 0)

    async def lost(*_args: object, **_kwargs: object) -> None:
        raise ConnectionError("lost")

    monkeypatch.setattr(reconciliation, "_store_shop_reference", lost)
    # Before, this error ended the whole round of the worker.
    result = await check(shop, razorpay(shop, ("a", "captured")), 3)
    assert (result.projected, result.persistence_failures) == (1, 1)
    purchase = await shop.purchase()
    assert (purchase.status, purchase.merchant_reference_checked_at) == ("paid", None)
    assert (await checks(shop)).attempt_count == 1


async def test_a_reported_order_stores_what_can_be_stored(shop: Shop) -> None:
    provider = await two_failed(shop)
    said = (other_amount(shop, "b"), listed(shop, "c", "captured"))
    async with shop.sessions() as session:
        versions = await versions_of_order(
            session, provider="razorpay", provider_order_id=shop.order_id
        )
    with pytest.raises(ValueError, match="refused this payment"):
        await store_order_payments(shop.sessions, said, versions=versions, now=at(3))
    assert provider.asked == 0
    assert (await truth(shop, "c"))[0] == "captured"
    assert (await shop.purchase()).status == "paid"


# --- It is counted, and a person sees it. ---


@pytest.mark.parametrize("unstorable", ["another payment", "the payment itself"])
async def test_the_questions_end_and_a_person_sees_why(
    shop: Shop, cannot_store: Broken, unstorable: str
) -> None:
    if unstorable == "another payment":
        provider = await two_failed(shop, "failed")
    else:
        await shop.webhook("a", "failed", 0)
        await mark_orders_checked(shop)
        cannot_store("a")
        provider = razorpay(shop, ("a", "captured"))
    await every_minute(shop, provider, 3, 30)
    control = await checks(shop)
    assert provider.asked == control.attempt_count == DEFAULT_MAX_ATTEMPTS
    assert control.blocked_reason == "answer_not_stored"
    assert control.exhausted_at is not None
    # The slow tries: after 1, 2, 4 and 8 hours. Before, it was about one question a minute.
    await every_minute(shop, provider, 30, 10 * HOUR)
    assert provider.asked == DEFAULT_MAX_ATTEMPTS + 3

    control = await checks(shop)
    view = _checks_of(control)
    assert (view["checks"], view["last_checked_at"]) == ("not_stored", None)
    assert view["next_check_at"] == control.next_retry_at
    attempt = await shop.attempt("a")
    result = await reconcile_payment_truth_batch(
        shop.sessions,
        provider=cast(Any, provider),
        reference_time=at(10 * HOUR),
        batch_size=10,
        payment_attempt_ids=[attempt.id],
    )
    assert result.not_stored_controls >= 1
    assert result.exhausted_controls >= result.not_stored_controls


async def test_the_last_quick_try_is_reported_as_used_up(shop: Shop) -> None:
    provider = await two_failed(shop)
    results: list[PaymentTruthReconciliationResult] = [
        await check(shop, provider, 3 + number * 6) for number in range(DEFAULT_MAX_ATTEMPTS)
    ]
    assert [item.exhausted for item in results] == [0, 0, 0, 0, 1]


async def test_razorpay_is_not_called_silent(shop: Shop) -> None:
    provider = await two_failed(shop)
    await use_up(shop, provider)
    control = await checks(shop)
    assert (control.consecutive_failures, control.circuit_open_until) == (0, None)
    async with shop.sessions() as session:
        assert not await session.scalar(
            select(func.count())
            .select_from(PaymentEvidenceRecord)
            .where(
                PaymentEvidenceRecord.payment_attempt_id == control.payment_attempt_id,
                PaymentEvidenceRecord.fact_name == "provider.available",
            )
        )
    # The same tries again are no new facts about the payment.
    assert (await truth(shop))[2:] == (2, 2)


async def test_silence_and_unstorable_answers_share_one_budget(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = await two_failed(shop, "failed")
    await check(shop, provider, 3)
    real = Razorpay.fetch_order_payments

    async def silent(_self: Razorpay, _order_id: str) -> None:
        raise RazorpayOrderProviderError("no answer", retryable=True)

    monkeypatch.setattr(Razorpay, "fetch_order_payments", silent)
    await check(shop, provider, 9)
    control = await checks(shop)
    assert (control.attempt_count, control.consecutive_failures) == (2, 1)
    monkeypatch.setattr(Razorpay, "fetch_order_payments", real)
    await check(shop, provider, 15)
    control = await checks(shop)
    assert (control.attempt_count, control.consecutive_failures) == (3, 0)


# --- It heals by itself. ---


@pytest.mark.parametrize("used_up", [False, True])
async def test_when_it_fits_again_everything_is_as_before(shop: Shop, used_up: bool) -> None:
    provider = await two_failed(shop, "failed")
    last = await use_up(shop, provider) if used_up else 3
    if not used_up:
        await check(shop, provider, last)
    provider.payments = (listed(shop, "a", "failed"), listed(shop, "b", "captured"))
    later = last + (HOUR + 1 if used_up else 3)
    assert (await check(shop, provider, later)).persistence_failures == 0
    assert (await shop.purchase()).status == "paid"
    control = await checks(shop)
    assert (control.attempt_count, control.blocked_reason, control.exhausted_at) == (0, None, None)
    assert control.last_success_at == at(later)
    assert _checks_of(control)["checks"] == "active"


async def test_when_even_the_count_cannot_be_stored_it_is_asked_again_later(
    shop: Shop, cannot_store: Broken, monkeypatch: pytest.MonkeyPatch
) -> None:
    await shop.webhook("a", "failed", 0)
    await mark_orders_checked(shop)
    cannot_store("a")
    provider = razorpay(shop, ("a", "captured"))

    def lost(*_args: object, **_kwargs: object) -> bool:
        raise ConnectionError("lost")

    with monkeypatch.context() as broken:
        broken.setattr(reconciliation, "_count_unstored_answer", lost)
        assert (await check(shop, provider, 3)).persistence_failures == 1
    assert (await checks(shop)).attempt_count == 0
    await check(shop, provider, 3.5)
    assert provider.asked == 1
    await check(shop, provider, 4.1)
    assert (provider.asked, (await checks(shop)).attempt_count) == (2, 1)


async def test_an_event_starts_the_checks_again(shop: Shop, cannot_store: Broken) -> None:
    await shop.webhook("a", "failed", 0)
    await mark_orders_checked(shop)
    cannot_store("a")
    provider = razorpay(shop, ("a", "captured"))
    provider.meanwhile = lambda: shop.webhook("a", "authorized", 3.1)
    await check(shop, provider, 3)
    # This answer was behind the event. It says nothing about the payment as it is now.
    assert (await checks(shop)).attempt_count == 0
    last = await use_up(shop, provider, 6)
    await shop.webhook("a", "captured", last + 1)
    await check(shop, provider, last + 4)
    assert (await checks(shop)).attempt_count == 1


# --- How it meets the other rules. ---


async def test_the_pause_is_kept_but_a_person_can_ask(shop: Shop) -> None:
    provider = await two_failed(shop)
    purchase = await shop.purchase()
    await check(shop, provider, 3)
    pause = (await checks(shop)).next_retry_at
    async with shop.sessions.begin() as session:
        await check_purchase_payments_now(session, purchase_id=purchase.id, now=at(3.1))
    assert (await checks(shop)).next_retry_at == pause
    last = await use_up(shop, provider, 9, DEFAULT_MAX_ATTEMPTS - 1)
    async with shop.sessions.begin() as session:
        await check_purchase_payments_now(session, purchase_id=purchase.id, now=at(last + 5))
        control = await session.get_one(
            PaymentTruthReconciliationState, (await shop.attempt("a")).id
        )
        assert control.next_retry_at is not None
        assert control.next_retry_at > at(last + HOUR - 1)
        await request_payment_checks(session, purchase_ids=[purchase.id], requested_at=at(last + 5))
    asked = provider.asked
    await check(shop, provider, last + 5)
    assert provider.asked == asked + 1


async def test_a_wish_during_the_question_is_not_lost(shop: Shop) -> None:
    provider = await two_failed(shop)
    last = await use_up(shop, provider)
    purchase = await shop.purchase()

    async def meanwhile() -> None:
        async with shop.sessions.begin() as session:
            await request_payment_checks(
                session, purchase_ids=[purchase.id], requested_at=at(last + 62)
            )
            control = await session.get_one(
                PaymentTruthReconciliationState, (await shop.attempt("a")).id
            )
            control.next_retry_at = at(last + 63)

    provider.meanwhile = meanwhile
    await check(shop, provider, last + 61)
    assert (await checks(shop)).next_retry_at == at(last + 63)


@pytest.mark.parametrize("recovery_is_open", [True, False])
async def test_after_a_week_only_an_open_recovery_asks_on(
    shop: Shop, recovery_is_open: bool
) -> None:
    case_id = await shop.failed_case()
    await shop.webhook("b", "failed", 0.1)
    await mark_orders_checked(shop)
    if not recovery_is_open:
        async with shop.sessions.begin() as session:
            case = await session.get_one(RecoveryCase, case_id)
            case.status, case.closed_at, case.close_reason = "cancelled", at(1), "test"
    provider = replace(razorpay(shop), payments=(listed(shop, "a"), other_amount(shop, "b")))
    last = await use_up(shop, provider, 8 * DAY)
    control = await checks(shop)
    assert control.blocked_reason == "answer_not_stored"
    assert control.next_retry_at == (at(last + 3 * HOUR) if recovery_is_open else None)
    assert _checks_of(control)["checks"] == "not_stored"


async def test_half_an_answer_allows_nobody_to_collect(shop: Shop, cannot_store: Broken) -> None:
    """Razorpay names a payment that succeeded, and it cannot be stored. The failure of the other
    one is fresh then, but it does not show that nothing was paid."""
    case_id = await ready(shop)
    await mark_orders_checked(shop)
    assert (await ask(shop, 3)).verdict is Verdict.ALLOW
    cannot_store("b")
    provider = razorpay(shop, ("a", "failed"), ("b", "captured"))
    await check(shop, provider, 4)
    answer = await ask(shop, 5)
    assert (answer.verdict, answer.reason) == (Verdict.WAIT, GuardReason.TRUTH_TOO_OLD)
    async with shop.sessions() as session:
        facts = await load_purchase_facts(session, recovery_case_id=case_id, as_of=at(5))
    (payment,) = facts.payments
    assert (payment.last_verified_at, payment.stale_at(at(5))) == (None, True)
    assert payment.provider_silent is False


async def test_the_other_payments_of_the_round_are_asked_about(
    shop: Shop, cannot_store: Broken
) -> None:
    provider = await two_failed(shop, "failed")
    cannot_store("a")
    attempts = [(await shop.attempt(name)).id for name in ("a", "b")]
    result = await reconcile_payment_truth_batch(
        shop.sessions,
        provider=cast(Any, provider),
        reference_time=at(3),
        batch_size=10,
        payment_attempt_ids=attempts,
    )
    assert (result.checked, result.provider_calls, result.persistence_failures) == (2, 2, 1)
