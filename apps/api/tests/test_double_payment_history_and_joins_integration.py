"""A double payment beside others in the database, across joined orders, and without a name.

The history of one purchase may not depend on another purchase, an order that is joined may not take
a warning with it, and one payment is never two. The real services against PostgreSQL with a
simulated Razorpay, so nothing here is evidence about Razorpay itself.
"""

from collections.abc import AsyncIterator
from itertools import permutations
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, update

from app.db.models.purchase import Purchase
from app.db.models.recovery import RecoveryAuditActor
from app.db.models.recovery_receipt import RecoveryReceipt
from app.reconciliation import Verdict
from app.services.recovery_audit_store import (
    RecoveryAuditAppendRequest,
    append_recovery_audit_event,
)
from tests.money_check import codes, money_of, no_difference
from tests.test_ended_and_held_recoveries_integration import tell
from tests.test_original_order_recovery_integration import World, failed_payment_of, ready, world
from tests.test_purchase_recovery_integration import AMOUNT, Shop, at, shop
from tests.test_recovery_receipt_integration import issue, receipts
from tests.test_refund_finality_integration import (
    RECOVERED,
    TWICE,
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
    shop_number,
)
from tests.test_third_payment_integration import AGAIN, FOUND, RETURNED, both, named, told

__all__ = ["ready", "shop", "world"]
pytestmark = pytest.mark.asyncio
A_DAY = 24 * 60


@pytest_asyncio.fixture
async def others(shop: Shop) -> AsyncIterator[list[Shop]]:
    """Two more shops with a purchase of their own."""
    made = []
    for _ in range(2):
        number = uuid4().hex
        made.append(
            Shop(
                sessions=shop.sessions,
                account_id=f"acc_purchase_{number}",
                order_id=f"order_{number}",
            )
        )
    yield made
    for other in made:
        async with shop.sessions.begin() as session:
            await session.execute(
                delete(RecoveryReceipt).where(RecoveryReceipt.account_id == other.account_id)
            )
        await other.cleanup()


async def double_with_case(shop: Shop) -> UUID:
    case_id = await paid_twice(shop, second=False)
    await shop.webhook("b", "captured", 5)
    return case_id


# --- The history of several purchases. ----------------------------------------------------------


@pytest.mark.parametrize("purchases", [2, 3])
async def test_quiet_rounds_write_nothing_however_many_purchases_were_paid_twice(
    shop: Shop, others: list[Shop], purchases: int
) -> None:
    shops = [shop, *others][:purchases]
    cases = [await double_with_case(item) for item in shops]
    assert await one_round(shop, 6) == purchases
    await refund(shop, "b", "processed", 7)
    assert await one_round(shop, 8) == 1
    await issue(shop, 8.5)

    async def state() -> list[tuple[int, int, int]]:
        return [
            (
                len(await receipts(item, case_id)),
                (await item.case(case_id)).version,
                len(await events_of(item, case_id)),
            )
            for item, case_id in zip(shops, cases, strict=True)
        ]

    before = await state()
    written = []
    for number in range(6):
        written.append(await one_round(shop, 9 + number))
        await issue(shop, 9.5 + number)
    assert written == [0] * 6
    assert await state() == before
    assert [await told(item, case_id) for item, case_id in zip(shops, cases, strict=True)] == [
        [FOUND, RETURNED],
        *[[FOUND]] * (purchases - 1),
    ]


async def test_a_worker_whose_clock_is_behind_repeats_no_entry(shop: Shop) -> None:
    """Its entries carry its own time. The last one is the one that the database got last."""
    case_id = await paid_twice(shop)
    await one_round(shop, 100)
    await refund(shop, "b", "processed", 101)
    await one_round(shop, 90)
    await refund(shop, "b", "failed", 103)
    await one_round(shop, 102)
    before = await told(shop, case_id)
    assert before == [FOUND, RETURNED, AGAIN]
    await refund(shop, "b", "processed", 104, refund_id="r2", made=104, told=AMOUNT)
    written = [await one_round(shop, minute) for minute in (84, 85, 86, 87, 105, 106)]
    assert written == [1, 0, 0, 0, 0, 0]
    assert await told(shop, case_id) == [*before, RETURNED]


@pytest.mark.parametrize(
    ("repeated", "added"),
    [
        ([RETURNED, AGAIN, RETURNED, AGAIN], [RETURNED]),
        ([RETURNED, AGAIN, RETURNED], []),
        ([RETURNED, RETURNED, RETURNED], []),
        ([RETURNED, AGAIN, AGAIN, AGAIN], [RETURNED]),
    ],
)
async def test_a_history_with_repeated_entries_is_quiet_after_one_more_at_most(
    shop: Shop, others: list[Shop], repeated: list[str], added: list[str]
) -> None:
    """Older versions wrote again and again as soon as two purchases were paid twice."""
    case_id = await double_with_case(shop)
    await double_with_case(others[0])
    await one_round(shop, 6)
    for number, event_type in enumerate(repeated):
        async with shop.sessions.begin() as session:
            await append_recovery_audit_event(
                session,
                recovery_case_id=case_id,
                request=RecoveryAuditAppendRequest(
                    event_type=event_type,
                    actor_type=RecoveryAuditActor.RAZORPAY,
                    event_data={},
                    occurred_at=at(6.1 + number / 100),
                ),
            )
    await refund(shop, "b", "processed", 7)
    written = [await one_round(shop, 8 + number) for number in range(4)]
    assert written == [len(added), 0, 0, 0]
    assert await told(shop, case_id) == [FOUND, *repeated, *added]


# --- Orders that are joined. --------------------------------------------------------------------


def third_order(shop: Shop) -> str:
    return f"order_third_{shop.order_id[-20:]}"


async def order_paid_twice_and_returned(shop: Shop, names: str, order_id: str) -> None:
    for number, name in enumerate(names):
        await shop.webhook(name, "captured", 5 + number, order_id=order_id)
        await refund(
            shop, name, "processed", 8, order_id=order_id, refund_id=f"r{name}", made=7 + number
        )


@pytest.mark.parametrize("order", list(permutations("ace")), ids="".join)
@pytest.mark.parametrize("our_payment", ["only an answer names it", "has no name", "elsewhere"])
async def test_a_joined_order_never_takes_the_warning_with_it(
    shop: Shop, order: tuple[str, ...], our_payment: str
) -> None:
    """One order has two kept payments. The first one was made on our link, and no row of this
    purchase tells about it. The payments of the two other orders all went back."""
    case_id, action_id = await shop.case_with_link()
    shop.links.pay(shop.payment_id("link"))
    if our_payment == "has no name":
        (link,) = shop.links.links.values()
        link["payments"] = []
    await shop.reconcile(case_id, action_id, 4)
    if our_payment == "elsewhere":
        # Its event named an order that we did not know (T-137).
        await shop.webhook("link", "captured", 4.5, order_id=link_order(shop))
        assert (await root_of(shop, "link")).id != (await root_of(shop, "a")).id
    await shop.webhook("b", "captured", 5)
    await order_paid_twice_and_returned(shop, "cd", second_order(shop))
    await order_paid_twice_and_returned(shop, "ef", third_order(shop))
    await one_round(shop, 10)
    assert await ledger(shop) == TWICE
    for number, name in enumerate(order):
        await learn_shop_number(shop, name, 11 + number)
        await settle(shop, 11.2 + number)
        await settle(shop, 11.4 + number)
        assert await ledger(shop) == TWICE, name
    assert len({(await root_of(shop, name)).id for name in "abcdef"}) == 1
    assert await one_round(shop, 20) == 0
    assert await told(shop, case_id) == [FOUND]
    if our_payment != "has no name":
        assert await named(shop, case_id) == both("link", "b")
    # The other payment goes back: nothing is open any more, and one payment is left.
    await refund(shop, "b", "processed", 30, made=30, refund_id="rb")
    await one_round(shop, 31)
    assert "possible_double_payment" not in await ledger(shop)


async def test_a_payment_known_only_from_our_link_outlives_two_stored_ones(shop: Shop) -> None:
    """Both named payments are stored and kept when the answer names a third one. After they went
    back nothing but the name would tell about it."""
    case_id, action_id = await shop.case_with_link()
    await shop.webhook("b", "captured", 4)
    await shop.webhook("c", "captured", 4.2)
    shop.links.pay(shop.payment_id("link"))
    await shop.reconcile(case_id, action_id, 5)
    await refund(shop, "c", "processed", 6, refund_id="rc", made=5.5)
    await one_round(shop, 7)
    assert await ledger(shop) == TWICE
    assert await named(shop, case_id) == both("b", "link")


# --- Whose refund it is, after a join. ----------------------------------------------------------


@pytest.mark.parametrize("first", ["our order", "the other order"])
@pytest.mark.parametrize("refunded", ["before the join", "after the join"])
async def test_a_refund_of_our_link_payment_leaves_the_recovered_total_in_any_order_of_joins(
    shop: Shop, first: str, refunded: str
) -> None:
    case_id = await paid_twice(shop, second=False)
    await shop.webhook("c", "captured", 5, order_id=second_order(shop))
    await one_round(shop, 6)
    assert await ledger(shop) == RECOVERED

    async def give_back(kind: str, minute: float) -> None:
        await refund(
            shop, "link", kind, minute, order_id=link_order(shop), refund_id="rl", made=6.5
        )

    if refunded == "before the join":
        await give_back("processed", 7)
    for number, name in enumerate("ac" if first == "our order" else "ca"):
        await learn_shop_number(shop, name, 11 + number)
        await settle(shop, 11.2 + number)
        await settle(shop, 11.4 + number)
    await one_round(shop, 15)
    if refunded == "after the join":
        assert await ledger(shop) == TWICE
        await give_back("processed", 20)
        await one_round(shop, 21)
    assert await ledger(shop) == {}
    await no_difference(shop, 60)
    assert await one_round(shop, 61) == 0
    # The refund failed after all. Both payments are with the shop again.
    await give_back("failed", 70)
    await one_round(shop, 71)
    assert await ledger(shop) == TWICE
    await no_difference(shop, 120)
    # Now the other payment goes back. Ours is the one that is left.
    await refund(shop, "c", "processed", 130, order_id=second_order(shop), refund_id="rc", made=130)
    await one_round(shop, 131)
    assert await ledger(shop) == RECOVERED
    await no_difference(shop, 190)
    events = [name for name in await events_of(shop, case_id) if "outcome.recovery_refund" in name]
    assert events == ["outcome.recovery_refunded", "outcome.recovery_refund_failed"]


# --- Rows from before the correction. -----------------------------------------------------------


async def with_the_old_name(shop: Shop, old: Purchase) -> None:
    async with shop.sessions.begin() as session:
        await session.execute(
            update(Purchase)
            .where(Purchase.id == old.id)
            .values(
                possible_double_payment_at=old.possible_double_payment_at,
                possible_double_payment_id=old.possible_double_payment_id,
            )
        )


@pytest.mark.parametrize("case", ["none", "told between two rounds"])
async def test_an_old_name_is_corrected_although_the_history_is_complete(
    shop: Shop, case: str
) -> None:
    if case == "none":
        await shop.webhook("a", "captured", 1)
        await shop.webhook("b", "captured", 5)
    else:
        case_id = await paid_twice(shop)
    await refund(shop, "b", "processed", 6)
    old = await shop.purchase()
    await shop.webhook("c", "captured", 6.2)
    await with_the_old_name(shop, old)
    assert codes(await money_of(shop, 100), Verdict.DIFFERENCE) == {"double_payment_not_marked"}
    assert await one_round(shop, 40) == 0, "the history has nothing new to say"
    await no_difference(shop, 100)
    corrected = await shop.purchase()
    assert corrected.possible_double_payment_id == shop.payment_id("c")
    assert await ledger(shop) == TWICE
    assert await one_round(shop, 41) == 0
    assert (await shop.purchase()).version == corrected.version
    if case != "none":
        assert await told(shop, case_id) == [FOUND]


# --- A payment without a name. ------------------------------------------------------------------


async def empty_answer(shop: Shop, case_id: UUID, action_id: UUID, minute: float) -> None:
    (link,) = shop.links.links.values()
    link |= {"status": "paid", "amount_paid": link["amount"], "payments": []}
    link["order_id"] = link_order(shop)
    await shop.reconcile(case_id, action_id, minute)


@pytest.mark.parametrize("other", ["none", "kept", "returned"])
async def test_a_paid_link_without_a_name_is_one_payment(shop: Shop, other: str) -> None:
    case_id, action_id = await shop.case_with_link()
    await empty_answer(shop, case_id, action_id, 4)
    if other != "none":
        await shop.webhook("b", "captured", 5)
    if other == "returned":
        await refund(shop, "b", "processed", 6)
    expected = TWICE if other == "kept" else RECOVERED
    await one_round(shop, 7)
    assert await ledger(shop) == expected
    await shop.webhook("link", "captured", 4.5, order_id=link_order(shop))
    await one_round(shop, 9)
    assert await ledger(shop) == expected
    assert (await shop.purchase()).paid_provider_payment_id == shop.payment_id("link")
    if other == "none":
        # A later answer names it.
        shop.links.pay(shop.payment_id("link"))
        await shop.reconcile(case_id, action_id, 20)
        await one_round(shop, 21)
        assert await ledger(shop) == expected
    await no_difference(shop, 80)
    # A real second payment still warns.
    await shop.webhook("c", "captured", 90)
    await one_round(shop, 91)
    assert await ledger(shop) == TWICE
    if other != "kept":
        assert await named(shop, case_id) == both("link", "c")


async def test_a_second_payment_without_a_name_gets_it_from_its_event(shop: Shop) -> None:
    """The customer paid on the order and then on our link, and Razorpay's answer names nobody."""
    case_id, action_id = await shop.case_with_link()
    await shop.webhook("b", "captured", 3.5)
    await empty_answer(shop, case_id, action_id, 4)
    assert await ledger(shop) == TWICE
    await shop.webhook("link", "captured", 3.8, order_id=link_order(shop))
    assert await ledger(shop) == TWICE
    assert (await shop.purchase()).possible_double_payment_id == shop.payment_id("link")
    await refund(shop, "b", "processed", 6)
    assert "possible_double_payment" not in await ledger(shop)


async def test_only_a_payment_on_our_link_gives_its_name_to_the_unnamed_one(shop: Shop) -> None:
    """Neither side names an order here. That proves nothing."""
    case_id, action_id = await shop.case_with_link()
    (link,) = shop.links.links.values()
    link |= {"status": "paid", "amount_paid": link["amount"], "payments": []}
    await shop.reconcile(case_id, action_id, 4)
    await learn_shop_number(shop, "a", 7)
    await settle(shop, 8)
    await settle(shop, 9)
    await shop.webhook("c", "captured", 10, extra={"order_id": None} | shop_number(shop))
    root = await root_of(shop, "c")
    assert root.id == (await root_of(shop, "a")).id
    assert (root.paid_provider_payment_id, root.possible_double_payment_id) == (
        None,
        shop.payment_id("c"),
    )
    assert await ledger(shop) == TWICE


async def test_a_row_that_names_one_payment_twice_gets_the_third(shop: Shop) -> None:
    """Older versions took the event of the unnamed payment for a second one."""
    case_id = await paid_twice(shop, second=False)
    async with shop.sessions.begin() as session:
        await session.execute(
            update(Purchase)
            .where(Purchase.provider_reference == shop.order_id)
            .values(
                possible_double_payment_at=at(4.5),
                possible_double_payment_id=shop.payment_id("link"),
            )
        )
    assert await ledger(shop) == RECOVERED
    await shop.webhook("c", "captured", 6)
    await one_round(shop, 7)
    assert await ledger(shop) == TWICE
    assert await named(shop, case_id) == both("link", "c")
    await no_difference(shop, 60)


# --- When the shop hears of it. -----------------------------------------------------------------


async def learned_at(shop: Shop, minute: float) -> None:
    # PostgreSQL stamps changes with the real clock. These tests have their own.
    async with shop.sessions.begin() as session:
        await session.execute(
            update(Purchase)
            .where(Purchase.provider_reference == shop.order_id)
            .values(updated_at=at(minute))
        )


@pytest.mark.parametrize("late_by_days", [0, 8, 30])
async def test_the_shop_hears_of_a_payment_whose_event_arrives_late(
    ready: World, late_by_days: int
) -> None:
    """Seven days count from the moment we learned it, not from the payment."""
    shop, now = ready.shop, 60 + late_by_days * A_DAY
    await recovered_and_told(ready)
    await shop.webhook("a", "captured", 9)
    await round_and_result(ready, 10)
    await refund(shop, "a", "processed", 20, made=20)
    before = await round_and_result(ready, 21)
    await shop.webhook("c", "captured", 40)
    await learned_at(shop, now)
    await one_round(shop, now)
    await learned_at(shop, now)
    heard = [*before, ("needs_attention", "possible_double_payment")]
    assert await round_and_result(ready, now + 1) == heard
    assert await round_and_result(ready, now + 2) == heard


async def test_the_shop_hears_nothing_more_than_a_week_after_we_learned_it(ready: World) -> None:
    shop = ready.shop
    await recovered_and_told(ready)
    before = await round_and_result(ready, 10)
    await shop.webhook("a", "captured", 40)
    await one_round(shop, 41)
    await learned_at(shop, 41)
    assert await round_and_result(ready, 60 + 8 * A_DAY) == before


async def test_a_report_of_the_shop_is_measured_by_our_last_word_about_that_purchase(
    ready: World, others: list[Shop]
) -> None:
    """What we told another shop in between says nothing about this purchase."""
    other = await failed_payment_of(others[0])
    await other.intake(2)
    await other.execute(3)
    assert (await other.deliver(4)).confirmed == 1
    await other.open(5)
    await other.report("b", 6)
    await other.shop.webhook("b", "captured", 6)
    await other.settle(7)
    await recovered_and_told(ready)
    await tell(ready.shop, "cancelled", 20, purchase_number="A-1042")
    await other.result(30)
    await ready.result(31)
    assert ready.server.messages[-1]["reason"] == "purchase_ended"
    assert [item["result"] for item in other.server.messages[1:]] == ["recovered"]
