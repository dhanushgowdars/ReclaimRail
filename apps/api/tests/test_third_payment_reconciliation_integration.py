"""The second calculation finds two payments that are still with the shop, whatever is stored.

A double payment was settled by a refund and a third payment came. What the product stores is set by
hand here, so these tests hold whether the product is right or not. Against PostgreSQL with a
simulated Razorpay: nothing here is evidence about Razorpay itself.
"""

import json

import pytest
from sqlalchemy import update

from app.db.models.purchase import Purchase
from app.reconciliation import PurchaseCheck, Verdict
from app.reconciliation.report import as_report
from tests.money_check import findings, money_of
from tests.test_original_order_recovery_integration import World, ready, world
from tests.test_purchase_recovery_integration import Shop, at, shop
from tests.test_reconciliation_integration import RESULT, change
from tests.test_refund_finality_integration import (
    paid_twice,
    recovered_and_told,
    refund,
    round_and_result,
)

__all__ = ["ready", "shop", "world"]
pytestmark = pytest.mark.asyncio


async def with_name(shop: Shop, purchase: Purchase, name: str | None) -> PurchaseCheck:
    """The second calculation, while the purchase names this payment as the second one."""
    async with shop.sessions.begin() as session:
        await session.execute(
            update(Purchase)
            .where(Purchase.id == purchase.id)
            .values(
                possible_double_payment_id=shop.payment_id(name) if name else None,
                possible_double_payment_at=at(30) if name else None,
            )
        )
    checks = await money_of(shop, 60)
    return next(item for item in checks if item.purchase_id == purchase.id)


async def test_a_mark_that_names_a_returned_payment_is_a_difference(shop: Shop) -> None:
    await paid_twice(shop)
    purchase = await shop.purchase()
    await refund(shop, "b", "processed", 6)
    settled = await with_name(shop, purchase, "b")
    assert (settled.kept_payments, settled.differences) == (1, ())

    await shop.webhook("c", "captured", 30)
    for name, stored in (
        ("b", f"the mark names payment {shop.payment_id('b')}, which was returned"),
        (None, "it is not marked as possibly paid twice"),
    ):
        check = await with_name(shop, purchase, name)
        assert check.kept_payments == 2
        assert as_report(check)["calculated_from_events"]["kept_payments"] == 2
        (found,) = check.differences
        assert (found.code, found.calculated, found.stored) == (
            "double_payment_not_marked",
            "2 payments succeeded and were not returned",
            stored,
        )
    assert (await with_name(shop, purchase, "c")).differences == ()

    # The refund of the second one fails too. Then every name of the three is right.
    await refund(shop, "b", "failed", 40)
    for name in ("b", "c"):
        check = await with_name(shop, purchase, name)
        assert (check.kept_payments, check.differences) == (3, ())


async def test_an_unclear_refund_is_not_called_returned(shop: Shop) -> None:
    await paid_twice(shop)
    purchase = await shop.purchase()
    await refund(shop, "b", "failed", 6)
    await refund(shop, "b", "processed", 7)
    check = await with_name(shop, purchase, "b")
    assert (check.kept_payments, check.differences) == (2, ())


@pytest.mark.parametrize(
    ("back", "said", "is_right"),
    [
        ("a", {"result": "needs_attention", "reason": "possible_double_payment"}, True),
        ("a", {"result": "recovered", "reason": None}, False),
        ("a", {"result": "stopped", "reason": "paid_without_us"}, False),
        ("b", {"result": "needs_attention", "reason": "possible_double_payment"}, True),
        ("b", {"result": "needs_attention", "reason": "payment_returned"}, False),
    ],
)
async def test_the_shop_must_hear_that_two_payments_are_kept(
    ready: World, back: str, said: dict[str, str | None], is_right: bool
) -> None:
    """``b`` is the recovered payment, ``a`` the second one. One of them went back, ``c`` came."""
    shop = ready.shop
    await recovered_and_told(ready)
    await shop.webhook("a", "captured", 9)
    await round_and_result(ready, 10)
    await refund(shop, back, "processed", 20, made=20)
    await shop.webhook("c", "captured", 30)
    await round_and_result(ready, 31)
    came_through_us = said["result"] == "recovered"
    message = said | {
        "payment_id": shop.payment_id("b") if came_through_us else None,
        "credit": "reported_by_address" if came_through_us else None,
    }
    await change(shop, RESULT.format("CAST(:message AS jsonb)"), message=json.dumps(message))
    checks = await money_of(shop, 60)
    wrong = [
        item
        for item in findings(checks, Verdict.DIFFERENCE)
        if item.code == "result_to_shop_differs"
    ]
    assert (wrong == []) is is_right
