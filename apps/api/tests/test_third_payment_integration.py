"""A double payment was settled by a refund, and then another payment arrives.

The purchase names only two payments. The warning may not depend on these two alone: what counts is
how many payments succeeded and are still with the shop. The real services against PostgreSQL with a
simulated Razorpay, so nothing here is evidence about Razorpay itself.
"""

from itertools import permutations
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import select, update

from app.db.models.purchase import Purchase
from app.db.models.recovery import RecoveryAuditEvent
from app.reconciliation import Verdict
from app.services.purchase_service import name_double_payment
from app.services.recovery_dashboard_service import LedgerEntryType, list_ledger_purchases
from app.services.recovery_purchase_view import load_recovery_purchase_view
from tests.money_check import codes, money_of, no_difference
from tests.test_original_order_recovery_integration import World, ready, world
from tests.test_purchase_recovery_integration import AMOUNT, Shop, at, shop
from tests.test_recovery_receipt_integration import issue, part, receipts
from tests.test_refund_finality_integration import (
    RECOVERED,
    TEN_DAYS,
    TWICE,
    everything_that_acts,
    link_order,
    one_round,
    paid_twice,
    recovered_and_told,
    refund,
    round_and_result,
)
from tests.test_safe_core_integration import (
    events_of,
    learn_shop_number,
    ledger,
    root_of,
    second_order,
    settle,
)

__all__ = ["ready", "shop", "world"]
pytestmark = pytest.mark.asyncio

FOUND, RETURNED, AGAIN = (
    f"purchase.double_payment_{name}" for name in ("found", "returned", "open_again")
)


async def named(shop: Shop, case_id: UUID) -> tuple[set[str | None], set[str | None]]:
    """The two payments that the ledger and the page of the case show."""
    names = {shop.payment_id(name): name for name in ("link", "a", "b", "c", "d")}
    async with shop.sessions() as session:
        rows = await list_ledger_purchases(
            session, currency="INR", entry=LedgerEntryType.POSSIBLE_DOUBLE_PAYMENT, limit=1000
        )
        view = await load_recovery_purchase_view(
            session, recovery_case_id=case_id, viewed_at=at(5000)
        )
    (row,) = [item for item in rows if item.purchase_id == view.purchase_id]
    assert view.possible_double_payment
    return (
        {names[str(row.paid_payment_id)], names[str(row.extra_payment_id)]},
        {names[str(view.paid_payment_id)], names[str(view.extra_payment_id)]},
    )


def both(*names: str) -> tuple[set[str], set[str]]:
    return set(names), set(names)


async def kept(shop: Shop, minute: float) -> int:
    """How many payments the second calculation finds with the shop. It finds no difference."""
    root = await root_of(shop, "b")
    (check,) = [item for item in await no_difference(shop, minute) if item.purchase_id == root.id]
    return check.kept_payments


async def told(shop: Shop, case_id: UUID) -> list[str]:
    return [name for name in await events_of(shop, case_id) if "double_payment" in name]


async def last_told(shop: Shop, case_id: UUID) -> dict[str, Any]:
    async with shop.sessions() as session:
        event = await session.scalar(
            select(RecoveryAuditEvent)
            .where(
                RecoveryAuditEvent.recovery_case_id == case_id,
                RecoveryAuditEvent.event_type.in_((FOUND, RETURNED, AGAIN)),
            )
            .order_by(RecoveryAuditEvent.sequence_number.desc())
            .limit(1)
        )
    assert event is not None
    return event.event_data


async def settled_double(shop: Shop, returned: str = "b") -> UUID:
    """Paid on our link and once more on the order. One of the two went back."""
    case_id = await paid_twice(shop)
    order: dict[str, Any] = {"order_id": link_order(shop)} if returned == "link" else {}
    await refund(shop, returned, "processed", 6, **order)
    await one_round(shop, 7)
    assert await ledger(shop) == (RECOVERED if returned == "b" else {})
    return case_id


async def test_a_third_payment_after_a_settled_double_warns_again(shop: Shop) -> None:
    case_id = await settled_double(shop)
    before = await everything_that_acts(shop)
    await shop.webhook("c", "captured", 30)
    # The ledger knows it at once. The history follows with the next round, and only once.
    assert await ledger(shop) == TWICE
    assert (await one_round(shop, 31), await one_round(shop, 32)) == (1, 0)
    assert await ledger(shop) == TWICE
    assert await named(shop, case_id) == both("link", "c")
    assert await kept(shop, 60) == 2
    assert await told(shop, case_id) == [FOUND, RETURNED, AGAIN]
    assert (await last_told(shop, case_id))["kept_payment_ids"] == sorted(
        shop.payment_id(name) for name in ("link", "c")
    )
    assert await everything_that_acts(shop) == before
    # The event again, and one about the payment that went back, change nothing.
    version = (await shop.purchase()).version
    await shop.webhook("c", "captured", 30)
    await shop.webhook("b", "captured", 5)
    assert (await shop.purchase()).version == version


async def test_the_second_refund_fails_later_and_three_payments_are_kept(shop: Shop) -> None:
    case_id = await settled_double(shop)
    await shop.webhook("c", "captured", 30)
    await one_round(shop, 31)
    await refund(shop, "b", "failed", 60)
    assert await one_round(shop, 61) == 0, "it was open already"
    assert await ledger(shop) == TWICE
    assert await kept(shop, 70) == 3
    # One goes back: two are left. Another one: nothing is open any more.
    await refund(shop, "c", "processed", 80, refund_id="rc", made=80)
    assert await one_round(shop, 81) == 0
    assert (await ledger(shop), await kept(shop, 82)) == (TWICE, 2)
    assert await named(shop, case_id) == both("link", "b")
    await refund(shop, "b", "processed", 90, refund_id="r2", made=90)
    assert await one_round(shop, 91) == 1
    assert (await ledger(shop), await kept(shop, 92)) == (RECOVERED, 1)
    assert await told(shop, case_id) == [FOUND, RETURNED, AGAIN, RETURNED]


async def test_the_first_payment_was_refunded_and_a_third_one_arrives(shop: Shop) -> None:
    case_id = await settled_double(shop, returned="link")
    assert await kept(shop, 8) == 1
    await shop.webhook("c", "captured", 30)
    await one_round(shop, 31)
    assert await ledger(shop) == TWICE
    assert await named(shop, case_id) == both("b", "c")
    assert await kept(shop, 60) == 2
    # The recovered payment is back with the customer. It is never counted as recovered again.
    await refund(shop, "c", "processed", 70, made=70, refund_id="rc")
    await one_round(shop, 71)
    assert (await ledger(shop), await kept(shop, 72)) == ({}, 1)


async def test_the_third_payment_is_refunded_and_the_refund_fails(shop: Shop) -> None:
    case_id = await settled_double(shop)
    await shop.webhook("c", "captured", 30)
    await one_round(shop, 31)
    await refund(shop, "c", "created", 40, made=40, told=0)
    assert await one_round(shop, 41) == 0 and await ledger(shop) == TWICE, "only started"
    await refund(shop, "c", "processed", 50, made=40)
    assert await one_round(shop, 51) == 1
    assert (await ledger(shop), await kept(shop, 52)) == (RECOVERED, 1)
    await refund(shop, "c", "failed", 60, made=40)
    assert await one_round(shop, 61) == 1
    assert (await ledger(shop), await kept(shop, 62)) == (TWICE, 2)
    assert await named(shop, case_id) == both("link", "c")
    assert await told(shop, case_id) == [FOUND, RETURNED, AGAIN, RETURNED, AGAIN]


async def test_an_unclear_refund_of_the_third_payment_keeps_the_warning(shop: Shop) -> None:
    case_id = await settled_double(shop)
    await shop.webhook("c", "captured", 30)
    await refund(shop, "c", "failed", 40, made=40)
    await refund(shop, "c", "processed", 41, made=40)
    await one_round(shop, 42)
    assert (await shop.attempt("c")).refund_unclear_minor == AMOUNT
    assert await ledger(shop) == TWICE
    assert (await last_told(shop, case_id))["unclear_payment_ids"] == [shop.payment_id("c")]


async def test_a_third_payment_of_which_only_a_part_went_back_is_kept(shop: Shop) -> None:
    await settled_double(shop)
    await shop.webhook("c", "captured", 30)
    await refund(shop, "c", "processed", 40, made=40, amount=100_000)
    await one_round(shop, 41)
    assert (await ledger(shop), await kept(shop, 42)) == (TWICE, 2)


async def test_a_third_try_that_failed_is_no_payment(shop: Shop) -> None:
    await settled_double(shop)
    await shop.webhook("c", "failed", 30)
    assert await one_round(shop, 31) == 0
    assert (await ledger(shop), await kept(shop, 32)) == (RECOVERED, 1)


STEPS = {"b": 5.0, "b back": 6.0, "c": 7.0}


@pytest.mark.parametrize("order", list(permutations(STEPS)), ids=" - ".join)
@pytest.mark.parametrize("rounds", ["after each", "at the end"])
async def test_every_order_of_the_events_ends_with_the_same_warning(
    shop: Shop, order: tuple[str, ...], rounds: str
) -> None:
    case_id = await paid_twice(shop, second=False)
    for number, step in enumerate(order):
        if step == "b back":
            await refund(shop, "b", "processed", STEPS[step])
        else:
            await shop.webhook(step, "captured", STEPS[step])
        if rounds == "after each":
            await one_round(shop, 10 + number)
    await one_round(shop, 20)
    assert await ledger(shop) == TWICE
    assert await named(shop, case_id) == both("link", "c")
    assert await kept(shop, 60) == 2
    history = await told(shop, case_id)
    assert history[0] == FOUND and history[-1] in (FOUND, AGAIN)


# --- Joined purchases. --------------------------------------------------------------------------


@pytest.mark.parametrize("third_refund_fails", [False, True])
async def test_the_third_payment_came_on_an_order_that_is_joined_later(
    shop: Shop, third_refund_fails: bool
) -> None:
    """Nobody knew that the second order belongs to the same purchase."""
    case_id = await paid_twice(shop)
    await refund(shop, "b", "processed", 6)
    await shop.webhook("x", "failed", 7, order_id=second_order(shop))
    await shop.webhook("c", "captured", 8, order_id=second_order(shop))
    if third_refund_fails:
        await refund(shop, "c", "processed", 9, order_id=second_order(shop), refund_id="rc", made=9)
    await one_round(shop, 10)
    assert await ledger(shop) == RECOVERED
    await learn_shop_number(shop, "a", 11)
    await learn_shop_number(shop, "x", 11)
    await settle(shop, 12)
    await settle(shop, 13)
    assert (await root_of(shop, "c")).id == (await root_of(shop, "b")).id
    await one_round(shop, 14)
    if third_refund_fails:
        assert await ledger(shop) == RECOVERED
        await refund(shop, "c", "failed", 60, order_id=second_order(shop), refund_id="rc", made=9)
        await one_round(shop, 61)
    assert await ledger(shop) == TWICE
    assert await named(shop, case_id) == both("link", "c")
    assert await kept(shop, 90) == 2


async def test_two_settled_doubles_become_one_open_double_when_they_are_joined(
    shop: Shop,
) -> None:
    await shop.webhook("a", "captured", 1)
    await shop.webhook("b", "captured", 2)
    await refund(shop, "b", "processed", 3, made=3)
    await shop.webhook("c", "captured", 4, order_id=second_order(shop))
    await shop.webhook("d", "captured", 5, order_id=second_order(shop))
    await refund(shop, "c", "processed", 6, order_id=second_order(shop), refund_id="rc", made=6)
    assert await ledger(shop) == {}
    await learn_shop_number(shop, "a", 11)
    await learn_shop_number(shop, "c", 11)
    await settle(shop, 12)
    await settle(shop, 13)
    root = await root_of(shop, "d")
    assert root.id == (await root_of(shop, "a")).id
    assert await ledger(shop) == TWICE
    assert (root.paid_provider_payment_id, root.possible_double_payment_id) == (
        shop.payment_id("a"),
        shop.payment_id("d"),
    )
    assert await kept(shop, 60) == 2


async def test_an_order_with_two_payments_counts_once_after_it_was_joined(shop: Shop) -> None:
    """The row of the order keeps its own mark. Its payments now count for the purchase alone."""
    await shop.webhook("a", "failed", 1)
    await shop.webhook("c", "captured", 4, order_id=second_order(shop))
    await shop.webhook("d", "captured", 5, order_id=second_order(shop))
    assert await ledger(shop) == TWICE
    await learn_shop_number(shop, "a", 11)
    await learn_shop_number(shop, "c", 11)
    await settle(shop, 12)
    await settle(shop, 13)
    assert (await root_of(shop, "c")).id == (await root_of(shop, "a")).id
    assert await ledger(shop) == TWICE
    await refund(shop, "d", "processed", 20, order_id=second_order(shop), refund_id="rd", made=20)
    assert await ledger(shop) == {}


# --- The shop and the receipt. ------------------------------------------------------------------


@pytest.mark.parametrize("minute", [40, TEN_DAYS])
async def test_the_shop_hears_of_a_third_payment(ready: World, minute: float) -> None:
    shop = ready.shop
    await recovered_and_told(ready)
    twice = ("needs_attention", "possible_double_payment")
    said = [("recovered", None), twice, ("recovered", None)]
    await shop.webhook("a", "captured", 9)
    await round_and_result(ready, 10)
    await refund(shop, "a", "processed", 20, made=20)
    assert await round_and_result(ready, 21) == said
    before = await everything_that_acts(shop)
    await shop.webhook("c", "captured", minute)
    assert await round_and_result(ready, minute + 1) == [*said, twice]
    assert await round_and_result(ready, minute + 2) == [*said, twice]
    await no_difference(shop, minute + 60)
    await refund(shop, "c", "processed", minute + 100, made=minute + 100, refund_id="rc")
    assert await round_and_result(ready, minute + 101) == [*said, twice, ("recovered", None)]
    await no_difference(shop, minute + 160)
    assert await ledger(shop) == RECOVERED
    assert await everything_that_acts(shop) == before


async def test_the_shop_hears_that_the_counted_payment_went_back_and_two_others_stay(
    ready: World,
) -> None:
    shop = ready.shop
    await recovered_and_told(ready)
    await shop.webhook("a", "captured", 9)
    await round_and_result(ready, 10)
    await refund(shop, "b", "processed", 20, made=20)
    returned = ("needs_attention", "payment_returned")
    assert (await round_and_result(ready, 21))[-1] == returned
    await shop.webhook("c", "captured", 40)
    twice = ("needs_attention", "possible_double_payment")
    assert (await round_and_result(ready, 41))[-1] == twice
    await no_difference(shop, 100)


async def test_the_receipt_says_recovered_only_while_one_payment_is_kept(shop: Shop) -> None:
    case_id = await settled_double(shop)
    await issue(shop, 8)
    await shop.webhook("c", "captured", 30)
    await one_round(shop, 31)
    await issue(shop, 32)
    await refund(shop, "c", "processed", 50, made=50, refund_id="rc")
    await one_round(shop, 51)
    await issue(shop, 52)
    found = await receipts(shop, case_id)
    assert [item.kind == "recovered" for item in found] == [True, False, True]
    assert [part(item, "outcome")["possible_double_payment"] for item in found] == [
        False,
        True,
        False,
    ]


# --- What the purchase names. -------------------------------------------------------------------


async def test_a_purchase_stored_before_the_correction_warns_too(shop: Shop) -> None:
    """The row still names only the payment that went back. The ledger counts. The second
    calculation says that the name is wrong, and the next round of the worker corrects it."""
    case_id = await settled_double(shop)
    old = await shop.purchase()
    await shop.webhook("c", "captured", 30)
    async with shop.sessions.begin() as session:
        await session.execute(
            update(Purchase)
            .where(Purchase.id == old.id)
            .values(
                possible_double_payment_at=old.possible_double_payment_at,
                possible_double_payment_id=old.possible_double_payment_id,
            )
        )
    assert await ledger(shop) == TWICE
    assert await named(shop, case_id) == both("link", "c")
    checks = await money_of(shop, 60)
    assert codes(checks, Verdict.DIFFERENCE) == {"double_payment_not_marked"}
    await one_round(shop, 61)
    assert (await shop.purchase()).possible_double_payment_id == shop.payment_id("c")
    await no_difference(shop, 70)


async def test_a_third_payment_that_only_an_answer_about_a_link_names(shop: Shop) -> None:
    """Its event is lost. The name is kept, so that Razorpay is asked about it."""
    await settled_double(shop)

    async def tell(name: str) -> bool:
        async with shop.sessions.begin() as session:
            purchase = await session.scalar(
                select(Purchase).where(Purchase.provider_reference == shop.order_id)
            )
            assert purchase is not None
            return await name_double_payment(
                session, purchase, told_payment_ids=(shop.payment_id(name),), told_at=at(30)
            )

    assert await tell("b") is False, "that one went back"
    assert await tell("link") is False
    assert await ledger(shop) == RECOVERED
    assert await tell("c") is True
    assert await tell("c") is False
    assert await ledger(shop) == TWICE
    assert (await shop.purchase()).possible_double_payment_id == shop.payment_id("c")
    await shop.webhook("c", "captured", 29)
    assert await ledger(shop) == TWICE
    await refund(shop, "c", "processed", 50, made=50, refund_id="rc")
    assert await ledger(shop) == RECOVERED


async def test_a_kept_payment_never_loses_its_name_to_a_newer_one(shop: Shop) -> None:
    """The event of a payment on our link named an order that we did not know, so its row stands
    in a purchase of its own (T-137). Only its name says that it was made for this purchase."""
    case_id, action_id = await shop.case_with_link()
    await shop.webhook("b", "captured", 4)
    shop.links.pay(shop.payment_id("link"))
    await shop.reconcile(case_id, action_id, 5)
    await shop.webhook("link", "captured", 5, order_id=link_order(shop))
    assert (await root_of(shop, "link")).id != (await root_of(shop, "b")).id
    assert await ledger(shop) == TWICE
    await refund(shop, "b", "processed", 6)
    await one_round(shop, 7)
    assert "possible_double_payment" not in await ledger(shop)
    await shop.webhook("c", "captured", 30)
    await one_round(shop, 31)
    assert await ledger(shop) == TWICE
    assert await named(shop, case_id) == both("link", "c")


@pytest.mark.parametrize("who_asks", ["outcome worker", "withdrawal"])
async def test_the_third_payment_was_made_on_our_link_and_its_event_is_lost(
    shop: Shop, who_asks: str
) -> None:
    case_id, action_id = await shop.case_with_link()
    await shop.webhook("b", "captured", 4)
    await shop.webhook("d", "captured", 4.2)
    await refund(shop, "d", "processed", 4.4, made=4.3)
    shop.links.pay(shop.payment_id("c"))
    if who_asks == "withdrawal":
        await shop.guard(case_id, 5)
    else:
        await shop.reconcile(case_id, action_id, 5)
    await one_round(shop, 6)
    assert await ledger(shop) == TWICE
    assert await named(shop, case_id) == both("b", "c")
