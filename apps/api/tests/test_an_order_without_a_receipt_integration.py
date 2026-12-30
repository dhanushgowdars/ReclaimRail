"""An ordinary shop may make its Razorpay order without a receipt (T-163).

Razorpay then says ``"receipt": null``. The real adapter, services and PostgreSQL; only the HTTP
answer is made here. A missing receipt is no reason to lose the payment, and never a reason to guess
which purchase or which shop it belongs to.
"""

from typing import Any

import httpx2
import pytest

from app.core.config import get_settings
from app.integrations.razorpay.orders import RazorpayOrderProvider, RazorpayOrderProviderError
from app.services.payment_truth_reconciliation import reconcile_payment_truth_batch
from tests.test_a_payment_learns_its_shop_integration import number, second_order
from tests.test_order_registration_integration import Orders, order_row, orders, register, report
from tests.test_purchase_recovery_integration import AMOUNT, Shop, at, run_intake, shop

__all__ = ["orders", "shop"]
MISSING = object()
WITHOUT_ONE = pytest.mark.parametrize("receipt", [None, "", MISSING], ids=["null", "empty", "gone"])


def answer(order_id: str, receipt: object, **changes: Any) -> dict[str, Any]:
    order = {
        "id": order_id,
        "entity": "order",
        "amount": AMOUNT,
        "amount_paid": 0,
        "amount_due": AMOUNT,
        "currency": "INR",
        "receipt": receipt,
        "status": "attempted",
        "attempts": 1,
        "created_at": int(at(0).timestamp()),
        "notes": [],
    } | changes
    if receipt is MISSING:
        del order["receipt"]
    return order


def razorpay(*orders: dict[str, Any], failed: dict[str, str]) -> RazorpayOrderProvider:  # noqa: F811
    """The real adapter. ``failed`` names the failed payment of each order."""
    known = {order["id"]: order for order in orders}

    def reply(request: httpx2.Request) -> httpx2.Response:
        _, _, _, order_id, *payments = request.url.path.split("/")
        if not payments:
            return httpx2.Response(200, request=request, json=known[order_id])
        items = [
            {
                "id": payment_id,
                "amount": AMOUNT,
                "currency": "INR",
                "status": "failed",
                "order_id": order_id,
                "method": "upi",
                "created_at": int(at(0).timestamp()),
                "error_code": "BAD_REQUEST_ERROR",
                "error_reason": "incorrect_pin",
            }
            for payment_id, of in failed.items()
            if of == order_id
        ]
        return httpx2.Response(200, request=request, json={"count": len(items), "items": items})

    return RazorpayOrderProvider(
        key_id="rzp_test_local",
        key_secret="only-a-stand-in",
        base_url="https://api.razorpay.test",
        transport=httpx2.MockTransport(reply),
    )


async def check(shop: Shop, provider: RazorpayOrderProvider, *names: str) -> None:  # noqa: F811
    await reconcile_payment_truth_batch(
        shop.sessions,
        provider=provider,
        reference_time=at(1),
        batch_size=10,
        payment_attempt_ids=[(await shop.attempt(name)).id for name in names],
        own_account_id=shop.account_id,
    )


@WITHOUT_ONE
@pytest.mark.asyncio
async def test_a_failed_payment_of_an_ordinary_order_enters_recovery(
    shop: Shop,  # noqa: F811
    receipt: object,
) -> None:
    """Before: the whole answer counted as malformed, so the payment never entered recovery."""
    await shop.webhook("a", "failed", 0)
    await check(
        shop,
        razorpay(answer(shop.order_id, receipt), failed={shop.payment_id("a"): shop.order_id}),
        "a",
    )

    purchase = await shop.purchase()
    assert purchase.merchant_reference_checked_at == at(1)
    # The number is not made up. The shop is the one that the signed event named.
    assert (await shop.attempt("a")).merchant_reference is None
    assert purchase.account_id == shop.account_id
    await shop.allow_contact()
    (case_id,) = await run_intake(shop, 3, orders_checked=False)
    assert (await shop.case(case_id)).status == "ready"


@WITHOUT_ONE
@pytest.mark.asyncio
async def test_two_orders_without_a_number_are_never_joined(
    shop: Shop,  # noqa: F811
    receipt: object,
) -> None:
    second = second_order(shop)
    await shop.webhook("a", "failed", 0)
    await shop.webhook("b", "failed", 0, order_id=second)
    provider = razorpay(
        answer(shop.order_id, receipt),
        answer(second, receipt),
        failed={shop.payment_id("a"): shop.order_id, shop.payment_id("b"): second},
    )
    await check(shop, provider, "a", "b")

    first, other = await shop.attempt("a"), await shop.attempt("b")
    assert first.purchase_id != other.purchase_id
    assert (await order_row(shop, second)).joined_into_id is None


@pytest.mark.asyncio
async def test_the_number_in_the_order_still_joins_two_orders(shop: Shop) -> None:  # noqa: F811
    second = second_order(shop)
    await shop.webhook("a", "failed", 0)
    await shop.webhook("b", "failed", 0, order_id=second)
    noted = {"notes": {"purchase_id": number(shop)}}
    provider = razorpay(
        answer(shop.order_id, None, **noted),
        answer(second, "a receipt of its own", **noted),
        failed={shop.payment_id("a"): shop.order_id, shop.payment_id("b"): second},
    )
    await check(shop, provider, "a", "b")
    assert (await shop.attempt("a")).merchant_reference == number(shop)
    assert (await shop.attempt("b")).merchant_reference == number(shop)


@pytest.mark.asyncio
async def test_a_shop_whose_number_is_the_receipt_stays_unknown_without_one(
    shop: Shop,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The old setting takes the purchase number from the receipt. Then a missing one is a missing
    number: another order may be paying for the same purchase, so nothing starts."""
    monkeypatch.setattr(get_settings(), "merchant_purchase_from_receipt", True)
    await shop.webhook("a", "failed", 0)
    failed = {shop.payment_id("a"): shop.order_id}
    await check(shop, razorpay(answer(shop.order_id, None), failed=failed), "a")
    await shop.allow_contact()
    assert (await shop.purchase()).merchant_reference_checked_at is None
    assert await run_intake(shop, 3, orders_checked=False) == ()


@WITHOUT_ONE
@pytest.mark.asyncio
async def test_a_reported_order_is_verified_without_a_receipt(
    orders: Orders,  # noqa: F811
    receipt: object,
) -> None:
    order_id = orders.create(orders.shop.order_id)
    orders.orders[order_id] = answer(order_id, receipt)
    await register(orders.shop, order_id, -5)
    await orders.check(-4)
    assert (await report(orders.shop, order_id)).status == "verified"


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"amount": AMOUNT + 1, "amount_due": AMOUNT + 1}, "order_amount_differs"),
        ({"notes": {"purchase_id": "somebody else's"}}, "purchase_number_differs"),
    ],
)
@pytest.mark.asyncio
async def test_a_wrong_order_is_still_refused_without_a_receipt(
    orders: Orders,  # noqa: F811
    change: dict[str, Any],
    reason: str,
) -> None:
    order_id = orders.create(orders.shop.order_id)
    orders.orders[order_id] = answer(order_id, None, **change)
    await register(orders.shop, order_id, -5)
    await orders.check(-4)
    refused = await report(orders.shop, order_id)
    assert (refused.status, refused.review_reason) == ("refused", reason)


@pytest.mark.parametrize("receipt", ["x" * 41, 7, ["a"]])
@pytest.mark.asyncio
async def test_a_receipt_that_cannot_be_one_is_still_refused(receipt: object) -> None:
    provider = razorpay(answer("order_x", receipt), failed={})
    with pytest.raises(RazorpayOrderProviderError):
        await provider.fetch_order("order_x")


@pytest.mark.asyncio
async def test_a_known_receipt_is_read_as_before() -> None:
    order = await razorpay(answer("order_x", " r-1 "), failed={}).fetch_order("order_x")
    assert order.receipt == "r-1"
