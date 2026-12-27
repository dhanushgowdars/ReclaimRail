"""Payments that only our recovery link names: found, or given up with a reason (A3).

Without this the outcome of such a purchase stays unknown, and only customers who were contacted
can have a link. Razorpay is an in-memory stand-in.
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, update

from app.db.models.payment import PaymentAttempt
from app.db.models.payment_truth import MissingPaymentCheck
from app.db.models.purchase import Purchase
from app.db.models.webhook import WebhookEvent
from app.integrations.razorpay.orders import (
    RazorpayOrderPayment,
    RazorpayOrderProviderError,
    RazorpayProviderFailureKind,
    _status_failure_kind,
)
from app.services import missing_payment_service
from app.services.missing_payment_service import (
    PAUSES,
    MissingPaymentResult,
    find_missing_payments,
)
from tests.test_purchase_recovery_integration import AMOUNT, Shop, at
from tests.test_purchase_recovery_integration import shop as shop


class Crash(BaseException):
    """The process ends in the middle of a question."""


@dataclass
class Orders:
    """Razorpay's list of payments by order. It counts the questions."""

    payments: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    error: RazorpayProviderFailureKind | None = None
    asked: list[str] = field(default_factory=list)
    refused: dict[str, RazorpayProviderFailureKind] = field(default_factory=dict)
    status_code: int | None = None

    async def fetch_order(self, order_id: str) -> Any:
        raise AssertionError("only payments are read")

    async def fetch_order_payments(self, order_id: str) -> tuple[RazorpayOrderPayment, ...]:
        self.asked.append(order_id)
        kind = self.refused.get(order_id, self.error)
        if kind is not None:
            raise RazorpayOrderProviderError(
                "no answer", retryable=True, status_code=self.status_code, kind=kind
            )
        return tuple(
            RazorpayOrderPayment.model_validate(item) for item in self.payments.get(order_id, [])
        )


@pytest_asyncio.fixture(autouse=True)
async def alone(shop: Shop) -> AsyncIterator[None]:
    """What other tests left behind would be asked about here too."""
    async with shop.sessions.begin() as session:
        await session.execute(delete(MissingPaymentCheck))
        while await missing_payment_service._note_missing(session, at(0)):
            pass
        await session.execute(update(MissingPaymentCheck).values(next_try_at=None, found_at=at(0)))
    yield


async def ask(
    shop: Shop, orders: Orders | None, minute: float, *, own: str | None = None
) -> MissingPaymentResult:
    return await find_missing_payments(
        shop.sessions, provider=orders, own_account_id=own or shop.account_id, now=at(minute)
    )


async def row(shop: Shop) -> MissingPaymentCheck:
    purchase = (await shop.purchase()).id
    async with shop.sessions() as session:
        found = await session.scalar(
            select(MissingPaymentCheck).where(MissingPaymentCheck.purchase_id == purchase)
        )
    assert found is not None
    return found


def paid(shop: Shop, order_id: str, **changes: Any) -> dict[str, Any]:
    return {
        "id": shop.payment_id("link"),
        "amount": AMOUNT,
        "currency": "INR",
        "status": "captured",
        "order_id": order_id,
        "method": "upi",
        "created_at": int(at(10).timestamp()),
        "amount_refunded": 0,
    } | changes


async def paid_link(shop: Shop) -> str:
    """The customer paid on the link, and the event of the payment was lost."""
    case_id, action_id = await shop.case_with_link()
    shop.links.pay(shop.payment_id("link"))
    (link,) = shop.links.links.values()
    link["order_id"] = f"order_link_{shop.order_id[-20:]}"
    assert await shop.reconcile(case_id, action_id, 12) == "recovered"
    order_id = (await shop.action(action_id)).provider_order_id
    assert order_id is not None
    return order_id


@pytest.mark.asyncio
@pytest.mark.parametrize("refunded", [0, AMOUNT])
async def test_a_payment_that_only_the_link_names_is_read_and_stored(
    shop: Shop, refunded: int
) -> None:
    order_id = await paid_link(shop)
    before = await shop.purchase()
    status = "refunded" if refunded else "captured"
    orders = Orders({order_id: [paid(shop, order_id, status=status, amount_refunded=refunded)]})

    # The event may still come. Until then Razorpay is not asked.
    assert (await ask(shop, orders, 13)).noted == 1
    assert orders.asked == []
    done = await ask(shop, orders, 16)
    assert (done.asked, done.found, done.waiting) == (1, 1, 0)
    assert orders.asked == [order_id], "the order of the link first, and no other one"

    attempt = await shop.attempt("link")
    assert (attempt.current_state, attempt.amount_refunded_minor) == (status, refunded)
    after = await shop.purchase()
    # The same payment, only better known: no second success and no other source.
    assert (after.id, after.status, after.paid_source, after.paid_provider_payment_id) == (
        before.id,
        "paid",
        "recovery_link",
        shop.payment_id("link"),
    )
    assert after.possible_double_payment_at is None
    assert (await row(shop)).found_at == at(16)
    await ask(shop, orders, 60 * 24 * 30)
    assert len(orders.asked) == 1


@pytest.mark.asyncio
async def test_with_the_switch_off_the_gap_is_noted_and_nobody_is_asked(shop: Shop) -> None:
    order_id = await paid_link(shop)
    assert (await ask(shop, None, 13)).noted == 1
    # Longer than all nine tries would take. None of them is used up.
    for minute in (16, 60, 60 * 24 * 5):
        result = await ask(shop, None, minute)
        assert (result.asked, result.found, result.waiting) == (0, 0, 1)
    assert (await row(shop)).tries == 0
    # Switched on later: the note is still there.
    orders = Orders({order_id: [paid(shop, order_id)]})
    assert (await ask(shop, orders, 60 * 24 * 5 + 1)).found == 1
    assert orders.asked == [order_id]


@pytest.mark.asyncio
async def test_with_the_switch_off_its_own_event_still_closes_the_note(shop: Shop) -> None:
    order_id = await paid_link(shop)
    await ask(shop, None, 13)
    await shop.webhook("link", "captured", 20, order_id=order_id)
    result = await ask(shop, None, 21)
    assert (result.found, result.waiting) == (1, 0)
    assert (await row(shop)).found_at == at(21)


@pytest.mark.asyncio
async def test_its_own_event_makes_the_question_needless(shop: Shop) -> None:
    order_id = await paid_link(shop)
    orders = Orders()
    await ask(shop, orders, 13)
    await shop.webhook("link", "captured", 14, order_id=order_id)
    assert (await ask(shop, orders, 16)).found == 1
    assert orders.asked == []


@pytest.mark.asyncio
@pytest.mark.parametrize("why", ["not_listed", "timeout", "crash"])
async def test_the_questions_end_and_say_why(shop: Shop, why: str) -> None:
    await paid_link(shop)
    orders = Orders(error=RazorpayProviderFailureKind.READ_TIMEOUT if why == "timeout" else None)
    await ask(shop, orders, 13)
    if why == "crash":

        async def crash(order_id: str) -> Any:
            orders.asked.append(order_id)
            raise Crash

        orders.fetch_order_payments = crash  # type: ignore[method-assign]
    minute = 15.0
    for tries, pause in enumerate(PAUSES, start=1):
        if why == "crash":
            with pytest.raises(Crash):
                await ask(shop, orders, minute)
        else:
            assert (await ask(shop, orders, minute)).asked == 1
        asked = len(orders.asked)
        await ask(shop, orders, minute + 1)
        assert len(orders.asked) == asked, "not before its pause is over"
        assert (await row(shop)).tries == tries
        minute += pause / timedelta(minutes=1)
    last = await ask(shop, orders, minute)
    known = await row(shop)
    assert last.asked == 0 and last.given_up_in_all == 1
    assert known.given_up_at is not None and known.next_try_at is None
    assert (
        known.last_problem
        == {"not_listed": "not_on_its_orders", "timeout": "read_timeout", "crash": "no_answer"}[why]
    )
    asked = len(orders.asked)
    await ask(shop, orders, minute + 60 * 24 * 30)
    assert len(orders.asked) == asked


@pytest.mark.asyncio
async def test_a_payment_of_an_invented_purchase_is_never_asked_about(shop: Shop) -> None:
    await paid_link(shop)
    async with shop.sessions.begin() as session:
        for event in await session.scalars(
            select(WebhookEvent).where(WebhookEvent.account_id == shop.account_id)
        ):
            event.payload = event.payload | {
                "reclaimrail_evidence_source": " Controlled_Synthetic "
            }
    orders = Orders()
    await ask(shop, orders, 13)
    assert (await ask(shop, orders, 16)).given_up == 1
    assert orders.asked == []
    assert (await row(shop)).last_problem == "controlled_synthetic"


@pytest.mark.asyncio
async def test_an_answer_that_does_not_fit_stores_nothing(shop: Shop) -> None:
    order_id = await paid_link(shop)
    orders = Orders({order_id: [paid(shop, "order_of_somebody_else")]})
    await ask(shop, orders, 13)
    assert (await ask(shop, orders, 16)).found == 0
    assert (await row(shop)).last_problem == "payments_of_another_order"
    async with shop.sessions() as session:
        assert (
            await session.scalar(
                select(PaymentAttempt.id).where(
                    PaymentAttempt.provider_payment_id == shop.payment_id("link")
                )
            )
            is None
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("why", ["validation_rejected", "malformed_response", "another_order"])
async def test_one_order_without_a_good_answer_does_not_hide_the_next(shop: Shop, why: str) -> None:
    link_order = await paid_link(shop)
    orders = Orders({shop.order_id: [paid(shop, shop.order_id)]})
    if why == "another_order":
        orders.payments[link_order] = [paid(shop, "order_of_somebody_else", id="pay_foreign")]
    else:
        orders.refused[link_order] = RazorpayProviderFailureKind(why)
    await ask(shop, orders, 13)
    assert (await ask(shop, orders, 16)).found == 1
    assert orders.asked == [link_order, shop.order_id]


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [401, 403, 429])
async def test_an_answer_about_our_key_ends_the_question(shop: Shop, status: int) -> None:
    link_order = await paid_link(shop)
    orders = Orders({shop.order_id: [paid(shop, shop.order_id)]})
    orders.refused[link_order] = _status_failure_kind(status)
    orders.status_code = status
    await ask(shop, orders, 13)
    assert (await ask(shop, orders, 16)).found == 0
    assert orders.asked == [link_order]


@pytest.mark.asyncio
async def test_a_purchase_of_another_shop_is_never_asked_about(shop: Shop) -> None:
    await paid_link(shop)
    orders = Orders()
    await ask(shop, orders, 13, own="acc_of_our_key")
    assert (await ask(shop, orders, 16, own="acc_of_our_key")).given_up == 1
    assert orders.asked == []
    assert (await row(shop)).last_problem == "another_account"


@pytest.mark.asyncio
@pytest.mark.parametrize("tries", [0, len(PAUSES) - 1])
@pytest.mark.parametrize("closed_by_another", [False, True])
async def test_an_event_during_a_question_closes_it_as_found(
    shop: Shop, tries: int, closed_by_another: bool
) -> None:
    """Also during the last try, and also if a process with the switch off closed it first."""
    order_id = await paid_link(shop)
    orders = Orders()
    await ask(shop, orders, 13)
    async with shop.sessions.begin() as session:
        await session.execute(
            update(MissingPaymentCheck)
            .where(MissingPaymentCheck.provider_payment_id == shop.payment_id("link"))
            .values(tries=tries)
        )

    async def meanwhile(order: str) -> tuple[RazorpayOrderPayment, ...]:
        if order == order_id:
            await shop.webhook("link", "captured", 15.5, order_id=order_id)
            if closed_by_another:
                await ask(shop, None, 16)
        return ()

    orders.fetch_order_payments = meanwhile  # type: ignore[method-assign]
    assert (await ask(shop, orders, 16)).given_up == 0
    known = await row(shop)
    assert (known.found_at, known.given_up_at, known.last_problem) == (at(16), None, None)


@pytest.mark.asyncio
async def test_a_purchase_without_a_link_is_treated_alike(shop: Shop) -> None:
    """Whoever paid it: the same question for a purchase that nobody was contacted about."""
    await shop.webhook("a", "failed", 0)
    async with shop.sessions.begin() as session:
        await session.execute(
            update(Purchase)
            .where(Purchase.provider_reference == shop.order_id)
            .values(
                status="paid",
                paid_at=at(5),
                paid_source="customer_payment",
                paid_provider_payment_id=shop.payment_id("link"),
            )
        )
    orders = Orders({shop.order_id: [paid(shop, shop.order_id)]})
    await ask(shop, orders, 13)
    assert (await ask(shop, orders, 16)).found == 1
    assert (await shop.attempt("link")).current_state == "captured"


@pytest.mark.asyncio
async def test_too_many_requests_lets_every_question_rest(shop: Shop) -> None:
    """It is about our key. The rows that were not asked lose no try and wait a minute."""
    await paid_link(shop)
    orders = Orders(error=RazorpayProviderFailureKind.RATE_LIMITED)
    await ask(shop, orders, 13)
    others = [f"{shop.payment_id('other')}_{number}" for number in range(3)]
    async with shop.sessions.begin() as session:
        for name in others:
            session.add(
                MissingPaymentCheck(
                    provider="razorpay",
                    provider_payment_id=name,
                    purchase_id=(await shop.purchase()).id,
                    noted_at=at(13),
                    next_try_at=at(15),
                )
            )
    assert (await ask(shop, orders, 16)).asked == 1
    for second in range(1, 60):
        assert (await ask(shop, orders, 16 + second / 60)).asked == 0
    assert len(orders.asked) == 1
    async with shop.sessions() as session:
        tries = await session.scalars(
            select(MissingPaymentCheck.tries)
            .where(MissingPaymentCheck.noted_at == at(13))
            .order_by(MissingPaymentCheck.tries)
        )
        assert tries.all() == [0, 0, 0, 1]
    assert (await ask(shop, orders, 17)).asked == 1


@pytest.mark.asyncio
async def test_a_fault_in_one_row_ends_only_its_own_question(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    order_id = await paid_link(shop)
    orders = Orders({order_id: [paid(shop, order_id)]})
    await ask(shop, orders, 13)

    async def broken(*_: Any, **__: Any) -> None:
        raise RuntimeError("a deadlock, for example")

    with monkeypatch.context() as patched:
        patched.setattr(missing_payment_service, "store_order_payments", broken)
        assert (await ask(shop, orders, 16)).asked == 1
    known = await row(shop)
    assert (known.tries, known.last_problem) == (1, "RuntimeError")
    assert (await ask(shop, orders, 30)).found == 1


@pytest.mark.asyncio
async def test_with_many_orders_each_try_asks_about_the_next_ones(shop: Shop) -> None:
    order_id = await paid_link(shop)
    purchase = (await shop.purchase()).id
    newer = [f"order_{number}_{shop.order_id[-20:]}" for number in range(6)]
    for number, name in enumerate(newer):
        await shop.webhook(f"n{number}", "failed", 11, order_id=name)
    async with shop.sessions.begin() as session:
        await session.execute(
            update(Purchase)
            .where(Purchase.provider_reference.in_(newer))
            .values(joined_into_id=purchase, joined_at=at(11), created_at=at(60 * 24 * 365))
        )
    orders = Orders({order_id: [paid(shop, order_id)]})
    await ask(shop, orders, 13)
    assert (await ask(shop, orders, 16)).found == 0
    assert set(orders.asked) <= set(newer) and len(orders.asked) == 5
    assert (await ask(shop, orders, 30)).found == 1
