"""Razorpay's answer names no shop. The signed event that follows does (T-140).

The real services against PostgreSQL. Razorpay is a stand-in in memory.
"""

import asyncio
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import func, select, text, update

from app.db.models.payment import PaymentAttempt
from app.db.models.purchase import Purchase
from app.db.models.webhook import WebhookEvent
from app.integrations.razorpay.orders import RazorpayOrderPayment
from app.services import payment_projector
from app.services.payment_truth_reconciliation import project_provider_payment
from app.services.payment_webhook_processor import (
    PaymentWebhookDisposition,
    process_canonical_payment_webhook,
)
from tests.money_check import money_of
from tests.test_purchase_recovery_integration import AMOUNT, Shop, at, shop
from tests.test_refund_finality_integration import answer_of, store_refund

__all__ = ["shop"]
PROJECTED, FAILED = PaymentWebhookDisposition.PROJECTED, PaymentWebhookDisposition.FAILED


@pytest_asyncio.fixture
async def stranger(shop: Shop) -> AsyncIterator[Shop]:
    """The same order and payments, named by an event of another account."""
    other = Shop(
        sessions=shop.sessions,
        account_id=f"acc_other_{shop.order_id[-20:]}",
        order_id=shop.order_id,
    )
    yield other
    await other.cleanup()


async def answered(shop: Shop, name: str = "a", status: str = "captured", **more: Any) -> None:
    """Razorpay answers a question of ours before its event arrives."""
    answer = RazorpayOrderPayment.model_validate(
        answer_of(shop, name, 0).model_dump(by_alias=True) | {"status": status} | more
    )
    async with shop.sessions.begin() as session:
        await project_provider_payment(session, payment=answer, observed_at=at(5))
    assert (await shop.attempt(name)).account_id is None


def number(shop: Shop) -> str:
    return f"P-{shop.order_id[-20:]}"


def notes(shop: Shop) -> dict[str, Any]:
    return {"notes": {"purchase_id": number(shop)}}


async def everything(shop: Shop) -> list[str]:
    """Every row about these payments and their purchases, as text."""
    mark = {"mark": f"%{shop.order_id[-20:]}%"}
    async with shop.sessions() as session:
        found: list[str] = []
        for statement in (
            "SELECT p::text FROM payment_attempts p WHERE provider_payment_id LIKE :mark",
            "SELECT p::text FROM purchases p WHERE provider_reference LIKE :mark",
            "SELECT t::text FROM payment_state_transitions t JOIN payment_attempts p"
            " ON p.id = t.payment_attempt_id WHERE p.provider_payment_id LIKE :mark",
            "SELECT s::text FROM payment_truth_snapshots s JOIN payment_attempts p"
            " ON p.id = s.payment_attempt_id WHERE p.provider_payment_id LIKE :mark",
            "SELECT n::text FROM payment_refund_notices n JOIN payment_attempts p"
            " ON p.id = n.payment_attempt_id WHERE p.provider_payment_id LIKE :mark",
        ):
            found += sorted(await session.scalars(text(statement), mark))
    return found


async def root_of(shop: Shop) -> Purchase:
    order = await shop.purchase()
    assert order.joined_into_id is not None
    async with shop.sessions() as session:
        return await session.get_one(Purchase, order.joined_into_id)


# --- The shop is learned. -----------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["captured", "failed"])
async def test_an_event_that_changes_no_state_still_names_the_shop(shop: Shop, status: str) -> None:
    await answered(shop, status=status)
    before = await shop.attempt("a")
    assert await shop.webhook("a", status, 6) is PROJECTED
    after, purchase = await shop.attempt("a"), await shop.purchase()
    assert (after.current_state, after.state_version) == (before.current_state, 1)
    assert after.account_id == purchase.account_id == shop.account_id
    if status == "captured":
        # The entry of a shop finds it now.
        assert [check.purchase_id for check in await money_of(shop, 60)] == [purchase.id]


@pytest.mark.asyncio
async def test_an_older_event_names_the_shop_and_moves_nothing_back(shop: Shop) -> None:
    await answered(shop)
    assert await shop.webhook("a", "authorized", 4) is PROJECTED
    attempt = await shop.attempt("a")
    assert (attempt.current_state, attempt.account_id) == ("captured", shop.account_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["a", "b"])
async def test_the_purchase_of_a_joined_order_learns_its_shop(shop: Shop, name: str) -> None:
    """The order was joined before anybody named the shop. ``b`` is a new payment of that order."""
    await answered(shop, status="failed", **notes(shop))
    assert ((root := await root_of(shop)).account_id, root.provider_reference) == (
        None,
        f":{number(shop)}",
    )
    assert await shop.webhook(name, "failed", 6) is PROJECTED
    root = await root_of(shop)
    assert root.account_id == shop.account_id
    assert root.provider_reference == f"{shop.account_id}:{number(shop)}"
    # The next order with this number finds the same purchase.
    second = f"order_2{shop.order_id[-20:]}"
    assert await shop.webhook("c", "failed", 7, order_id=second, extra=notes(shop)) is PROJECTED
    assert (await shop.attempt("c")).purchase_id == root.id
    assert await merchant_rows(shop) == 1


async def merchant_rows(shop: Shop) -> int:
    async with shop.sessions() as session:
        return int(
            await session.scalar(
                select(func.count())
                .select_from(Purchase)
                .where(
                    Purchase.reference_type == "merchant",
                    Purchase.provider_reference.contains(shop.order_id[-20:]),
                )
            )
            or 0
        )


@pytest.mark.asyncio
async def test_two_orders_of_one_purchase_learn_their_shop_at_the_same_time(shop: Shop) -> None:
    second = f"order_2{shop.order_id[-20:]}"
    await answered(shop, status="failed", **notes(shop))
    await answered(shop, "b", status="failed", order_id=second, **notes(shop))
    for minute in (6, 7, 8):
        done = await asyncio.gather(
            shop.webhook("a", "failed", minute),
            shop.webhook("b", "failed", minute, order_id=second),
            shop.webhook("c", "failed", minute, order_id=second, extra=notes(shop)),
        )
        assert set(done) == {PROJECTED}
    assert (await root_of(shop)).account_id == shop.account_id
    assert await merchant_rows(shop) == 1


# --- Another shop is refused once the shop is known. ----------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("known_by", ["the payment", "its order", "its purchase"])
@pytest.mark.parametrize("event", ["same state", "new state", "refund"])
async def test_an_event_of_another_account_changes_nothing(
    shop: Shop, stranger: Shop, known_by: str, event: str
) -> None:
    await answered(shop, status="failed" if event == "new state" else "captured", **notes(shop))
    if known_by == "the payment":
        await shop.webhook("a", "captured", 5.5)
    elif known_by == "its order":
        await shop.webhook("b", "failed", 5.5)
    else:
        # Another order of the same purchase named the shop. This one stays unnamed.
        second = f"order_2{shop.order_id[-20:]}"
        await shop.webhook("c", "failed", 5.5, order_id=second, extra=notes(shop))
        assert ((await shop.purchase()).account_id, (await root_of(shop)).account_id) == (
            None,
            shop.account_id,
        )
    if known_by != "the payment":
        assert (await shop.attempt("a")).account_id is None
    before = await everything(shop)
    if event == "refund":
        event_id = await store_refund(stranger, "a", "processed", 6)
        async with shop.sessions.begin() as session:
            done = (
                await process_canonical_payment_webhook(session, event_id, processed_at=at(6))
            ).disposition
    else:
        done = await stranger.webhook("a", "captured", 6)
    assert done is FAILED
    assert await everything(shop) == before
    # The right shop is still heard.
    assert await shop.webhook("a", "captured", 7) is PROJECTED
    assert (await shop.attempt("a")).account_id == shop.account_id


@pytest.mark.asyncio
@pytest.mark.parametrize("known_by", ["its order", "its purchase"])
@pytest.mark.parametrize("status", ["failed", "captured"])
async def test_the_first_event_of_a_payment_from_another_account_leaves_no_payment(
    shop: Shop, stranger: Shop, known_by: str, status: str
) -> None:
    """The payment itself is new. Its row used to stay with the other account for good."""
    if known_by == "its order":
        await shop.webhook("a", "failed", 0)
    else:
        await answered(shop, status="failed", **notes(shop))
        second = f"order_2{shop.order_id[-20:]}"
        await shop.webhook("c", "failed", 5.5, order_id=second, extra=notes(shop))
        assert ((await shop.purchase()).account_id, (await root_of(shop)).account_id) == (
            None,
            shop.account_id,
        )
    before = await everything(shop)
    event_id = await stored_event(stranger, "x", status, 6)
    # The event itself is kept as failed, also when it is worked on once more.
    for minute in (6, 7):
        assert await worked_on(shop, event_id, minute) == (FAILED, "failed", at(minute))
        assert await everything(shop) == before
    assert await shop.webhook("x", "captured", 8) is PROJECTED
    assert (await shop.attempt("x")).account_id == shop.account_id


@pytest.mark.asyncio
async def test_an_event_that_breaks_off_is_tried_again_from_the_beginning(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A trouble of the moment is no refusal: nothing is stored, and the next try works."""
    await shop.webhook("a", "failed", 0)
    before, whole = await everything(shop), payment_projector.record_webhook_transition_truth

    async def breaks(*_: Any, **__: Any) -> Any:
        raise ConnectionError("the line broke")

    event_id = await stored_event(shop, "x", "captured", 6)
    monkeypatch.setattr(payment_projector, "record_webhook_transition_truth", breaks)
    with pytest.raises(ConnectionError):
        await worked_on(shop, event_id, 6)
    assert await everything(shop) == before
    async with shop.sessions() as session:
        assert (await session.get_one(WebhookEvent, event_id)).processing_status == "received"
    monkeypatch.setattr(payment_projector, "record_webhook_transition_truth", whole)
    assert await worked_on(shop, event_id, 7) == (PROJECTED, "processed", at(7))


async def stored_event(shop: Shop, name: str, status: str, minute: float) -> UUID:
    """As the public address stores it. Nobody has worked on it yet."""
    entity = {
        "id": shop.payment_id(name),
        "entity": "payment",
        "amount": AMOUNT,
        "currency": "INR",
        "status": status,
        "order_id": shop.order_id,
        "method": "upi",
        "created_at": int(at(minute).timestamp()),
    }
    event = WebhookEvent(
        id=uuid4(),
        provider="razorpay",
        provider_event_id=f"evt_{uuid4().hex}",
        event_type=f"payment.{status}",
        account_id=shop.account_id,
        provider_created_at=at(minute),
        payload={
            "entity": "event",
            "account_id": shop.account_id,
            "event": f"payment.{status}",
            "contains": ["payment"],
            "payload": {"payment": {"entity": entity}},
            "created_at": int(at(minute).timestamp()),
        },
        payload_sha256=uuid4().hex * 2,
        processing_status="received",
        delivery_count=1,
        first_received_at=at(minute),
        last_received_at=at(minute),
    )
    async with shop.sessions.begin() as session:
        session.add(event)
    return event.id


async def worked_on(
    shop: Shop, event_id: UUID, minute: float
) -> tuple[PaymentWebhookDisposition, str, datetime | None]:
    """What came of it, and what the event says about itself afterwards."""
    async with shop.sessions.begin() as session:
        done = await process_canonical_payment_webhook(session, event_id, processed_at=at(minute))
    async with shop.sessions() as session:
        event = await session.get_one(WebhookEvent, event_id)
        return done.disposition, event.processing_status, event.processed_at


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["failed", "captured"])
async def test_an_order_without_a_shop_is_not_joined_to_the_number_of_a_shop(
    shop: Shop, status: str
) -> None:
    """Two shops may use the same number. Razorpay's answer does not say whose order it is."""
    two = Shop(
        sessions=shop.sessions,
        account_id=f"acc_two_{shop.order_id[-20:]}",
        order_id=f"order_t{shop.order_id[-20:]}",
    )
    try:
        await shop.webhook("a", "failed", 0, extra=notes(shop))
        first = await root_of(shop)
        await answered(shop, "q", status=status, order_id=two.order_id, **notes(shop))
        assert (await two.purchase()).joined_into_id is None
        assert await two.webhook("q", "captured", 7, extra=notes(shop)) is PROJECTED
        paid, unpaid = await root_of(two), await root_of(shop)
        assert (paid.account_id, unpaid.account_id) == (two.account_id, shop.account_id)
        assert (unpaid.id, unpaid.status) == (first.id, "unpaid")
        assert (await two.attempt("q")).current_state == "captured"
    finally:
        await two.cleanup()


@pytest.mark.asyncio
async def test_an_order_without_a_shop_joins_its_purchase_as_soon_as_an_event_names_the_shop(
    shop: Shop,
) -> None:
    await shop.webhook("a", "failed", 0, extra=notes(shop))
    second = f"order_2{shop.order_id[-20:]}"
    await answered(shop, "b", status="captured", order_id=second, **notes(shop))
    assert (await root_of(shop)).status == "unpaid"
    assert await shop.webhook("b", "captured", 6, order_id=second, extra=notes(shop)) is PROJECTED
    async with shop.sessions() as session:
        order = await session.scalar(select(Purchase).where(Purchase.provider_reference == second))
    assert order is not None and order.joined_into_id == (await root_of(shop)).id
    assert await merchant_rows(shop) == 1


@pytest.mark.asyncio
async def test_a_purchase_that_nobody_names_stays_without_a_shop(shop: Shop) -> None:
    await answered(shop, status="failed")
    await answered(shop)
    assert (await shop.purchase()).account_id is None


@pytest.mark.asyncio
async def test_a_name_that_is_taken_is_not_given_twice(shop: Shop) -> None:
    """Two rows of one number, as older versions could leave them. Nothing is joined by a guess."""
    await answered(shop, status="failed", **notes(shop))
    second = f"order_2{shop.order_id[-20:]}"
    async with shop.sessions.begin() as session:
        await session.execute(
            update(Purchase)
            .where(Purchase.provider_reference == f":{number(shop)}")
            .values(provider_reference=f":hidden-{number(shop)}")
        )
    await shop.webhook("c", "failed", 5.5, order_id=second, extra=notes(shop))
    async with shop.sessions.begin() as session:
        await session.execute(
            update(Purchase)
            .where(Purchase.provider_reference == f":hidden-{number(shop)}")
            .values(provider_reference=f":{number(shop)}")
        )
    assert await shop.webhook("a", "failed", 6) is PROJECTED
    assert (await root_of(shop)).account_id is None
    assert (await shop.attempt("a")).account_id == shop.account_id
    async with shop.sessions() as session:
        owners = await session.scalars(
            select(PaymentAttempt.account_id).where(
                PaymentAttempt.provider_payment_id.contains(shop.order_id[-20:])
            )
        )
        assert set(owners) == {shop.account_id}
