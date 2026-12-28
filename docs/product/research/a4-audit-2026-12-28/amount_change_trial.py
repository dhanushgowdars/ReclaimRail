"""Throwaway trial, not part of the repository: rules on the SECOND case after a changed amount."""
from typing import Any
import pytest
from sqlalchemy import select
from app.db.models.original_order import RecoveryCredit
from app.db.models.recovery import RecoveryAction, RecoveryApproval, RecoveryCase
from app.integrations.razorpay.payment_links import RazorpayPaymentLinkProviderError
from app.services.contact_permission_service import record_customer_stop
from app.services.failed_payment_recovery_batch import run_failed_payment_recovery_batch
from app.services.purchase_ending_effects import withdraw_reported_recoveries
from app.services.recovery_action_batch import run_recovery_action_batch
from app.services.recovery_stop_service import activate_recovery_stop
from tests.test_ended_and_held_recoveries_integration import case_of, close_links, tell, with_open_link
from tests.test_order_registration_integration import Orders, orders, register
from tests.test_purchase_recovery_integration import AMOUNT, KEY, Shop, at, mark_orders_checked, shop
from tests.test_safe_core_integration import approval_of, approve, ledger
from uuid import uuid4

NEW = AMOUNT - 100

async def intake(shop: Shop, minute: float, threshold: int = 10**9) -> None:
    await mark_orders_checked(shop)
    done = await run_failed_payment_recovery_batch(shop.sessions, reference_time=at(minute),
        batch_size=100, contact_key=KEY, approval_threshold_minor=threshold)
    assert done.failed_ids == ()

async def execute(shop: Shop, minute: float) -> None:
    await run_recovery_action_batch(shop.sessions, provider=shop.links.provider, reference_time=at(minute))

async def new_order(shop: Shop, orders: Orders, fails: bool = True, minute: float = 5) -> str:
    second = "order_2" + shop.order_id[-20:]
    await tell(shop, "amount_changed", minute, amount_minor=NEW, currency="INR")
    await register(shop, orders.create(second, amount=NEW, amount_due=NEW), minute + .5, amount=NEW)
    await orders.check(minute + .7)
    if fails:
        await shop.webhook("b", "failed", minute + 1, order_id=second, extra={"amount": NEW})
    return second

async def cases(shop: Shop) -> list[RecoveryCase]:
    old = await case_of(shop)
    assert old is not None
    async with shop.sessions() as s:
        return list(await s.scalars(select(RecoveryCase).where(RecoveryCase.purchase_id == old.purchase_id).order_by(RecoveryCase.opened_at)))

async def money_actions(shop: Shop, case_id: Any) -> list[RecoveryAction]:
    async with shop.sessions() as s:
        return list(await s.scalars(select(RecoveryAction).where(RecoveryAction.recovery_case_id == case_id,
            RecoveryAction.action_type == "create_payment_link").order_by(RecoveryAction.created_at)))

async def turn_over(shop: Shop, minute: float = 7) -> None:
    await withdraw_reported_recoveries(shop.sessions, now=at(minute))
    await close_links(shop, minute + 1)

def creates(shop: Shop) -> int:
    return shop.links.calls.count("create")

@pytest.mark.asyncio
@pytest.mark.parametrize("approved", [True, False])
async def test_old_approval_dies_and_the_new_amount_needs_its_own(shop: Shop, orders: Orders, approved: bool) -> None:
    await register(shop, orders.create(shop.order_id), 0); await orders.check(.5)
    await shop.webhook("a", "failed", 1); await shop.allow_contact(1); await intake(shop, 3, 1)
    old = await case_of(shop); assert old is not None and old.status == "awaiting_approval"
    (first,) = await money_actions(shop, old.id)
    if approved:
        await approve(shop, first.id, 4)
    await new_order(shop, orders)
    await execute(shop, 6.5)            # the approved step tries before anything is withdrawn
    assert creates(shop) == 0
    await turn_over(shop)
    assert (await approval_of(shop, first.id)).status == "invalidated"
    for m in (45, 47): await intake(shop, m, 1)
    one, two = await cases(shop)
    assert one.closed_at is not None and (two.amount_minor, two.status) == (NEW, "awaiting_approval"), two.status
    (second,) = await money_actions(shop, two.id)
    assert second.status == "approval_required" and (await approval_of(shop, second.id)).status == "pending"
    await execute(shop, 48); assert creates(shop) == 0
    with pytest.raises(Exception): await approve(shop, first.id, 48)
    await execute(shop, 48.5); assert creates(shop) == 0
    await approve(shop, second.id, 49); await execute(shop, 50); await execute(shop, 51)
    assert creates(shop) == 1 and [l["amount"] for l in shop.links.links.values()] == [NEW]

@pytest.mark.asyncio
@pytest.mark.parametrize("what", ["customer_stop", "attempts", "emergency"])
async def test_limits_and_stops_carry_over(shop: Shop, orders: Orders, what: str) -> None:
    old_id = await with_open_link(shop, orders)
    assert (await shop.case(old_id)).recovery_attempt_count == 1
    await new_order(shop, orders); await turn_over(shop)
    async with shop.sessions.begin() as s:
        old = await s.get_one(RecoveryCase, old_id)
        if what == "customer_stop":
            await record_customer_stop(s, purchase_id=old.purchase_id, account_id=shop.account_id, cases=[old], message_id=uuid4(), recorded_at=at(9))
        elif what == "attempts": old.recovery_attempt_count = 3
        else: await activate_recovery_stop(s, account_id=shop.account_id, reason="trial", activated_by="asha", activated_at=at(9))
    for m in (45, 47, 120, 1500): await intake(shop, m); await execute(shop, m + .5)
    print("SECOND", what, [(c.status, c.close_reason, c.customer_contact_allowed) for c in await cases(shop)])
    assert creates(shop) == 1

@pytest.mark.asyncio
@pytest.mark.parametrize("why", ["not_yet_withdrawn", "cancel_fails", "answer_lost"])
async def test_no_second_case_while_the_old_link_may_be_payable(shop: Shop, orders: Orders, why: str, monkeypatch: Any) -> None:
    if why == "answer_lost": 
        await register(shop, orders.create(shop.order_id), 0); await orders.check(.5)
        await shop.webhook("a", "failed", 1); await shop.allow_contact(1); await intake(shop, 3)
        shop.links.lose_next_create_answer = True; shop.links.search_is_blind = True
        await execute(shop, 3)
    else: await with_open_link(shop, orders)
    await new_order(shop, orders)
    if why == "cancel_fails":
        async def refuse(_: str) -> Any: raise RazorpayPaymentLinkProviderError("down", retryable=True, status_code=503)
        monkeypatch.setattr(shop.links, "cancel_payment_link", refuse)
    if why != "not_yet_withdrawn":
        for m in (7, 12, 30, 60): await turn_over(shop, m)
    for m in (45, 62, 90): await intake(shop, m); await execute(shop, m + .5)
    found = await cases(shop)
    assert len(found) == 1 and creates(shop) == 1, [(c.status, c.close_reason) for c in found]

@pytest.mark.asyncio
async def test_a_report_or_an_order_alone_opens_nothing(shop: Shop, orders: Orders) -> None:
    await with_open_link(shop, orders)
    second = await new_order(shop, orders, fails=False); await turn_over(shop)
    for m in (45, 90): await intake(shop, m); await execute(shop, m + .5)
    assert len(await cases(shop)) == 1 and creates(shop) == 1
    await shop.webhook("c", "authorized", 91, order_id=second, extra={"amount": NEW})
    for m in (130, 140): await intake(shop, m)
    assert len(await cases(shop)) == 1

@pytest.mark.asyncio
@pytest.mark.parametrize("when", ["before_second_case", "after_second_link"])
async def test_a_payment_on_the_old_order_ends_everything(shop: Shop, orders: Orders, when: str) -> None:
    await with_open_link(shop, orders); await new_order(shop, orders); await turn_over(shop)
    if when == "before_second_case": await shop.webhook("late", "captured", 20)
    for m in (45, 47): await intake(shop, m); await execute(shop, m + .5)
    if when == "after_second_link":
        assert creates(shop) == 2
        assert sorted(l["status"] for l in shop.links.links.values()) == ["cancelled", "created"]
        await shop.webhook("late", "captured", 50); await close_links(shop, 51); await intake(shop, 100)
    assert len(await cases(shop)) == (1 if when == "before_second_case" else 2)
    assert {l["status"] for l in shop.links.links.values()} == {"cancelled"}
    print("LEDGER", when, await ledger(shop))
    assert "recovered" not in await ledger(shop)

@pytest.mark.asyncio
async def test_the_second_recovery_is_counted_once(shop: Shop, orders: Orders) -> None:
    await with_open_link(shop, orders); await new_order(shop, orders); await turn_over(shop)
    for m in (45, 47): await intake(shop, m); await execute(shop, m + .5)
    one, two = await cases(shop)
    old_action, = await money_actions(shop, one.id); new_action = [a for a in await money_actions(shop, two.id) if a.status == "succeeded"][0]
    link = shop.links.links[two.active_payment_link_id]
    link |= {"status": "paid", "amount_paid": link["amount"], "payments": [{"payment_id": shop.payment_id("link"), "status": "captured"}]}
    for m in (50, 51): print("RESULT", await shop.reconcile(two.id, new_action.id, m))
    print("OLD", await shop.reconcile(one.id, old_action.id, 52))
    await shop.webhook("link", "captured", 53, order_id="order_link_" + shop.order_id[-20:], extra={"amount": NEW})
    await intake(shop, 100)
    print("LEDGER", await ledger(shop)); assert await ledger(shop) == {"recovered": NEW}
    assert len(await cases(shop)) == 2

import asyncio
from sqlalchemy.exc import IntegrityError
from tests.test_original_order_recovery_integration import PageAnswer, World, ready, world

@pytest.mark.asyncio
async def test_two_workers_and_a_second_failure_make_one_more_case(shop: Shop, orders: Orders) -> None:
    await with_open_link(shop, orders); second = await new_order(shop, orders); await turn_over(shop)
    await asyncio.gather(*(intake(shop, 45) for _ in range(4)), return_exceptions=True)
    assert len(await cases(shop)) == 2
    await shop.webhook("b2", "failed", 50, order_id=second, extra={"amount": NEW})
    await shop.webhook("a2", "failed", 51)                         # the old order, the old amount
    for m in (90, 95): await intake(shop, m); await asyncio.gather(execute(shop, m + .5), execute(shop, m + .5), return_exceptions=True)
    assert len(await cases(shop)) == 2 and creates(shop) == 2

@pytest.mark.asyncio
async def test_the_old_address_takes_no_money_after_the_new_amount(ready: World) -> None:
    assert (await ready.open(5)).answer is PageAnswer.OPEN
    await tell(ready.shop, "amount_changed", 6, purchase_number="A-1042", amount_minor=NEW, currency="INR")
    page = await ready.open(6.5)
    a = await ready.address()
    print("ADDRESS", page.answer, page.checkout, a.state, a.close_reason)
    assert page.checkout is None and page.answer is PageAnswer.CLOSED

@pytest.mark.asyncio
async def test_the_database_refuses_a_second_credit(ready: World) -> None:
    page = await ready.open(5); await ready.shop.webhook("b", "captured", 6); await ready.look(7); await ready.settle(8)
    (credit,) = await ready.rows(RecoveryCredit)
    values = {c.name: getattr(credit, c.name) for c in RecoveryCredit.__table__.columns} | {"id": uuid4()}
    with pytest.raises(IntegrityError) as e:
        async with ready.shop.sessions.begin() as s: s.add(RecoveryCredit(**values))
    print("DB", str(e.value.orig)[:160])
