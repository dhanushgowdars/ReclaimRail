"""A customer says "money was debited" about a payment that was returned (T-190).

The real services against PostgreSQL with a simulated Razorpay. Before this the message was called
confirmed and nobody was asked to look.
"""

import pytest
from sqlalchemy import select, text

from app.db.models.payment_truth import PaymentTruthSnapshotRecord
from app.services.customer_message_service import CustomerMessageView, list_customer_messages
from app.services.recovery_limits import load_purchase_recovery_limits
from tests import test_message_assist_integration as assist
from tests.test_customer_message_integration import resolve, say
from tests.test_purchase_recovery_integration import AMOUNT, Shop, at, shop
from tests.test_refund_finality_integration import link_order, paid_twice, refund

__all__ = ["shop"]
DEBITED = "Money was debited from my account"
RETURNED = ("money_returned",)


async def seen(shop: Shop, minute: float = 60) -> CustomerMessageView:  # noqa: F811
    async with shop.sessions() as session:
        (view,) = await list_customer_messages(
            session, account_id=shop.account_id, viewed_at=at(minute), open_only=False
        )
    return view


async def waits(shop: Shop, minute: float) -> bool:  # noqa: F811
    async with shop.sessions() as session:
        purchase = await shop.purchase()
        limits = await load_purchase_recovery_limits(
            session, purchase_id=purchase.id, account_id=shop.account_id
        )
    return limits.customer_message_open


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kinds", "amount", "reason"),
    [
        (("processed",), AMOUNT, "the_payment_was_returned"),
        (("processed",), 100, "some_money_was_returned"),
        (("created",), AMOUNT, "a_refund_is_not_clear"),
        # Razorpay contradicts itself.
        (("failed", "processed"), AMOUNT, "a_refund_is_not_clear"),
    ],
)
async def test_a_person_is_asked_when_the_money_went_back(
    shop: Shop,  # noqa: F811
    kinds: tuple[str, ...],
    amount: int,
    reason: str,
) -> None:
    await shop.webhook("a", "captured", 5)
    for minute, kind in enumerate(kinds, start=7):
        await refund(shop, "a", kind, minute, amount=amount)
    async with shop.sessions() as session:
        truths = list(await session.scalars(select(PaymentTruthSnapshotRecord.version)))
    stored = await say(shop, DEBITED, 10)
    assert stored.review_reasons == RETURNED

    view = await seen(shop)
    (claim,) = view.claims
    assert (claim.verdict, claim.reason) == ("supported", reason)
    assert view.needs_person and view.contact == "waits" and await waits(shop, 11)
    assert view.explanation.detected[0].confirmed
    assert "refund" in view.explanation.next_step
    assert view.explanation.acknowledgement == (
        "Thank you for your message. A person at the shop will read it."
    )
    # Only the message changed: no truth and no amount of the payment.
    attempt = await shop.attempt("a")
    assert attempt.amount_refunded_minor == (amount if kinds == ("processed",) else 0)
    async with shop.sessions() as session:
        assert list(await session.scalars(select(PaymentTruthSnapshotRecord.version))) == truths

    await resolve(shop, stored.message_id, 12)
    assert not await waits(shop, 13)


@pytest.mark.asyncio
async def test_a_refund_that_failed_left_the_money_with_the_shop(shop: Shop) -> None:  # noqa: F811
    await shop.webhook("a", "captured", 5)
    await refund(shop, "a", "processed", 7)
    await refund(shop, "a", "failed", 8)
    assert (await say(shop, DEBITED, 10)).review_reasons == ()
    assert (await seen(shop)).claims[0].reason == "a_payment_succeeded"


@pytest.mark.asyncio
async def test_a_refund_after_the_message_is_told_and_opens_no_old_message(
    shop: Shop,  # noqa: F811
) -> None:
    """What was decided stays. The list compares with the records of now, as with every claim."""
    await shop.webhook("a", "captured", 5)
    assert (await say(shop, DEBITED, 6)).review_reasons == ()
    await refund(shop, "a", "processed", 7)
    view = await seen(shop)
    assert view.claims[0].reason == "the_payment_was_returned"
    assert not view.needs_person and view.review_reasons == ()


# --- Found by the review. -----------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("told_again", [5, 8])
@pytest.mark.parametrize(
    ("amount", "reason"),
    [
        (AMOUNT, "the_payment_was_returned"),
        (100, "some_money_was_returned"),
        (None, "a_payment_succeeded"),
    ],
)
async def test_the_refund_of_a_payment_on_our_link_counts(
    shop: Shop,  # noqa: F811
    told_again: float,
    amount: int | None,
    reason: str,
) -> None:
    """It belongs to an order of its own. The first payment then only says "recovered"."""
    await paid_twice(shop, second=False)
    if told_again < 6:
        await shop.webhook("a", "failed", told_again)
    if amount is not None:
        await refund(
            shop, "link", "processed", 6, amount=amount, told=amount, order_id=link_order(shop)
        )
    if told_again > 6:
        await shop.webhook("a", "failed", told_again)
    stored = await say(shop, DEBITED, 10)
    assert stored.review_reasons == (RETURNED if amount is not None else ())
    assert (await seen(shop)).claims[0].reason == reason


@pytest.mark.asyncio
async def test_a_recovery_payment_that_we_do_not_have_is_not_known(shop: Shop) -> None:  # noqa: F811
    await paid_twice(shop, second=False)
    await shop.webhook("a", "failed", 5)
    async with shop.sessions.begin() as session:
        await session.execute(
            text("UPDATE purchases SET paid_provider_payment_id = :new WHERE id = :id"),
            {"new": f"{shop.payment_id('link')}x", "id": (await shop.purchase()).id},
        )
    assert (await say(shop, DEBITED, 10)).review_reasons == RETURNED
    assert (await seen(shop)).claims[0].reason == "a_refund_is_not_clear"


@pytest.mark.asyncio
@pytest.mark.parametrize("amount", [AMOUNT, 100, None])
async def test_the_refund_of_a_second_payment_on_our_link_counts_beside_a_kept_one(
    shop: Shop,  # noqa: F811
    amount: int | None,
) -> None:
    """The original order was paid first and is kept. The link is an order of its own."""
    case_id, action_id = await shop.case_with_link()
    await shop.webhook("a", "captured", 3.5)
    shop.links.pay(shop.payment_id("link"))
    await shop.reconcile(case_id, action_id, 4)
    await shop.webhook("link", "captured", 4.5, order_id=link_order(shop))
    assert (await shop.purchase()).possible_double_payment_id == shop.payment_id("link")
    if amount is not None:
        await refund(
            shop, "link", "processed", 6, amount=amount, told=amount, order_id=link_order(shop)
        )
    for minute, words in enumerate((DEBITED, f"I paid {shop.payment_id('a')}"), start=10):
        stored = await say(shop, words, minute)
        assert ("money_returned" in stored.review_reasons) is (amount is not None)


@pytest.mark.asyncio
async def test_an_old_row_that_only_says_refunded_was_returned_in_full(shop: Shop) -> None:  # noqa: F811
    await shop.webhook("a", "captured", 5)
    await shop.webhook("a", "refunded", 6)
    async with shop.sessions.begin() as session:
        await session.execute(
            text(
                "UPDATE payment_attempts SET amount_refunded_minor = 0, refund_said_minor = NULL, "
                "refund_said_at = NULL, refund_changed_at = NULL WHERE provider_payment_id = :id"
            ),
            {"id": shop.payment_id("a")},
        )
    assert (await say(shop, DEBITED, 10)).review_reasons == RETURNED
    assert (await seen(shop)).claims[0].reason == "the_payment_was_returned"


@pytest.mark.asyncio
async def test_nobody_is_told_to_announce_a_refund_that_failed_later(shop: Shop) -> None:  # noqa: F811
    await shop.webhook("a", "captured", 5)
    await refund(shop, "a", "processed", 7)
    await say(shop, DEBITED, 10)
    await refund(shop, "a", "failed", 12)
    view = await seen(shop)
    assert view.needs_person and view.claims[0].reason == "a_payment_succeeded"
    assert all("When the message was read" in item for item in view.explanation.why_a_person)
    assert view.explanation.next_step.startswith("Check at Razorpay whether and how much")


@pytest.mark.asyncio
async def test_a_refund_while_a_model_reads_is_not_called_its_finding(shop: Shop) -> None:  # noqa: F811
    await shop.webhook("a", "captured", 1)
    outside = assist.assisting(assist.FakeProvider(assist.quoting(("money_debited", DEBITED))))
    await assist.choose(shop, outside, assist.AIMode.ASSIST)
    message_id = (await assist.say(shop, DEBITED, 3, ai=True)).message_id
    assert (await assist.stored(shop, message_id)).review_reasons == []
    await refund(shop, "a", "processed", 3.5)
    await assist.work(shop, outside, 4)
    stored = await assist.stored(shop, message_id)
    assert (stored.review_reasons, stored.ai_review_reasons) == ([*RETURNED], [])
    # Like every word about money it waits for a person, without a clock.
    assert (stored.pause_state, stored.pause_due_at) == ("waiting", None)
    assert not any("Only the model" in item for item in (await seen(shop)).explanation.why_a_person)
