"""Readings tied to real stored payments, and that an error in it takes nothing along (P3)."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from uuid import UUID

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.customer_message import CustomerMessage
from app.domain.customer_messages.baseline import read_by_rules
from app.domain.customer_messages.claims import Caution, caution_for
from app.domain.purchase_investigation.claim_links import Fits, Money, Why
from app.domain.purchase_investigation.link_records import LinkRow
from app.domain.purchase_investigation.message_step import Step
from app.services.customer_message_service import check_all, load_payment_facts, lock_subject
from app.services.message_payment_links import LIMITS, ReadMessage, tie_to_payments
from tests.test_customer_message_ai_integration import money_and_contact
from tests.test_customer_message_integration import say, stored
from tests.test_purchase_recovery_integration import Shop, at, shop

__all__ = ["shop"]  # The shared fixture.
pytestmark = pytest.mark.asyncio

Save = Callable[[tuple[LinkRow, ...]], Awaitable[None]]


async def tie_in(session: AsyncSession, message: CustomerMessage, save: Save) -> bool:
    """The call as the specification describes it: after the rules have acted."""
    subject = await lock_subject(session, message.purchase_id)
    assert message.text is not None
    reading = read_by_rules(message.text)
    checked = check_all(
        reading.claims,
        await load_payment_facts(session, purchase_ids=subject.purchase_ids),
        account_id=message.account_id,
        purchase_ids=subject.purchase_ids,
        sent_at=message.sent_at,
        checked_at=message.received_at,
    )
    caution: Caution = caution_for(reading, checked)
    return await tie_to_payments(
        session,
        read=ReadMessage(message.id, message.text, message.sent_at, reading, caution),
        cases=subject.cases,
        save=save,
        at=message.received_at,
    )


async def tied(shop: Shop, message_id: UUID) -> tuple[LinkRow, ...]:  # noqa: F811
    message, kept = await stored(shop, message_id), list[LinkRow]()

    async def save(rows: tuple[LinkRow, ...]) -> None:
        kept.extend(rows)

    async with shop.sessions.begin() as session:
        assert await tie_in(session, message, save)
    return tuple(kept)


async def test_a_claim_finds_the_stored_payment_and_changes_nothing(shop: Shop) -> None:  # noqa: F811
    await shop.failed_case()
    await shop.webhook("b", "captured", 2, extra={"method": "card"})
    message = await say(shop, "I paid by card", 5)
    before = await money_and_contact(shop)

    (row,) = await tied(shop, message.message_id)

    assert row.payment_ids == (shop.payment_id("b"),)
    assert (row.fits, row.money, row.said_way) == (Fits.ONE, Money.KEPT, "card")
    assert (row.step, row.facts_as_of) == (Step.NOTHING, at(5))
    assert await money_and_contact(shop) == before


async def test_a_message_about_nothing_leaves_one_row(shop: Shop) -> None:  # noqa: F811
    await shop.failed_case()
    message = await say(shop, "Thank you", 5)
    (row,) = await tied(shop, message.message_id)
    assert (row.claim_number, row.why, row.step) == (0, Why.ABOUT_NO_PAYMENT, Step.GO_ON)


async def test_a_purchase_without_a_case_is_not_tied(shop: Shop) -> None:  # noqa: F811
    await shop.webhook("a", "captured", 1)
    message = await say(shop, "I paid", 5)

    async def save(rows: tuple[LinkRow, ...]) -> None:
        raise AssertionError("There is nothing to save")

    async with shop.sessions.begin() as session:
        assert not await tie_in(session, await stored(shop, message.message_id), save)


@pytest.mark.parametrize("kind", ["python", "database", "too slow"])
async def test_an_error_takes_nothing_along(
    shop: Shop,  # noqa: F811
    kind: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await shop.failed_case()
    message = await stored(shop, (await say(shop, "Thank you", 5)).message_id)

    async with shop.sessions.begin() as session:
        written = await session.get_one(CustomerMessage, message.id)
        written.promise_looked_at = at(6)  # Something the caller has not sent yet.

        async def save(rows: tuple[LinkRow, ...]) -> None:
            await session.execute(
                text("UPDATE customer_messages SET channel = 'lost' WHERE id = :id"),
                {"id": message.id},
            )
            if kind == "python":
                raise RuntimeError("secret words of a customer")
            await session.execute(
                text("SELECT 1 / 0" if kind == "database" else "SELECT pg_sleep(10)")
            )

        with caplog.at_level(logging.WARNING):
            async with asyncio.timeout(8):
                assert not await tie_in(session, message, save)
        # The transaction goes on, without the half of this part, and with its own limits.
        for name in LIMITS:
            assert await session.scalar(select(func.current_setting(name))) == "0"

    after = await stored(shop, message.id)
    assert (after.channel, after.promise_looked_at) == ("whatsapp", at(6))
    assert "was not tied" in caplog.text and "secret words" not in caplog.text


async def test_the_limits_end_with_this_part(shop: Shop) -> None:  # noqa: F811
    await shop.failed_case()
    message = await stored(shop, (await say(shop, "Thank you", 5)).message_id)
    seen = []

    async with shop.sessions.begin() as session:

        async def save(rows: tuple[LinkRow, ...]) -> None:
            seen.append(await session.scalar(select(func.current_setting("lock_timeout"))))

        await session.execute(text("SET LOCAL lock_timeout = '7s'"))
        assert await tie_in(session, message, save)
        assert await session.scalar(select(func.current_setting("lock_timeout"))) == "7s"
    assert seen == ["500ms"]
