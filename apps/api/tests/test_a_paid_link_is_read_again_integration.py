"""Our link was paid and counts as recovered. Then the link is read once more (T-150).

A second payment warns, and while it is open nothing counts as recovered. Once it went back, the
money of our link counts again. A new look at the link says only what it said before, so it may not
take that away for ever. The real services against PostgreSQL with a simulated Razorpay.
"""

from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.db.models.recovery_outcome import RecoveryOutcome, RecoveryOutcomeObservation
from app.db.models.webhook import WebhookEvent
from app.services.payment_webhook_processor import (
    PaymentWebhookDisposition,
    process_canonical_payment_webhook,
)
from tests.money_check import no_difference
from tests.test_purchase_recovery_integration import AMOUNT, Shop, at, shop
from tests.test_refund_finality_integration import (
    RECOVERED,
    TWICE,
    link_order,
    one_round,
    refund,
)
from tests.test_safe_core_integration import ledger

__all__ = ["shop"]
pytestmark = pytest.mark.asyncio


async def signed_event_of_the_link(shop: Shop, minute: float) -> None:
    """``payment_link.paid``, as Razorpay signs it: the link and beside it its payment."""
    (link,) = shop.links.links.values()
    now = int(at(minute).timestamp())
    payment = {
        "id": shop.payment_id("link"),
        "entity": "payment",
        "amount": AMOUNT,
        "currency": "INR",
        "status": "captured",
        "order_id": link_order(shop),
        "method": "upi",
        "created_at": int(at(4).timestamp()),
    }
    event = WebhookEvent(
        id=uuid4(),
        provider="razorpay",
        provider_event_id=f"evt_{uuid4().hex}",
        event_type="payment_link.paid",
        account_id=shop.account_id,
        provider_created_at=at(minute),
        payload={
            "entity": "event",
            "account_id": shop.account_id,
            "event": "payment_link.paid",
            "contains": ["payment_link", "payment"],
            "payload": {
                "payment_link": {"entity": link | {"updated_at": now}},
                "payment": {"entity": payment},
            },
            "created_at": now,
        },
        payload_sha256=uuid4().hex * 2,
        processing_status="received",
        delivery_count=1,
        first_received_at=at(minute),
        last_received_at=at(minute),
    )
    async with shop.sessions.begin() as session:
        session.add(event)
    async with shop.sessions.begin() as session:
        result = await process_canonical_payment_webhook(session, event.id, processed_at=at(minute))
    assert result.disposition is PaymentWebhookDisposition.PROJECTED


async def read_again(shop: Shop, how: str, ids: tuple[UUID, UUID], minute: float) -> None:
    if how == "asked":
        await shop.reconcile(*ids, minute)
    else:
        await signed_event_of_the_link(shop, minute)


async def paid_on_our_link(shop: Shop) -> tuple[UUID, UUID]:
    ids = await shop.case_with_link()
    shop.links.pay(shop.payment_id("link"))
    assert await shop.reconcile(*ids, 4) == "recovered"
    await shop.webhook("link", "captured", 4.5, order_id=link_order(shop))
    return ids


async def entry(shop: Shop, case_id: UUID) -> tuple[RecoveryOutcome, list[Any]]:
    """The row of the ledger, and everything that was ever observed about it."""
    async with shop.sessions() as session:
        row = await session.scalar(
            select(RecoveryOutcome).where(RecoveryOutcome.recovery_case_id == case_id)
        )
        assert row is not None
        seen = await session.scalars(
            select(RecoveryOutcomeObservation.status)
            .where(RecoveryOutcomeObservation.recovery_outcome_id == row.id)
            .order_by(RecoveryOutcomeObservation.occurred_at)
        )
        return row, list(seen)


@pytest.mark.parametrize("how", ["asked", "signed event"])
@pytest.mark.parametrize("when", ["while both are kept", "after one went back"])
# "a" is the payment that had failed and is captured late. "b" is another try on the order.
@pytest.mark.parametrize("second", ["a", "b"])
async def test_the_money_of_our_link_counts_again_once_the_other_payment_went_back(
    shop: Shop, second: str, when: str, how: str
) -> None:
    ids = await paid_on_our_link(shop)
    await shop.webhook(second, "captured", 5)
    await one_round(shop, 6)
    assert await ledger(shop) == TWICE
    if when == "while both are kept":
        await read_again(shop, how, ids, 7)
        assert await ledger(shop) == TWICE, "a warning is never lost by looking again"
    await refund(shop, second, "processed", 8, made=8)
    await one_round(shop, 9)
    if when == "after one went back":
        await read_again(shop, how, ids, 10)
        await one_round(shop, 11)
    assert await ledger(shop) == RECOVERED
    row, seen = await entry(shop, ids[0])
    assert (row.status, row.gross_recovered_minor, row.reversed_minor) == ("recovered", AMOUNT, 0)
    assert seen == ["recovered", "unresolved"], "what was seen stays in the history"
    await no_difference(shop, 60)


@pytest.mark.parametrize("how", ["asked", "signed event"])
async def test_a_look_at_the_link_brings_no_returned_money_back(shop: Shop, how: str) -> None:
    """The other direction. Our payment went back and the second one is kept: not recovered."""
    ids = await paid_on_our_link(shop)
    await shop.webhook("b", "captured", 5)
    await refund(shop, "link", "processed", 6, order_id=link_order(shop))
    await one_round(shop, 7)
    assert await ledger(shop) == {}
    await read_again(shop, how, ids, 8)
    await one_round(shop, 9)
    assert await ledger(shop) == {}
    row, _ = await entry(shop, ids[0])
    assert (row.status, row.reversed_minor) == ("reversed", AMOUNT)
    await no_difference(shop, 60)


async def test_a_link_that_was_never_recovered_stays_unresolved(shop: Shop) -> None:
    """Paid on the order first. The payment on our link is the second one and proves nothing."""
    ids = await shop.case_with_link()
    await shop.webhook("b", "captured", 3.5)
    shop.links.pay(shop.payment_id("link"))
    for minute in (4, 5):
        assert await shop.reconcile(*ids, minute) == "unresolved"
    row, _ = await entry(shop, ids[0])
    assert (row.status, row.gross_recovered_minor) == ("unresolved", 0)
    assert await ledger(shop) == TWICE
