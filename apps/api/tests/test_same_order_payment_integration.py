"""A customer pays again on the ORIGINAL order. Local replay, no Razorpay call.

The order of events follows Razorpay's documentation (late authorisation, BP-06, BP-25). It shows
how our own ledger counts them. It proves nothing about Razorpay.
"""

import pytest

from app.services.recovery_compensation_service import RecoveryCompensationDisposition
from app.services.recovery_outcome_batch import settle_recovery_refunds
from tests.test_purchase_recovery_integration import AMOUNT, Shop, at, shop
from tests.test_safe_core_integration import ledger

__all__ = ["shop"]


@pytest.mark.asyncio
async def test_a_second_attempt_on_the_same_order_counts_once(shop: Shop) -> None:  # noqa: F811
    case_id = await shop.failed_case()
    assert await ledger(shop) == {"at_risk": AMOUNT}

    await shop.webhook("b", "captured", 4)
    await shop.webhook("b", "captured", 4.1)

    purchase = await shop.purchase()
    assert (purchase.status, purchase.paid_source) == ("paid", "customer_payment")
    assert purchase.paid_provider_payment_id == shop.payment_id("b")
    assert purchase.possible_double_payment_at is None
    # Without an address of ours nothing says that WE brought the customer back. The purchase
    # leaves "at risk" and counts as no recovery. With an address it is credited once (T-28),
    # see test_original_order_recovery_integration.py.
    assert await ledger(shop) == {}

    guarded = await shop.guard(case_id, 5)
    assert guarded is RecoveryCompensationDisposition.CANCELLED
    assert (await shop.case(case_id)).status == "cancelled"


@pytest.mark.asyncio
async def test_a_late_first_payment_on_the_paid_order_is_never_a_second_sale(
    shop: Shop,  # noqa: F811
) -> None:
    """REPLAY of a late success. Test Mode cannot produce a real one."""
    await shop.failed_case()
    await shop.webhook("b", "captured", 4)

    await shop.webhook("a", "authorized", 30, extra={"late_authorized": True})
    assert await ledger(shop) == {"possible_double_payment": AMOUNT}

    await shop.webhook("a", "refunded", 31)
    await settle_recovery_refunds(shop.sessions, reference_time=at(32), batch_size=100)

    purchase = await shop.purchase()
    assert (purchase.status, purchase.paid_provider_payment_id) == ("paid", shop.payment_id("b"))
    assert await ledger(shop) == {}
