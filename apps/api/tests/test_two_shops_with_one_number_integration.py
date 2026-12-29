"""Two shops use the same purchase number, and Razorpay's answer names no shop (T-152).

An answer comes through our own key, so it can only concern the account of that key. Where that is
proven the answer gets this name. Where it is not, nothing is guessed: the unnamed purchase and the
named one with the same number both wait, first for a signed event and then for a person. The real
services against PostgreSQL; Razorpay is a stand-in in memory.
"""

from collections.abc import AsyncIterator
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from sqlalchemy import delete, func, select, update

from app.db.models.payment import PaymentAttempt
from app.db.models.purchase import Purchase
from app.db.models.recovery import RecoveryAuditEvent
from app.integrations.razorpay.orders import RazorpayOrderPayment
from app.services.collect_guard_service import load_guard_facts
from app.services.payment_truth_reconciliation import (
    project_provider_payment,
    reconcile_payment_truth_batch,
)
from app.services.payment_webhook_processor import PaymentWebhookDisposition
from app.services.recovery_action_batch import run_recovery_action_batch
from app.services.recovery_compensation_batch import run_recovery_compensation_batch
from app.services.recovery_limits import load_purchase_recovery_limits
from app.services.shop_identity_service import (
    WAIT_FOR_A_SIGNED_EVENT,
    UnnamedShopResult,
    look_after_unnamed_shops,
    own_account_if_not_contradicted,
)
from tests.money_check import no_difference
from tests.test_a_payment_learns_its_shop_integration import (
    allow_order,
    cases_of,
    notes,
    number,
    second_order,
)
from tests.test_disputes_reach_a_person_integration import round_at
from tests.test_purchase_recovery_integration import AMOUNT, KEY, Shop, at, shop
from tests.test_recovery_reminder_integration import Razorpay, razorpay
from tests.test_refund_finality_integration import answer_of

__all__ = ["razorpay", "shop"]
pytestmark = pytest.mark.asyncio
PROJECTED = PaymentWebhookDisposition.PROJECTED
WRONG_PIN = {"error_code": "BAD_REQUEST_ERROR", "error_reason": "incorrect_pin"}


@pytest_asyncio.fixture
async def two(shop: Shop) -> AsyncIterator[Shop]:
    """Another shop. Its order carries the number that the first shop uses as well."""
    other = Shop(
        sessions=shop.sessions,
        account_id=f"acc_two_{shop.order_id[-20:]}",
        order_id=f"order_t{shop.order_id[-20:]}",
        links=shop.links,
    )
    yield other
    await other.cleanup()


async def answer(
    shop: Shop,
    name: str,
    status: str,
    *,
    order_id: str | None = None,
    own: str | None = None,
    minute: float = 5,
) -> PaymentWebhookDisposition | None:
    """Razorpay answers a question that we asked with our key. It names no shop."""
    payment = RazorpayOrderPayment.model_validate(
        answer_of(shop, name, 0).model_dump(by_alias=True)
        | {"status": status, "order_id": order_id or shop.order_id}
        | (WRONG_PIN if status == "failed" else {})
        | notes(shop)
    )
    async with shop.sessions.begin() as session:
        done = await project_provider_payment(
            session, payment=payment, observed_at=at(minute), own_account_id=own
        )
    return done.disposition if done is not None else None


async def root(shop: Shop, order_id: str | None = None) -> Purchase:
    async with shop.sessions() as session:
        found = await session.scalar(
            select(Purchase).where(Purchase.provider_reference == (order_id or shop.order_id))
        )
        assert found is not None
        while found.joined_into_id is not None:
            found = await session.get_one(Purchase, found.joined_into_id)
        return found


async def held(shop: Shop, order_id: str | None = None) -> bool:
    purchase = await root(shop, order_id)
    async with shop.sessions() as session:
        limits = await load_purchase_recovery_limits(
            session, purchase_id=purchase.id, account_id=purchase.account_id
        )
    return limits.join_pending


async def look(shop: Shop, minute: float) -> UnnamedShopResult:
    return await look_after_unnamed_shops(shop.sessions, reference_time=at(minute))


async def settle_joins(shop: Shop, minute: float) -> None:
    await run_recovery_compensation_batch(
        shop.sessions, provider=shop.links.provider, reference_time=at(minute), batch_size=100
    )


async def recover(razorpay: Razorpay, minute: float) -> None:
    """The planner, the worker that makes links, and the one that writes to customers."""
    await round_at(razorpay.shop, minute)
    await run_recovery_action_batch(
        razorpay.shop.sessions,
        provider=razorpay.shop.links.provider,
        reference_time=at(minute + 1),
    )
    await razorpay.messages(minute + 2)


# --- The shop cannot be proven. -------------------------------------------------------------------


@pytest.mark.parametrize("status", ["failed", "captured"])
async def test_an_answer_about_another_shop_never_joins_this_one(
    razorpay: Razorpay, two: Shop, status: str
) -> None:
    shop = razorpay.shop
    await shop.webhook("a", "failed", 0, extra=notes(shop))
    assert await answer(shop, "q", status, order_id=two.order_id) is PROJECTED
    mine, unknown = await root(shop), await root(two)
    assert mine.id != unknown.id
    assert (mine.status, unknown.account_id) == ("unpaid", None)
    assert await held(shop) and await held(two)

    # The signed event of the right shop is heard, and it ends the doubt.
    assert await two.webhook("q", "captured", 6, extra=notes(shop)) is PROJECTED
    theirs = await root(two)
    assert (theirs.status, theirs.account_id) == ("paid", two.account_id)
    assert theirs.provider_reference == f"{two.account_id}:{number(shop)}"
    assert (await root(shop)).status == "unpaid"
    assert not await held(shop)

    # The first shop goes on with its own purchase.
    await allow_order(shop, shop.order_id)
    await recover(razorpay, 7)
    assert len(razorpay.sent) == shop.links.calls.count("create") == 1
    await no_difference(shop, 60)
    await no_difference(two, 60)


async def test_the_answer_can_come_first(shop: Shop, two: Shop) -> None:
    """A signed event about another order does not name the purchase that nobody named."""
    assert await answer(shop, "q", "captured", order_id=two.order_id) is PROJECTED
    assert not await held(two), "there is no other purchase with this number yet"
    await shop.webhook("a", "failed", 6, extra=notes(shop))
    assert (await root(shop)).id != (await root(two)).id
    assert (await root(two)).account_id is None
    assert await held(shop) and await held(two)
    assert await two.webhook("q", "captured", 7, extra=notes(shop)) is PROJECTED
    assert not await held(shop)
    assert [(await root(item)).status for item in (shop, two)] == ["unpaid", "paid"]


@pytest.mark.parametrize("status", ["failed", "captured"])
async def test_one_shop_gets_no_two_links_and_no_message_after_the_money(
    razorpay: Razorpay, status: str
) -> None:
    """The other side: both orders belong to one shop, and the event comes late or never."""
    shop, second = razorpay.shop, second_order(razorpay.shop)
    await shop.webhook("a", "failed", 0, extra=notes(shop))
    await answer(shop, "b", status, order_id=second)
    for order_id in (shop.order_id, second):
        await allow_order(shop, order_id)
    for minute in (7, 25, 45):
        await look(shop, minute)
        await recover(razorpay, minute)
    assert shop.links.calls == razorpay.sent == []

    # The event comes. The two purchases become one, and nothing of the answer is lost.
    assert await shop.webhook("b", status, 60, order_id=second, extra=notes(shop)) is PROJECTED
    assert await held(shop), "until the rows are moved"
    await settle_joins(shop, 61)
    assert (await root(shop)).id == (await root(shop, second)).id
    assert (await shop.attempt("a")).purchase_id == (await shop.attempt("b")).purchase_id
    assert not await held(shop)
    for minute in (62, 80, 100):
        await settle_joins(shop, minute)
        await recover(razorpay, minute)
    if status == "captured":
        assert (await root(shop)).status == "paid"
        assert shop.links.calls.count("create") == len(razorpay.sent) == 0
    else:
        assert shop.links.calls.count("create") == len(razorpay.sent) == 1
        open_cases = [item for item in await cases_of(shop) if item.status != "cancelled"]
        assert len(open_cases) == 1
    assert (await root(shop)).possible_double_payment_at is None
    await no_difference(shop, 200)


async def test_a_link_that_is_open_already_is_followed_by_no_message(razorpay: Razorpay) -> None:
    shop, second = razorpay.shop, second_order(razorpay.shop)
    await shop.webhook("a", "failed", 0, extra=notes(shop))
    await allow_order(shop, shop.order_id)
    await round_at(shop, 2)
    await run_recovery_action_batch(
        shop.sessions, provider=shop.links.provider, reference_time=at(3)
    )
    assert shop.links.calls.count("create") == 1
    await answer(shop, "b", "captured", order_id=second)
    await razorpay.messages(6)
    assert razorpay.sent == []
    await shop.webhook("b", "captured", 7, order_id=second, extra=notes(shop))
    for minute in (8, 9):
        await settle_joins(shop, minute)
    (link,) = shop.links.links.values()
    assert link["status"] == "cancelled"


async def test_a_person_gets_both_sides_when_no_event_comes(razorpay: Razorpay, two: Shop) -> None:
    shop = razorpay.shop
    await shop.webhook("a", "failed", 0, extra=notes(shop))
    await answer(shop, "q", "failed", order_id=two.order_id, minute=1)
    await allow_order(shop, shop.order_id)
    await allow_order(two, two.order_id)
    wait = WAIT_FOR_A_SIGNED_EVENT / timedelta(minutes=1)
    for minute in (7, 30, wait):
        await round_at(shop, minute)
        assert (await look(shop, minute)).given_to_person == 0
    cases = await cases_of(shop)
    assert [item.status for item in cases] == ["waiting", "waiting"]
    assert (await look(shop, wait + 10)).given_to_person == 2
    cases = await cases_of(shop)
    assert [(item.status, item.next_action_at) for item in cases] == [("escalated", None)] * 2
    async with shop.sessions() as session:
        told = await session.scalars(
            select(RecoveryAuditEvent.event_type).where(
                RecoveryAuditEvent.recovery_case_id.in_([item.id for item in cases]),
                RecoveryAuditEvent.event_type == "purchase.shop_not_proven",
            )
        )
        assert len(list(told)) == 2
    assert (await look(shop, wait + 20)).given_to_person == 0
    await recover(razorpay, wait + 30)
    assert shop.links.calls == razorpay.sent == []


async def test_the_guard_tells_another_agent_to_wait(shop: Shop, two: Shop) -> None:
    await shop.webhook("a", "failed", 0, extra=notes(shop))

    async def not_clear() -> bool:
        async with shop.sessions() as session:
            facts = await load_guard_facts(
                session,
                purchase_id=(await root(shop)).id,
                account_id=shop.account_id,
                channel=None,
                now=at(10),
                contact_key=KEY,
                original_order=None,
                approval_threshold_minor=10 * AMOUNT,
            )
            return facts.orders_not_clear

    assert not await not_clear()
    await answer(shop, "q", "captured", order_id=two.order_id)
    assert await not_clear()


# --- The shop is proven: the answer came through the key of this account. -------------------------


@pytest.mark.parametrize("status", ["failed", "captured"])
async def test_an_answer_is_named_after_the_account_of_our_key(
    razorpay: Razorpay, two: Shop, status: str
) -> None:
    shop = razorpay.shop
    await shop.webhook("a", "failed", 0, extra=notes(shop))
    own = two.account_id
    assert await answer(shop, "q", status, order_id=two.order_id, own=own) is PROJECTED
    assert (await shop.attempt("q")).account_id == own
    assert (await root(two)).provider_reference == f"{own}:{number(shop)}"
    assert not await held(shop) and not await held(two)
    assert await two.webhook("q", "captured", 6, extra=notes(shop)) is PROJECTED
    assert [(await root(item)).status for item in (shop, two)] == ["unpaid", "paid"]
    await allow_order(shop, shop.order_id)
    await recover(razorpay, 7)
    assert len(razorpay.sent) == 1


async def test_the_second_order_of_our_own_shop_joins_at_once(razorpay: Razorpay) -> None:
    shop, second = razorpay.shop, second_order(razorpay.shop)
    await shop.webhook("a", "failed", 0, extra=notes(shop))
    await answer(shop, "b", "captured", order_id=second, own=shop.account_id)
    assert (await root(shop, second)).id == (await root(shop)).id
    assert (await root(shop)).status == "paid"
    await allow_order(shop, shop.order_id)
    await recover(razorpay, 7)
    assert shop.links.calls == razorpay.sent == []


async def test_our_account_is_not_used_against_what_an_event_said(shop: Shop, two: Shop) -> None:
    """The setting says one shop, a signed event named another one for this order. Then the
    setting proves nothing, and the event stays right."""
    await two.webhook("q", "failed", 0, extra=notes(shop))
    assert await answer(shop, "r", "captured", order_id=two.order_id, own=shop.account_id)
    assert (await shop.attempt("r")).account_id == two.account_id
    assert (await root(two)).account_id == two.account_id
    # The same payment, named before by its event.
    assert await answer(shop, "q", "captured", order_id=two.order_id, own=shop.account_id)
    assert (await shop.attempt("q")).account_id == two.account_id


@pytest.mark.parametrize("status", ["failed", "captured"])
async def test_what_was_stored_without_a_name_gets_it_later(shop: Shop, status: str) -> None:
    """The setting was added after the answer. The next answer says the same and is not stored."""
    second = second_order(shop)
    await shop.webhook("a", "failed", 0, extra=notes(shop))
    await answer(shop, "b", status, order_id=second)
    assert await held(shop)
    assert await answer(shop, "b", status, order_id=second, own=shop.account_id, minute=6) is None
    assert (await shop.attempt("b")).account_id == shop.account_id
    await settle_joins(shop, 8)
    assert (await root(shop, second)).id == (await root(shop)).id
    assert (await root(shop)).status == ("paid" if status == "captured" else "unpaid")
    assert not await held(shop)
    await no_difference(shop, 60)


async def test_the_worker_gives_the_name_and_reads_the_order_with_it(shop: Shop, two: Shop) -> None:
    """The whole check of a payment. The number of the purchase stands only in the order."""
    await shop.webhook("a", "failed", 0, extra=notes(shop))
    await answer(shop, "q", "failed", order_id=two.order_id)
    async with shop.sessions.begin() as session:
        # As if the first answer had not said the number.
        await session.execute(
            update(PaymentAttempt)
            .where(PaymentAttempt.provider_payment_id == shop.payment_id("q"))
            .values(purchase_id=None, merchant_reference=None)
        )
        await session.execute(
            update(Purchase)
            .where(Purchase.provider_reference == two.order_id)
            .values(joined_into_id=None, joined_at=None)
        )
        await session.execute(
            delete(Purchase).where(Purchase.provider_reference == f":{number(shop)}")
        )
    attempt = await shop.attempt("q")
    provider = AsyncMock()
    provider.fetch_order_payments.return_value = ()
    provider.fetch_order.return_value = SimpleNamespace(
        order_id=two.order_id, notes=notes(shop)["notes"], receipt=None
    )
    done = await reconcile_payment_truth_batch(
        shop.sessions,
        provider=provider,
        reference_time=at(30),
        batch_size=10,
        payment_attempt_ids=[attempt.id],
        own_account_id=two.account_id,
    )
    assert done.provider_calls == 1
    assert (await root(two)).provider_reference == f"{two.account_id}:{number(shop)}"
    assert (await shop.attempt("q")).account_id == two.account_id
    assert not await held(shop)


async def test_a_name_that_had_to_wait_is_given_later(shop: Shop) -> None:
    """Somebody held the lock of the number when the event came. Nothing is asked again."""
    second = second_order(shop)
    await answer(shop, "b", "captured", order_id=second)
    await shop.webhook("a", "failed", 6, extra=notes(shop))
    async with shop.sessions() as other:
        await other.execute(
            select(func.pg_advisory_lock(func.hashtextextended(f"razorpay:{number(shop)}", 0)))
        )
        assert await shop.webhook("b", "captured", 7, order_id=second) is PROJECTED
        assert (await root(shop, second)).account_id is None
        assert await held(shop)
        await other.execute(select(func.pg_advisory_unlock_all()))
    assert (await look(shop, 8)).named == 1
    await settle_joins(shop, 9)
    assert (await root(shop)).status == "paid"
    assert (await root(shop)).id == (await root(shop, second)).id
    assert (await look(shop, 10)).named == 0


# --- Several orders in one purchase that nobody named. --------------------------------------------


async def test_a_whole_unnamed_purchase_moves_into_the_named_one(shop: Shop) -> None:
    """Joining stays one step deep: every order points at the purchase that is left."""
    orders = [f"order_{place}{shop.order_id[-20:]}" for place in (3, 4, 5)]
    for name, order_id in zip("cde", orders, strict=True):
        await answer(shop, name, "failed", order_id=order_id)
    assert len({(await root(shop, item)).id for item in orders}) == 1
    await shop.webhook("a", "failed", 6, extra=notes(shop))
    assert await held(shop)
    assert await shop.webhook("d", "captured", 7, order_id=orders[1]) is PROJECTED
    # An answer in between is about the same purchase and gets lost nowhere.
    await answer(shop, "f", "failed", order_id=orders[2], minute=7.5)
    await settle_joins(shop, 8)
    left = await root(shop)
    assert (left.status, left.account_id) == ("paid", shop.account_id)
    async with shop.sessions() as session:
        rows = list(
            await session.scalars(
                select(Purchase).where(Purchase.provider_reference.contains(shop.order_id[-20:]))
            )
        )
    assert {row.joined_into_id for row in rows if row.id != left.id} == {left.id}
    assert {(await shop.attempt(name)).purchase_id for name in "acdef"} == {left.id}
    await no_difference(shop, 60)

    # The number is free again for an answer that nobody can name. It is held, not joined.
    await answer(shop, "g", "failed", order_id=f"order_6{shop.order_id[-20:]}", minute=9)
    assert (await root(shop, f"order_6{shop.order_id[-20:]}")).account_id is None
    assert await held(shop)


# --- The setting names a wrong account. A signed event wins. --------------------------------------


async def test_a_signed_event_corrects_a_name_that_only_the_setting_gave(
    razorpay: Razorpay,
) -> None:
    shop, second = razorpay.shop, second_order(razorpay.shop)
    wrong = f"acc_wrong_{shop.order_id[-20:]}"
    await shop.webhook("a", "failed", 0, extra=notes(shop))
    await answer(shop, "b", "captured", order_id=second, own=wrong, minute=1)
    await answer(shop, "c", "failed", order_id=second, own=wrong, minute=1)
    assert (await root(shop, second)).account_id == wrong
    assert await shop.webhook("b", "captured", 2, order_id=second, extra=notes(shop)) is PROJECTED
    assert await held(shop), "until the rows are moved"
    await settle_joins(shop, 3)
    assert (await root(shop)).id == (await root(shop, second)).id
    assert (await root(shop)).status == "paid"
    assert {(await shop.attempt(name)).account_id for name in "abc"} == {shop.account_id}
    await allow_order(shop, shop.order_id)
    await recover(razorpay, 7)
    assert shop.links.calls == razorpay.sent == []
    await no_difference(shop, 60)


@pytest.mark.parametrize("number_known", [True, False])
async def test_an_event_about_a_new_payment_corrects_the_name_too(
    shop: Shop, number_known: bool
) -> None:
    more = notes(shop) if number_known else {}
    wrong = f"acc_wrong_{shop.order_id[-20:]}"
    payment = RazorpayOrderPayment.model_validate(
        answer_of(shop, "a", 0).model_dump(by_alias=True) | {"status": "failed"} | WRONG_PIN | more
    )
    async with shop.sessions.begin() as session:
        await project_provider_payment(
            session, payment=payment, observed_at=at(1), own_account_id=wrong
        )
    assert (await root(shop)).account_id == wrong
    assert await shop.webhook("b", "captured", 2, extra=more) is PROJECTED
    assert ((await root(shop)).account_id, (await root(shop)).status) == (shop.account_id, "paid")
    assert (await shop.attempt("a")).account_id == shop.account_id


async def test_an_event_never_corrects_what_another_event_said(shop: Shop, two: Shop) -> None:
    await answer(shop, "q", "failed", order_id=two.order_id, own=two.account_id, minute=1)
    await two.webhook("q", "failed", 2)
    stranger = Shop(sessions=shop.sessions, account_id=shop.account_id, order_id=two.order_id)
    event = await stranger.webhook("r", "captured", 3)
    assert event is PaymentWebhookDisposition.FAILED
    assert ((await root(two)).account_id, (await root(two)).status) == (two.account_id, "unpaid")


async def test_a_setting_that_an_event_contradicts_names_nothing_more(
    shop: Shop, two: Shop
) -> None:
    async def usable(account_id: str | None) -> str | None:
        return await own_account_if_not_contradicted(shop.sessions, account_id)

    await shop.webhook("a", "failed", 0)
    assert await usable(two.account_id) == two.account_id, "an event alone says nothing"
    assert await usable(None) is None
    # Our key can read the payment, so it is the key of this shop.
    await answer(shop, "a", "failed", minute=1)
    assert await usable(two.account_id) is None
    assert await usable(shop.account_id) == shop.account_id
