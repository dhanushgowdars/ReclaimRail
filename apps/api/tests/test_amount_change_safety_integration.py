"""A second recovery after the shop changed the amount, against every rule about money.

The shop reports another amount and opens another order. Only a new payment that failed there may
start a second case, and it brings no old approval, consent or used-up limit with it. The 15
scenarios were first a trial before the merge of A4 (docs/product/research/a4-audit-2026-12-28/).
"""

import asyncio
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.db.models.original_order import RecoveryCredit
from app.db.models.recovery import RecoveryAction, RecoveryCase
from app.domain.recovery.original_order import PageAnswer
from app.integrations.razorpay.payment_links import RazorpayPaymentLinkProviderError
from app.services.contact_permission_service import record_customer_stop
from app.services.failed_payment_recovery_batch import run_failed_payment_recovery_batch
from app.services.purchase_ending_effects import withdraw_reported_recoveries
from app.services.recovery_action_batch import run_recovery_action_batch
from app.services.recovery_approval_service import RecoveryApprovalConflictError
from app.services.recovery_stop_service import activate_recovery_stop
from tests.test_ended_and_held_recoveries_integration import (
    case_of,
    close_links,
    tell,
    with_open_link,
)
from tests.test_order_registration_integration import Orders, orders, register
from tests.test_original_order_recovery_integration import World, ready, world
from tests.test_purchase_recovery_integration import (
    AMOUNT,
    KEY,
    Shop,
    at,
    mark_orders_checked,
    shop,
)
from tests.test_safe_core_integration import approval_of, approve, ledger

__all__ = ["orders", "ready", "shop", "world"]
NEW = AMOUNT - 100


async def intake(shop: Shop, minute: float, threshold: int = 10**9) -> None:
    await mark_orders_checked(shop)
    done = await run_failed_payment_recovery_batch(
        shop.sessions,
        reference_time=at(minute),
        batch_size=100,
        contact_key=KEY,
        approval_threshold_minor=threshold,
    )
    assert done.failed_ids == ()


async def execute(shop: Shop, minute: float) -> None:
    await run_recovery_action_batch(
        shop.sessions, provider=shop.links.provider, reference_time=at(minute)
    )


async def intake_and_execute(shop: Shop, *minutes: float) -> None:
    for minute in minutes:
        await intake(shop, minute)
        await execute(shop, minute + 0.5)


async def order_with_new_amount(
    shop: Shop, orders: Orders, *, fails: bool = True, minute: float = 5
) -> str:
    second = "order_2" + shop.order_id[-20:]
    await tell(shop, "amount_changed", minute, amount_minor=NEW, currency="INR")
    await register(
        shop, orders.create(second, amount=NEW, amount_due=NEW), minute + 0.5, amount=NEW
    )
    await orders.check(minute + 0.7)
    if fails:
        await shop.webhook("b", "failed", minute + 1, order_id=second, extra={"amount": NEW})
    return second


async def take_back_the_old(shop: Shop, minute: float = 7) -> None:
    await withdraw_reported_recoveries(shop.sessions, now=at(minute))
    await close_links(shop, minute + 1)


async def cases(shop: Shop) -> list[RecoveryCase]:
    old = await case_of(shop)
    assert old is not None
    async with shop.sessions() as session:
        return list(
            await session.scalars(
                select(RecoveryCase)
                .where(RecoveryCase.purchase_id == old.purchase_id)
                .order_by(RecoveryCase.opened_at)
            )
        )


async def links_of(shop: Shop, case_id: UUID) -> list[RecoveryAction]:
    async with shop.sessions() as session:
        return list(
            await session.scalars(
                select(RecoveryAction)
                .where(
                    RecoveryAction.recovery_case_id == case_id,
                    RecoveryAction.action_type == "create_payment_link",
                )
                .order_by(RecoveryAction.created_at)
            )
        )


def created(shop: Shop) -> int:
    return shop.links.calls.count("create")


@pytest.mark.asyncio
@pytest.mark.parametrize("approved", [True, False])
async def test_an_old_approval_dies_and_the_new_amount_needs_its_own(
    shop: Shop, orders: Orders, approved: bool
) -> None:
    await register(shop, orders.create(shop.order_id), 0)
    await orders.check(0.5)
    await shop.webhook("a", "failed", 1)
    await shop.allow_contact(1)
    await intake(shop, 3, 1)
    old = await case_of(shop)
    assert old is not None and old.status == "awaiting_approval"
    (first,) = await links_of(shop, old.id)
    if approved:
        await approve(shop, first.id, 4)
    await order_with_new_amount(shop, orders)
    # The approved step tries before anything was withdrawn.
    await execute(shop, 6.5)
    assert created(shop) == 0
    await take_back_the_old(shop)
    assert (await approval_of(shop, first.id)).status == "invalidated"

    await intake(shop, 45, 1)
    await intake(shop, 47, 1)
    one, two = await cases(shop)
    assert one.closed_at is not None
    assert (two.amount_minor, two.status) == (NEW, "awaiting_approval")
    (second,) = await links_of(shop, two.id)
    assert second.status == "approval_required"
    assert (await approval_of(shop, second.id)).status == "pending"
    await execute(shop, 48)
    with pytest.raises(RecoveryApprovalConflictError):
        await approve(shop, first.id, 48)
    await execute(shop, 48.5)
    assert created(shop) == 0

    await approve(shop, second.id, 49)
    await execute(shop, 50)
    await execute(shop, 51)
    assert [link["amount"] for link in shop.links.links.values()] == [NEW]
    assert created(shop) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("what", ["customer_stop", "attempts", "emergency"])
async def test_limits_and_stops_count_for_the_second_case_too(
    shop: Shop, orders: Orders, what: str
) -> None:
    old_id = await with_open_link(shop, orders)
    assert (await shop.case(old_id)).recovery_attempt_count == 1
    await order_with_new_amount(shop, orders)
    await take_back_the_old(shop)
    async with shop.sessions.begin() as session:
        old = await session.get_one(RecoveryCase, old_id)
        if what == "customer_stop":
            assert old.purchase_id is not None
            await record_customer_stop(
                session,
                purchase_id=old.purchase_id,
                account_id=shop.account_id,
                cases=[old],
                message_id=uuid4(),
                recorded_at=at(9),
            )
        elif what == "attempts":
            old.recovery_attempt_count = 3
        else:
            await activate_recovery_stop(
                session,
                account_id=shop.account_id,
                reason="trial",
                activated_by="asha",
                activated_at=at(9),
            )
    await intake_and_execute(shop, 45, 47, 120, 1500)
    assert created(shop) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("why", ["not_yet_withdrawn", "cancel_fails", "answer_lost"])
async def test_no_second_case_while_the_old_link_may_be_payable(
    shop: Shop, orders: Orders, why: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    if why == "answer_lost":
        await register(shop, orders.create(shop.order_id), 0)
        await orders.check(0.5)
        await shop.webhook("a", "failed", 1)
        await shop.allow_contact(1)
        await intake(shop, 3)
        shop.links.lose_next_create_answer = True
        shop.links.search_is_blind = True
        await execute(shop, 3)
    else:
        await with_open_link(shop, orders)
    await order_with_new_amount(shop, orders)
    if why == "cancel_fails":

        async def refuse(_: str) -> Any:
            raise RazorpayPaymentLinkProviderError("down", retryable=True, status_code=503)

        monkeypatch.setattr(shop.links, "cancel_payment_link", refuse)
    if why != "not_yet_withdrawn":
        for minute in (7, 12, 30, 60):
            await take_back_the_old(shop, minute)
    await intake_and_execute(shop, 45, 62, 90)
    assert (len(await cases(shop)), created(shop)) == (1, 1)


@pytest.mark.asyncio
async def test_a_report_or_an_order_alone_opens_nothing(shop: Shop, orders: Orders) -> None:
    await with_open_link(shop, orders)
    second = await order_with_new_amount(shop, orders, fails=False)
    await take_back_the_old(shop)
    await intake_and_execute(shop, 45, 90)
    assert (len(await cases(shop)), created(shop)) == (1, 1)
    # A payment that is only held is no failure either.
    await shop.webhook("c", "authorized", 91, order_id=second, extra={"amount": NEW})
    await intake(shop, 130)
    await intake(shop, 140)
    assert len(await cases(shop)) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("when", ["before_the_second_case", "after_the_second_link"])
async def test_a_payment_on_the_old_order_ends_everything(
    shop: Shop, orders: Orders, when: str
) -> None:
    await with_open_link(shop, orders)
    await order_with_new_amount(shop, orders)
    await take_back_the_old(shop)
    first = when == "before_the_second_case"
    if first:
        await shop.webhook("late", "captured", 20)
    await intake_and_execute(shop, 45, 47)
    if not first:
        states = sorted(link["status"] for link in shop.links.links.values())
        assert (created(shop), states) == (2, ["cancelled", "created"])
        await shop.webhook("late", "captured", 50)
        await close_links(shop, 51)
        await intake(shop, 100)
    assert len(await cases(shop)) == (1 if first else 2)
    assert {link["status"] for link in shop.links.links.values()} == {"cancelled"}
    assert "recovered" not in await ledger(shop)


@pytest.mark.asyncio
async def test_the_second_recovery_is_counted_once(shop: Shop, orders: Orders) -> None:
    await with_open_link(shop, orders)
    await order_with_new_amount(shop, orders)
    await take_back_the_old(shop)
    await intake_and_execute(shop, 45, 47)
    one, two = await cases(shop)
    (old_action,) = await links_of(shop, one.id)
    (new_action,) = [item for item in await links_of(shop, two.id) if item.status == "succeeded"]
    assert two.active_payment_link_id is not None
    link = shop.links.links[two.active_payment_link_id]
    link |= {
        "status": "paid",
        "amount_paid": link["amount"],
        "payments": [{"payment_id": shop.payment_id("link"), "status": "captured"}],
    }
    for case_id, action_id, minute in (
        (two.id, new_action.id, 50),
        (two.id, new_action.id, 51),
        (one.id, old_action.id, 52),
    ):
        await shop.reconcile(case_id, action_id, minute)
    order_id = "order_link_" + shop.order_id[-20:]
    await shop.webhook("link", "captured", 53, order_id=order_id, extra={"amount": NEW})
    await intake(shop, 100)
    assert await ledger(shop) == {"recovered": NEW}
    assert len(await cases(shop)) == 2


@pytest.mark.asyncio
async def test_four_workers_and_a_second_failure_make_one_more_case(
    shop: Shop, orders: Orders
) -> None:
    await with_open_link(shop, orders)
    second = await order_with_new_amount(shop, orders)
    await take_back_the_old(shop)
    await asyncio.gather(*(intake(shop, 45) for _ in range(4)), return_exceptions=True)
    assert len(await cases(shop)) == 2
    await shop.webhook("b2", "failed", 50, order_id=second, extra={"amount": NEW})
    # The old order, with the old amount.
    await shop.webhook("a2", "failed", 51)
    for minute in (90, 95):
        await intake(shop, minute)
        await asyncio.gather(
            execute(shop, minute + 0.5), execute(shop, minute + 0.5), return_exceptions=True
        )
    assert (len(await cases(shop)), created(shop)) == (2, 2)


@pytest.mark.asyncio
async def test_the_old_address_takes_no_money_after_the_new_amount(ready: World) -> None:
    assert (await ready.open(5)).answer is PageAnswer.OPEN
    await tell(
        ready.shop,
        "amount_changed",
        6,
        purchase_number="A-1042",
        amount_minor=NEW,
        currency="INR",
    )
    page = await ready.open(6.5)
    assert (page.answer, page.checkout) == (PageAnswer.CLOSED, None)


@pytest.mark.asyncio
async def test_the_database_refuses_a_second_credit(ready: World) -> None:
    """For the same payment, and also for another payment of the same purchase."""
    await ready.open(5)
    await ready.shop.webhook("b", "captured", 6)
    await ready.look(7)
    await ready.settle(8)
    (credit,) = await ready.rows(RecoveryCredit)
    values = {item.name: getattr(credit, item.name) for item in RecoveryCredit.__table__.columns}
    # Another action and another payment that Razorpay really confirmed, so that nothing but the
    # limit itself stands in the way.
    await ready.shop.webhook("c", "captured", 9)
    async with ready.shop.sessions.begin() as session:
        action = await session.get_one(RecoveryAction, credit.recovery_action_id)
        copy = {item.name: getattr(action, item.name) for item in RecoveryAction.__table__.columns}
        copy |= {"id": uuid4(), "idempotency_key": uuid4().hex, "sequence_number": 99}
        session.add(RecoveryAction(**copy))
    for payment, limit in (
        ("b", "uq_recovery_credits"),
        ("c", "uq_recovery_credits_purchase"),
    ):
        another = {"id": uuid4(), "recovery_action_id": copy["id"]}
        another["provider_payment_id"] = ready.shop.payment_id(payment)
        with pytest.raises(IntegrityError, match=limit):
            async with ready.shop.sessions.begin() as session:
                session.add(RecoveryCredit(**values | another))
