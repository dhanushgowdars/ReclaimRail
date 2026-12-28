import pytest
from sqlalchemy import select
from app.db.models.payment import PaymentAttempt
from app.services.recovery_outcome_batch import settle_recovery_refunds, record_double_payments
from tests.test_purchase_recovery_integration import AMOUNT, Shop, at, shop
from tests.test_safe_core_integration import ledger
__all__=["shop"]

async def state(shop, name):
    async with shop.sessions() as s:
        p=(await s.scalars(select(PaymentAttempt).where(PaymentAttempt.provider_payment_id==shop.payment_id(name)))).one()
        return p.current_state,p.amount_refunded_minor

@pytest.mark.asyncio
@pytest.mark.parametrize("first,extra",[("refunded",{}),("captured",{"amount_refunded":AMOUNT})])
async def test_refund_taken_back(shop: Shop, first, extra):
    case_id, action_id = await shop.case_with_link()
    shop.links.pay(shop.payment_id("link"))
    await shop.reconcile(case_id, action_id, 4)
    o = f"order_link_{shop.order_id[-20:]}"
    await shop.webhook("link","captured",4.5,order_id=o)
    await shop.webhook("b","captured",5)
    print("\nboth paid      ", await ledger(shop))
    await shop.webhook("b",first,6,extra=extra)
    await settle_recovery_refunds(shop.sessions, reference_time=at(7), batch_size=100)
    await record_double_payments(shop.sessions, reference_time=at(7), batch_size=100)
    print("refund told    ", await ledger(shop), await state(shop,"b"))
    # The refund failed: Razorpay now says captured, nothing given back.
    await shop.webhook("b","captured",60,extra={"amount_refunded":0})
    await settle_recovery_refunds(shop.sessions, reference_time=at(61), batch_size=100)
    print("refund took back", await ledger(shop), await state(shop,"b"))
