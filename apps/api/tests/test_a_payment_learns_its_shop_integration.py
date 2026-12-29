"""Razorpay's answer names no shop. The signed event that follows does (T-140).

The real services against PostgreSQL. Razorpay is a stand-in in memory.
"""

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import func, select, text, update

from app.db.models.payment import PaymentAttempt
from app.db.models.purchase import Purchase
from app.integrations.razorpay.orders import RazorpayOrderPayment
from app.services.payment_truth_reconciliation import project_provider_payment
from app.services.payment_webhook_processor import (
    PaymentWebhookDisposition,
    process_canonical_payment_webhook,
)
from tests.money_check import money_of
from tests.test_purchase_recovery_integration import Shop, at, shop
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


# --- Never another one. -------------------------------------------------------------------------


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
