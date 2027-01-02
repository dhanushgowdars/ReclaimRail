"""Which payment a reading means, kept beside everything else (P3). TEST, no model is asked."""

import logging
from collections.abc import Callable
from typing import Any

import pytest
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import IntegrityError

from app.core.config import Settings, get_settings
from app.db.models.customer_message import CustomerMessage, CustomerMessageReading
from app.db.models.message_shadow import MessageDecision, MessagePaymentLink, MessageReviewRequest
from app.domain.customer_messages.baseline import RuleReader
from app.services import message_link_store, message_payment_links
from app.services.customer_message_ai_service import JobResult
from app.services.customer_message_service import add_reading
from tests.test_customer_message_ai_integration import (
    ANSWER,
    FakeProvider,
    allowed,
    clean_queue,
    money_and_contact,
    say,
    work,
)
from tests.test_customer_message_integration import stored
from tests.test_message_shadow_integration import rows_of_every_table
from tests.test_purchase_recovery_integration import Shop, at, shop

__all__ = ["clean_queue", "shop"]  # Shared fixtures.
pytestmark = pytest.mark.asyncio

PAID_BY_CARD = ANSWER | {
    "claims": [{"kind": "payment_made", "certainty": "stated", "quote": "I paid by card"}]
}


@pytest.fixture
def switch(monkeypatch: pytest.MonkeyPatch) -> Callable[[bool], None]:
    def put(on: bool) -> None:
        settings = get_settings().model_copy(update={"customer_message_links_enabled": on})
        monkeypatch.setattr(message_link_store, "get_settings", lambda: settings)

    return put


async def links(shop: Shop) -> list[MessagePaymentLink]:  # noqa: F811
    async with shop.sessions() as session:
        return list(
            await session.scalars(
                select(MessagePaymentLink)
                .where(MessagePaymentLink.account_id == shop.account_id)
                .order_by(MessagePaymentLink.created_at, MessagePaymentLink.claim_number)
            )
        )


async def test_off_is_the_default_and_keeps_nothing(shop: Shop) -> None:  # noqa: F811
    assert Settings.model_fields["customer_message_links_enabled"].default is False
    await shop.failed_case()
    await say(shop, "I paid by card", 5)
    assert await links(shop) == []


async def test_rules_and_a_model_are_tied_by_the_same_rules(
    shop: Shop,  # noqa: F811
    switch: Callable[[bool], None],
) -> None:
    switch(True)
    await shop.failed_case()
    await shop.webhook("b", "captured", 2, extra={"method": "card"})
    message = await say(shop, "I paid by card", 5, message_id="twice", ai=True)
    assert (await say(shop, "I paid by card", 5, message_id="twice")).duplicate
    outside = allowed(FakeProvider(PAID_BY_CARD))
    assert await work(shop, outside, 6) is JobResult.COMPARED

    rules, model = await links(shop)
    assert (rules.reader, rules.reader_version) == (RuleReader.name, RuleReader.version)
    assert (model.reader, model.reader_version) == (outside.reader.name, outside.reader.version)
    for row in (rules, model):
        assert row.message_id == message.message_id
        assert (row.claim_kind, row.fits, row.payment_ids, row.money, row.said_way, row.step) == (
            "payment_made",
            "one",
            [shop.payment_id("b")],
            "kept",
            "card",
            "nothing",
        )
    assert rules.links_version == model.links_version
    assert (rules.facts_as_of, model.facts_as_of) == (at(5), at(6))


async def test_a_reading_that_failed_has_no_link(
    shop: Shop,  # noqa: F811
    switch: Callable[[bool], None],
) -> None:
    switch(True)
    await shop.failed_case()
    await say(shop, "Thank you", 5, ai=True)
    assert await work(shop, allowed(FakeProvider("no answer")), 6) is JobResult.FELL_BACK
    (row,) = await links(shop)
    assert (row.reader, row.claim_number, row.step) == (RuleReader.name, 0, "go_on")


@pytest.mark.parametrize("words", ["STOP", "I paid by card", "Kal karunga", "Thanks"])
async def test_everything_else_is_the_same_with_it_on_and_off(
    shop: Shop,  # noqa: F811
    switch: Callable[[bool], None],
    words: str,
) -> None:
    await shop.failed_case()
    await shop.allow_contact()
    await shop.webhook("b", "captured", 2, extra={"method": "card"})
    seen: list[object] = []
    outside = allowed(FakeProvider(PAID_BY_CARD if words == "I paid by card" else ANSWER))
    for on, minute in ((False, 5), (True, 7)):
        switch(on)
        message = await say(shop, words, minute, ai=True)
        assert await work(shop, outside, minute + 1) is JobResult.COMPARED
        kept = await stored(shop, message.message_id)
        seen.append(
            (
                message.contact_stopped,
                message.review_reasons,
                kept.pause_state,
                kept.pause_due_at is None,
                kept.payment_check_requested,
                kept.ai_review_reasons,
                (await money_and_contact(shop))[:2],
                (await money_and_contact(shop))[3:],
            )
        )
    assert seen[0] == seen[1]
    assert await links(shop)


async def test_an_error_loses_neither_the_message_nor_the_stop(
    shop: Shop,  # noqa: F811
    switch: Callable[[bool], None],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    switch(True)

    def broken(*_: object) -> Any:
        raise RuntimeError("secret words of a customer")

    monkeypatch.setattr(message_payment_links, "link_rows", broken)
    await shop.failed_case()
    await shop.allow_contact()
    with caplog.at_level(logging.WARNING):
        message = await say(shop, "STOP", 5)
    assert (await stored(shop, message.message_id)).contact_stopped
    assert await links(shop) == []
    assert "was not tied" in caplog.text and "secret words" not in caplog.text


async def test_a_row_is_never_changed_and_goes_only_with_its_message(
    shop: Shop,  # noqa: F811
    switch: Callable[[bool], None],
) -> None:
    switch(True)
    await shop.failed_case()
    message_id = (await say(shop, "Thank you", 5)).message_id
    for refused in (
        update(MessagePaymentLink).values(step="stop"),
        delete(MessagePaymentLink).where(MessagePaymentLink.message_id == message_id),
        delete(CustomerMessageReading).where(CustomerMessageReading.message_id == message_id),
    ):
        with pytest.raises(IntegrityError):
            async with shop.sessions.begin() as session:
                await session.execute(refused)
    async with shop.sessions.begin() as session:
        await session.execute(delete(CustomerMessage).where(CustomerMessage.id == message_id))
    assert await links(shop) == []


async def test_another_reader_is_tied_in_both_ways(
    shop: Shop,  # noqa: F811
    switch: Callable[[bool], None],
) -> None:
    switch(True)
    await shop.failed_case()
    message_id = (await say(shop, "Thank you", 5)).message_id

    class Second(RuleReader):
        name = "second"

    for _ in range(2):
        await add_reading(
            shop.sessions, message_id=message_id, reader=Second(), read_at=at(6), shadow=True
        )
    assert [row.reader for row in await links(shop)] == [RuleReader.name, "second"]


async def test_a_person_opens_first_and_decides_in_order(shop: Shop) -> None:  # noqa: F811
    """The guards of the two tables for people. Nothing in the product writes them yet."""
    await shop.failed_case()
    message_id = (await say(shop, "Thank you", 5)).message_id
    decision: dict[str, Any] = {
        "message_id": message_id,
        "number": 1,
        "meant": [],
        "payment_answer": "none",
        "step": "go_on",
        "saw_the_model_first": False,
        "decided_by": "asha",
        "decided_at": at(8),
    }

    async def add(**changes: Any) -> None:
        async with shop.sessions.begin() as session:
            session.add(MessageDecision(**decision | changes))

    async def open_it(minute: float, *, visible: bool = False) -> None:
        async with shop.sessions.begin() as session:
            await session.execute(
                update(MessageReviewRequest)
                .where(MessageReviewRequest.message_id == message_id)
                .values(opened_at=at(minute), opened_by="asha", model_was_visible=visible)
            )

    async with shop.sessions.begin() as session:
        session.add(
            MessageReviewRequest(
                message_id=message_id,
                account_id=shop.account_id,
                because="sample",
                sample_rule="one-in-ten-v1",
                asked_at=at(6),
            )
        )
    with pytest.raises(IntegrityError):
        await add()  # Nobody has opened it.
    await open_it(7)
    for wrong in (
        {"decided_at": at(6)},
        {"number": 2},
        {"payment_answer": "one"},
        {"meant": ["a secret"]},
        {"step": "refund"},
    ):
        with pytest.raises(IntegrityError):
            await add(**wrong)
    await add()
    with pytest.raises(IntegrityError):  # A correction says the same about it as number 1.
        await add(number=2, saw_the_model_first=True, decided_at=at(9))
    await add(number=2, step="person", decided_at=at(9))
    with pytest.raises(IntegrityError):
        await add()
    with pytest.raises(IntegrityError):
        await open_it(10)
    with pytest.raises(IntegrityError):
        async with shop.sessions.begin() as session:
            await session.execute(text("UPDATE message_decisions SET step = 'stop'"))
    async with shop.sessions.begin() as session:
        await session.execute(delete(CustomerMessage).where(CustomerMessage.id == message_id))
        assert not await session.scalar(
            select(MessageDecision.id).where(MessageDecision.message_id == message_id)
        )


@pytest.mark.parametrize("words", ["STOP", "I paid by card", "Kal karunga"])
async def test_only_the_new_table_gets_more_rows(
    shop: Shop,  # noqa: F811
    switch: Callable[[bool], None],
    words: str,
) -> None:
    """Every table of the database, for the message and for the answer of the model."""
    await shop.failed_case()
    await shop.allow_contact()
    # The quote of an answer has to stand in the message.
    outside = allowed(FakeProvider(PAID_BY_CARD if words == "I paid by card" else ANSWER))
    changed = []
    for on, minute in ((False, 5), (True, 7)):
        switch(on)
        before = await rows_of_every_table(shop)
        await say(shop, words, minute, ai=True)
        assert await work(shop, outside, minute + 1) is JobResult.COMPARED
        after = await rows_of_every_table(shop)
        changed.append({name: len(after[name]) - len(before[name]) for name in after})
    off, on_ = changed
    assert on_.pop("message_payment_links") == 2 and off.pop("message_payment_links") == 0
    # These exist once for a customer, a shop or a day, so a second message adds none.
    once = {"contact_permissions", "customer_message_usage", "ai_part_modes"}
    assert {name for name in off if off[name] != on_[name]} <= once
