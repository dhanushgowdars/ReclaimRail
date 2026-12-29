"""Several old answers of the API may not hide a double payment (T-122).

The recorded story through the real services, the ledger and the second calculation, against
PostgreSQL with a simulated Razorpay. Nothing here is evidence about Razorpay itself.
"""

import pytest

from tests.money_check import no_difference
from tests.test_purchase_recovery_integration import AMOUNT, Shop, shop
from tests.test_refund_finality_integration import (
    TWICE,
    everything_that_acts,
    money,
    one_round,
    paid_twice,
    refund,
    told_by_api,
)
from tests.test_safe_core_integration import ledger

__all__ = ["shop"]
pytestmark = pytest.mark.asyncio
HALF = AMOUNT // 2


@pytest.mark.parametrize(
    "looks",
    [
        pytest.param((), id="no old answer"),
        pytest.param(((8.1, 0),), id="one"),
        pytest.param(((8.1, 0), (8.2, HALF)), id="two that rise"),
        pytest.param(((8.1, HALF), (8.2, 0)), id="two that fall"),
        pytest.param(((8.1, 0), (8.2, HALF), (8.3, 0), (8.4, HALF)), id="four"),
    ],
)
@pytest.mark.parametrize(
    "first_total",
    [
        pytest.param(HALF, id="exact"),
        # The first event names the total from before its own refund. The next one corrects it.
        pytest.param(0, id="first signed total out of date"),
    ],
)
async def test_old_answers_do_not_hide_that_one_half_never_went_back(
    shop: Shop, looks: tuple[tuple[float, int], ...], first_total: int
) -> None:
    """The second payment is given back in two halves. The first half fails, and Razorpay leaves it
    in the total. The second half is processed. So one half is still with the shop."""
    await paid_twice(shop)
    before = await everything_that_acts(shop)
    first = {"amount": HALF, "refund_id": "a", "made": 6}
    second = {"amount": HALF, "refund_id": "b", "made": 8}
    await refund(shop, "b", "created", 6, told=first_total, **first)
    await refund(shop, "b", "failed", 7, told=HALF, **first)
    await refund(shop, "b", "created", 8, told=AMOUNT, **second)
    assert [await told_by_api(shop, "b", total, minute) for minute, total in looks] == [
        True for _ in looks
    ], "each of these answers is stored"
    await one_round(shop, 8.5)
    # While an old answer is the newest one, it may add doubt. It never gives money back.
    assert await ledger(shop) == TWICE and (await money(shop))[1] == 0
    await refund(shop, "b", "processed", 9, told=AMOUNT, **second)
    for minute in (10, 30, 600):
        await told_by_api(shop, "b", AMOUNT, minute)
        await one_round(shop, minute + 1)
        assert (await ledger(shop), await money(shop)) == (TWICE, ("captured", HALF, 0, 0))
    await no_difference(shop, 700)
    assert await everything_that_acts(shop) == before
    # When the rest comes back too, the warning ends.
    third = {"amount": AMOUNT - HALF, "refund_id": "c", "made": 800}
    await refund(shop, "b", "processed", 801, told=AMOUNT, **third)
    await one_round(shop, 802)
    assert (await money(shop))[1:] == (AMOUNT, 0, 0)
