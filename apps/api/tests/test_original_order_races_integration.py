"""Two things at the same moment, and what is said when the money goes back.

Every test here stands for a defect that an independent read of the first version found
(T-46 to T-52). Real PostgreSQL, invented payments, no call to Razorpay.
"""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, update

from app.db.models.original_order import DeliveryKind, MerchantDelivery, RecoveryCredit
from app.db.models.recovery import RecoveryCase
from app.db.models.recovery_receipt import RecoveryReceipt
from app.domain.recovery.original_order import PageAnswer
from app.services import recovery_outcome_batch, shop_delivery_service
from app.services.customer_message_service import record_customer_stop
from app.services.original_order_address import lock_address
from app.services.original_order_credit import lock_cases_with_actions
from app.services.recovery_outcome_batch import settle_recovery_refunds
from app.services.recovery_receipt_service import issue_due_receipts
from app.services.shop_delivery_service import write_due_results
from tests.test_original_order_recovery_integration import World, reported
from tests.test_original_order_recovery_integration import ready as ready
from tests.test_original_order_recovery_integration import world as world
from tests.test_purchase_recovery_integration import AMOUNT, at
from tests.test_purchase_recovery_integration import shop as shop
from tests.test_safe_core_integration import ledger

pytestmark = pytest.mark.asyncio


async def beside_an_opening(ready: World, other: Callable[[], Awaitable[Any]]) -> Any:
    """Start ``other`` while an opening holds the case and has not taken the purchase yet."""
    address = await ready.address()
    async with ready.shop.sessions.begin() as session:
        await lock_cases_with_actions(session, (address.recovery_case_id,))
        task = asyncio.ensure_future(other())
        await asyncio.sleep(0.4)
        assert not task.done()
        assert await lock_address(session, address.id, now=at(7)) is not None
    return await asyncio.wait_for(task, timeout=10)


async def kinds(ready: World) -> list[str]:
    async with ready.shop.sessions() as session:
        return list(
            await session.scalars(
                select(RecoveryReceipt.kind).where(
                    RecoveryReceipt.account_id == ready.shop.account_id,
                    RecoveryReceipt.superseded_at.is_(None),
                )
            )
        )


async def test_the_event_and_an_opening_never_block_each_other(ready: World) -> None:
    await ready.open(5)
    await beside_an_opening(ready, lambda: ready.shop.webhook("b", "captured", 6))
    assert len(await ready.rows(RecoveryCredit)) == 1


async def test_the_report_and_an_opening_never_block_each_other(ready: World) -> None:
    await ready.open(5)
    page = await beside_an_opening(ready, lambda: ready.report("b", 6))
    assert page.answer is PageAnswer.BEING_CONFIRMED
    assert (await ready.address()).reported_payment_id == ready.shop.payment_id("b")


async def test_the_report_and_the_event_at_the_same_moment_still_count(
    ready: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The event is written and not yet finished when the browser reports the payment."""
    await ready.open(5)
    from tests import test_purchase_recovery_integration as events

    written, finish = asyncio.Event(), asyncio.Event()
    real = events.process_canonical_payment_webhook

    async def slow(*args: Any, **kwargs: Any) -> Any:
        result = await real(*args, **kwargs)
        written.set()
        await finish.wait()
        return result

    monkeypatch.setattr(events, "process_canonical_payment_webhook", slow)
    event = asyncio.ensure_future(ready.shop.webhook("b", "captured", 6))
    await written.wait()
    report = asyncio.ensure_future(ready.report("b", 6))
    await asyncio.sleep(0.4)
    assert not report.done()
    finish.set()
    await asyncio.gather(event, report)

    (credit,) = await ready.rows(RecoveryCredit)
    assert credit.basis == "reported_by_address"
    await ready.settle(8)
    assert (await ledger(ready.shop))["recovered"] == AMOUNT


@pytest.mark.parametrize("sent_before", [False, True])
async def test_returned_money_is_never_told_as_recovered(ready: World, sent_before: bool) -> None:
    await ready.open(5)
    await ready.report("b", 6)
    await ready.shop.webhook("b", "captured", 6)
    await ready.settle(7)
    if sent_before:
        ready.server.mode = "silent"
        await ready.result(8)
    tried = len(ready.server.messages)
    await ready.shop.webhook("b", "refunded", 30, extra={"amount_refunded": AMOUNT})
    ready.server.mode = "confirm"
    # Also before our own ledger has taken the money back.
    await ready.deliver(31)
    await settle_recovery_refunds(ready.shop.sessions, reference_time=at(32), batch_size=100)
    await ready.result(33)
    await ready.result(60)

    said = [(item["result"], item["reason"]) for item in ready.server.messages[tried:]]
    assert said == [("needs_attention", "payment_returned")]
    results = [
        item
        for item in await ready.rows(MerchantDelivery)
        if item.kind == DeliveryKind.RESULT.value
    ]
    assert [item.status for item in sorted(results, key=lambda item: item.sequence)] == (
        ["cancelled", "confirmed"] if sent_before else ["confirmed"]
    )


async def test_a_stop_after_the_message_ends_the_case_and_the_shop_hears_it(ready: World) -> None:
    case_id, purchase = await ready.case_id(), await ready.shop.purchase()
    async with ready.shop.sessions.begin() as session:
        await record_customer_stop(
            session,
            purchase_id=purchase.id,
            account_id=ready.shop.account_id,
            cases=[await session.get_one(RecoveryCase, case_id)],
            message_id=uuid4(),
            recorded_at=at(10),
        )
    await ready.look(11)
    case = await ready.shop.case(case_id)
    assert (case.status, case.close_reason) == ("cancelled", "customer_stopped")
    await ready.result(12)
    last = ready.server.messages[-1]
    assert (last["result"], last["reason"]) == ("stopped", "customer_stopped")


async def test_a_stop_after_the_report_still_ends_with_a_person(ready: World) -> None:
    """The money may be on its way, so the case waits for Razorpay, but not for ever."""
    await ready.open(5)
    await ready.report("b", 6)
    case_id, purchase = await ready.case_id(), await ready.shop.purchase()
    async with ready.shop.sessions.begin() as session:
        await record_customer_stop(
            session,
            purchase_id=purchase.id,
            account_id=ready.shop.account_id,
            cases=[await session.get_one(RecoveryCase, case_id)],
            message_id=uuid4(),
            recorded_at=at(10),
        )
    await ready.look(11)
    assert (await ready.shop.case(case_id)).status == "waiting"
    await ready.look(67)
    assert (await ready.shop.case(case_id)).status == "escalated"


async def test_a_newer_order_after_the_last_message_ends_the_case(ready: World) -> None:
    case_id = await ready.case_id()
    await ready.look(64)
    await ready.intake(245)
    await ready.execute(246)
    await ready.deliver(247)
    assert [item["type"] for item in ready.server.messages] == ["recovery.intent"] * 2
    await reported(ready.shop, order_id=f"order_new{ready.shop.order_id[-20:]}", minute=250)
    await ready.look(251)
    case = await ready.shop.case(case_id)
    assert (case.status, case.next_action_at) == ("exhausted", None)
    await ready.result(252)
    assert ready.server.messages[-1]["reason"] == "no_confirmed_payment"


async def test_the_receipt_says_on_what_the_credit_rests(ready: World) -> None:
    await ready.open(5)
    await ready.shop.webhook("b", "captured", 6)
    await ready.settle(7)
    await ready.result(8)
    assert await kinds(ready) == ["paid_while_address_open"]
    assert ready.server.messages[-1]["credit"] == "paid_while_address_open"
    # The browser was slow. Credit, receipt and message follow it.
    await ready.report("b", 9)
    await ready.result(10)
    assert await kinds(ready) == ["recovered"]
    assert ready.server.messages[-1]["credit"] == "reported_by_address"


async def test_a_credit_that_fails_holds_back_no_refund(
    ready: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    await ready.open(5)
    await ready.report("b", 6)
    await ready.shop.webhook("b", "captured", 6)

    async def broken(*args: Any, **kwargs: Any) -> bool:
        raise RuntimeError("cannot be settled")

    with monkeypatch.context() as patched:
        patched.setattr(recovery_outcome_batch, "_settle_credit", broken)
        await ready.settle(7)
    assert await ledger(ready.shop) == {}
    await ready.settle(8)
    assert (await ledger(ready.shop))["recovered"] == AMOUNT


async def test_cases_without_news_never_hold_back_another(
    ready: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first page is full of cases that write nothing. The ended one stands behind them."""
    await ready.open(5)
    await ready.report("b", 6)
    await ready.shop.webhook("b", "captured", 6)
    await ready.settle(7)
    case_id = await ready.case_id()
    await issue_due_receipts(ready.shop.sessions, reference_time=at(8), batch_size=100)
    async with ready.shop.sessions.begin() as session:
        await session.execute(
            update(RecoveryCase).where(RecoveryCase.id == case_id).values(updated_at=at(8))
        )
    real = shop_delivery_service._cases_with_news
    quiet = [(uuid4(), at(9) + timedelta(seconds=number)) for number in range(2)]

    async def crowded(*args: Any, after: tuple[Any, UUID] | None, **kwargs: Any) -> Any:
        return quiet if after is None else await real(*args, after=after, **kwargs)

    monkeypatch.setattr(shop_delivery_service, "_cases_with_news", crowded)
    written = await write_due_results(
        ready.shop.sessions, rules=ready.rules, now=at(10), batch_size=2
    )
    assert written == 1
