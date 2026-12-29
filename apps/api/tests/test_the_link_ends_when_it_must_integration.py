"""A payment link is over when we said so, and Razorpay must confirm that itself.

A link without that promise could be paid for ever: long after its reminder, its approval and its
case. All answers of Razorpay are written by us. Nothing here says how the real one behaves.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, cast
from uuid import UUID

import pytest
from sqlalchemy import select, update

from app.db.models.payment import PaymentAttempt
from app.db.models.purchase import Purchase
from app.db.models.recovery import RecoveryAction, RecoveryAuditEvent, RecoveryCase
from app.db.models.recovery_outcome import RecoveryOutcome
from app.domain.recovery import RecoveryChannel
from app.integrations.razorpay.payment_links import (
    RazorpayPaymentLink,
    RazorpayPaymentLinkProviderError,
)
from app.services.contact_permission_service import record_shop_permission
from app.services.link_withdrawal import DEADLINE_EVENT
from app.services.purchase_service import (
    AFTER_DEADLINE_REASON,
    NO_DEADLINE_REASON,
    lock_purchase_for_attempt,
)
from app.services.recovery_action_batch import run_recovery_action_batch
from app.services.recovery_compensation_batch import run_recovery_compensation_batch
from app.services.recovery_outcome_batch import run_recovery_outcome_batch
from tests.test_a_payment_learns_its_shop_integration import number, second_order
from tests.test_purchase_recovery_integration import FakePaymentLinks, Shop, at, run_intake, shop
from tests.test_recovery_reminder_integration import (
    MORNING,
    Razorpay,
    disputes_the_payment,
    payment,
    razorpay,
    state,
)

__all__ = ["razorpay", "shop"]

# The link is asked for at minute 2 and lives for the 24 hours of the setting.
END = 2 + 24 * 60
HOUR = 60 * 60


@dataclass
class OtherDeadline(FakePaymentLinks):
    """Razorpay's own answer about the end of a link, whatever was asked for."""

    says: Callable[[int], object] = lambda asked: asked
    cannot_cancel: bool = False
    refused_with: int = 503

    def _view(self, link: dict[str, Any]) -> RazorpayPaymentLink:
        return super()._view(link | {"expire_by": self.says(link["expire_by"])})

    async def cancel_payment_link(self, payment_link_id: str) -> RazorpayPaymentLink:
        if self.cannot_cancel:
            self.calls.append("cancel")
            raise RazorpayPaymentLinkProviderError(
                "not cancelled",
                retryable=self.refused_with >= 500,
                status_code=self.refused_with,
            )
        return await super().cancel_payment_link(payment_link_id)


NO_PROMISE = [
    pytest.param(lambda asked: None, id="says nothing"),
    pytest.param(lambda asked: 0, id="says zero"),
    pytest.param(lambda asked: asked + 1, id="one second later"),
    pytest.param(lambda asked: asked + 30 * 24 * HOUR, id="a month later"),
]


async def failed_payment(razorpay: Razorpay, links: OtherDeadline) -> UUID:  # noqa: F811
    razorpay.shop.links = links
    return await razorpay.link_is_ready()


async def withdraw(razorpay: Razorpay, minute: float) -> None:  # noqa: F811
    await run_recovery_compensation_batch(
        razorpay.shop.sessions,
        provider=razorpay.shop.links.provider,
        reference_time=at(minute),
        batch_size=100,
    )


async def look(razorpay: Razorpay, minute: float) -> None:  # noqa: F811
    result = await run_recovery_outcome_batch(
        razorpay.shop.sessions,
        provider=razorpay.shop.links.provider,
        reference_time=at(minute),
        batch_size=100,
    )
    assert result.ledger_error is None


async def link_action(shop: Shop, case_id: UUID) -> RecoveryAction:  # noqa: F811
    async with shop.sessions() as session:
        return (
            await session.scalars(
                select(RecoveryAction).where(
                    RecoveryAction.recovery_case_id == case_id,
                    RecoveryAction.action_type == "create_payment_link",
                )
            )
        ).one()


async def told(shop: Shop, case_id: UUID, event_type: str) -> list[dict[str, Any]]:  # noqa: F811
    async with shop.sessions() as session:
        return list(
            await session.scalars(
                select(RecoveryAuditEvent.event_data)
                .where(
                    RecoveryAuditEvent.recovery_case_id == case_id,
                    RecoveryAuditEvent.event_type == event_type,
                )
                .order_by(RecoveryAuditEvent.sequence_number)
            )
        )


async def outcomes(shop: Shop, case_id: UUID) -> list[tuple[str, int]]:  # noqa: F811
    async with shop.sessions() as session:
        rows = await session.scalars(
            select(RecoveryOutcome).where(RecoveryOutcome.recovery_case_id == case_id)
        )
        return [(row.status, row.gross_recovered_minor) for row in rows]


@pytest.mark.asyncio
@pytest.mark.parametrize("says", NO_PROMISE)
async def test_a_link_without_a_confirmed_end_is_taken_back_before_anyone_hears_of_it(
    razorpay: Razorpay,  # noqa: F811
    says: Callable[[int], object],
) -> None:
    case_id = await failed_payment(razorpay, OtherDeadline(says=says))
    case = await razorpay.shop.case(case_id)
    assert (case.link_withdrawal_reason, case.closed_at) == (NO_DEADLINE_REASON, None)
    # What Razorpay said, and not what we had asked for.
    promised = (await link_action(razorpay.shop, case_id)).provider_action_expires_at
    assert promised is None or promised > at(END)
    (note,) = await told(razorpay.shop, case_id, DEADLINE_EVENT)
    assert note["must_end_by"] == at(END).isoformat()
    assert note["razorpay_says"] == (promised.isoformat() if promised else None)

    assert (await razorpay.messages(3)).discovered == 0
    await withdraw(razorpay, 4)

    case = await razorpay.shop.case(case_id)
    assert (case.status, case.close_reason) == ("cancelled", NO_DEADLINE_REASON)
    (link,) = razorpay.shop.links.links.values()
    assert link["status"] == "cancelled"
    await razorpay.messages(MORNING)
    assert (razorpay.sent, razorpay.shop.links.calls.count("create")) == ([], 1)


@pytest.mark.asyncio
async def test_an_end_that_cannot_be_confirmed_stays_visible_and_opens_no_second_way(
    razorpay: Razorpay,  # noqa: F811
) -> None:
    links = OtherDeadline(says=lambda asked: None, cannot_cancel=True)
    case_id = await failed_payment(razorpay, links)
    for minute in (4, 5, 8, 19, END + 1):
        await withdraw(razorpay, minute)
        case = await razorpay.shop.case(case_id)
        assert (case.closed_at, case.link_withdrawal_reason) == (None, NO_DEADLINE_REASON)
    assert await told(razorpay.shop, case_id, "action.payment_link.cancellation_failed")

    await razorpay.shop.webhook("b", "failed", 20)
    opened = await razorpay.shop.open_case("b", 21)
    assert opened.recovery_case is not None and opened.recovery_case.id == case_id
    await run_intake(razorpay.shop, 22)
    await run_recovery_action_batch(
        razorpay.shop.sessions, provider=links.provider, reference_time=at(22)
    )
    await razorpay.messages(23)
    assert (razorpay.sent, links.calls.count("create")) == ([], 1)

    links.cannot_cancel = False
    await withdraw(razorpay, END + 62)
    assert (await razorpay.shop.case(case_id)).close_reason == NO_DEADLINE_REASON


@pytest.mark.asyncio
async def test_a_link_found_after_a_lost_answer_needs_the_same_promise(
    razorpay: Razorpay,  # noqa: F811
) -> None:
    links = OtherDeadline(says=lambda asked: None, lose_next_create_answer=True)
    case_id = await failed_payment(razorpay, links)
    await run_recovery_action_batch(
        razorpay.shop.sessions, provider=links.provider, reference_time=at(10)
    )
    assert (await razorpay.shop.case(case_id)).link_withdrawal_reason == NO_DEADLINE_REASON
    await razorpay.messages(11)
    await withdraw(razorpay, 12)
    assert (await razorpay.shop.case(case_id)).status == "cancelled"
    assert (razorpay.sent, links.calls.count("create")) == ([], 1)


@pytest.mark.asyncio
async def test_a_shorter_end_is_kept_as_razorpay_says_it(
    razorpay: Razorpay,  # noqa: F811
) -> None:
    case_id = await failed_payment(razorpay, OtherDeadline(says=lambda asked: asked - HOUR))
    assert (await link_action(razorpay.shop, case_id)).provider_action_expires_at == at(END - 60)
    await razorpay.messages(3)
    assert len(razorpay.sent) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("says", NO_PROMISE)
async def test_a_promise_that_is_gone_stops_the_message(
    razorpay: Razorpay,  # noqa: F811
    says: Callable[[int], object],
) -> None:
    """The link was fine when it was made. The question just before the message notices."""
    links = OtherDeadline()
    case_id = await failed_payment(razorpay, links)
    links.says = says
    await razorpay.messages(3)
    case = await razorpay.shop.case(case_id)
    assert (razorpay.sent, case.status) == ([], "escalated")
    (note,) = await told(razorpay.shop, case_id, "action.recovery_message.not_sent")
    assert note["reason"] == "link_deadline_not_confirmed"

    # The person keeps the case. Its link is over all the same.
    await look(razorpay, 5)
    await withdraw(razorpay, 6)
    await look(razorpay, 7)
    case = await razorpay.shop.case(case_id)
    assert (case.status, case.active_payment_link_id) == ("escalated", None)
    (link,) = links.links.values()
    assert link["status"] == "cancelled"


@pytest.mark.asyncio
async def test_a_missing_end_never_hides_a_payment(
    razorpay: Razorpay,  # noqa: F811
) -> None:
    """Money comes first: the payment is checked, and the message waits for that."""
    links = OtherDeadline()
    case_id = await failed_payment(razorpay, links)
    links.says = lambda asked: None
    razorpay.payments = (payment("b", "captured", razorpay.shop.order_id),)
    assert (await razorpay.messages(3)).postponed == 1
    (note,) = await told(razorpay.shop, case_id, "action.recovery_message.postponed")
    assert (note["reason"], razorpay.sent) == ("payment_being_checked", [])


@pytest.mark.asyncio
@pytest.mark.parametrize("says", NO_PROMISE)
async def test_a_promise_that_is_gone_stops_the_reminder(
    razorpay: Razorpay,  # noqa: F811
    says: Callable[[int], object],
) -> None:
    links = OtherDeadline()
    razorpay.shop.links = links
    case_id = await razorpay.first_message()
    links.says = says
    await razorpay.reminders(MORNING)
    assert await state(razorpay.shop, case_id) == ("skipped", "link_not_active")
    assert len(razorpay.sent) == 1


# --- The customer says nothing. ----------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("restarts", [False, True])
async def test_silence_ends_with_the_link_and_nothing_is_earned(
    razorpay: Razorpay,  # noqa: F811
    restarts: bool,
) -> None:
    """One message, one reminder, one end. With restarts nothing ran for hours around the end."""
    case_id = await razorpay.first_message()
    await razorpay.reminders(MORNING)
    ends = (await link_action(razorpay.shop, case_id)).provider_action_expires_at
    assert ends == at(END)
    if not restarts:
        await look(razorpay, END - 1)
        await withdraw(razorpay, END - 1)
        assert (await razorpay.shop.case(case_id)).status == "waiting"

    (link,) = razorpay.shop.links.links.values()
    link["status"] = "expired"
    for minute in (END + 600, END + 601) if restarts else (END, END + 1, END + 600):
        await look(razorpay, minute)
        await withdraw(razorpay, minute)
        await razorpay.messages(minute)
        await razorpay.reminders(minute)

    case = await razorpay.shop.case(case_id)
    assert (case.status, case.close_reason) == (
        "cancelled",
        "payment_link_expired_without_recovery",
    )
    assert await outcomes(razorpay.shop, case_id) == [("payment_link_expired", 0)]
    assert (await razorpay.shop.purchase()).status != "paid"
    assert (await link_action(razorpay.shop, case_id)).provider_action_expires_at == ends
    assert len(razorpay.sent) == 2
    assert razorpay.shop.links.calls.count("create") == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(("minute", "over"), [(END - 0.01, False), (END, True), (END + 90, True)])
async def test_a_link_that_razorpay_keeps_open_after_its_end_is_taken_back(
    razorpay: Razorpay,  # noqa: F811
    minute: float,
    over: bool,
) -> None:
    case_id = await razorpay.first_message()
    await look(razorpay, minute)
    await withdraw(razorpay, minute)
    case = await razorpay.shop.case(case_id)
    assert case.close_reason == (AFTER_DEADLINE_REASON if over else None)
    assert ("cancel" in razorpay.shop.links.calls) is over
    assert await outcomes(razorpay.shop, case_id) == [("payment_link_pending", 0)]


@pytest.mark.asyncio
@pytest.mark.parametrize(("minute", "sent"), [(END - 0.01, 1), (END, 0), (END + 600, 0)])
async def test_the_first_message_never_leaves_after_the_end(
    razorpay: Razorpay,  # noqa: F811
    minute: float,
    sent: int,
) -> None:
    """The worker was down, and Razorpay still calls the link open."""
    case_id = await razorpay.link_is_ready()
    await razorpay.messages(minute)
    assert len(razorpay.sent) == sent
    if not sent:
        await razorpay.messages(minute + 60)
        assert (razorpay.sent, (await razorpay.shop.case(case_id)).status) == ([], "escalated")


@pytest.mark.asyncio
async def test_a_payment_from_before_the_end_that_is_told_later_counts_once(
    razorpay: Razorpay,  # noqa: F811
) -> None:
    """Existing rules decide about it. The case that closed in silence is corrected, once."""
    case_id = await razorpay.first_message()
    (link,) = razorpay.shop.links.links.values()
    link["status"] = "expired"
    await look(razorpay, END)
    assert (await razorpay.shop.case(case_id)).status == "cancelled"

    for minute in (END + 5, END + 6):
        await razorpay.shop.webhook("b", "captured", minute)
        await look(razorpay, minute)
        await withdraw(razorpay, minute)
        await razorpay.reminders(minute)

    assert (await razorpay.shop.purchase()).status == "paid"
    assert len(razorpay.sent) == 1
    assert sum(amount for _, amount in await outcomes(razorpay.shop, case_id)) == 0
    assert razorpay.shop.links.calls.count("create") == 1


@pytest.mark.asyncio
async def test_money_on_the_link_that_is_told_after_its_end_is_earned_once(
    razorpay: Razorpay,  # noqa: F811
) -> None:
    """Paid in the last minute, told after we had closed the case."""
    case_id = await razorpay.first_message()
    links = razorpay.shop.links
    (link,) = links.links.values()
    link["status"] = "expired"
    await look(razorpay, END)
    action = await link_action(razorpay.shop, case_id)
    links.pay(razorpay.shop.payment_id("link"))
    for minute in (END + 1, END + 2):
        assert await razorpay.shop.reconcile(case_id, action.id, minute) == "recovered"
        await razorpay.reminders(minute)
    assert await outcomes(razorpay.shop, case_id) == [("recovered", link["amount"])]
    purchase = await razorpay.shop.purchase()
    assert (purchase.status, purchase.paid_source) == ("paid", "recovery_link")
    assert len(razorpay.sent) == 1


# --- Found by the independent read. -------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("status_code", [400, 503])
async def test_a_link_that_cannot_be_taken_back_reaches_a_person_and_is_asked_about_slowly(
    razorpay: Razorpay,  # noqa: F811
    status_code: int,
) -> None:
    """It never ends by itself. Three quick tries, then a person sees it, and one try an hour."""
    links = OtherDeadline(says=lambda asked: None, cannot_cancel=True, refused_with=status_code)
    case_id = await failed_payment(razorpay, links)
    links.calls.clear()
    for minute in range(3, 3 + 12 * 60):
        await withdraw(razorpay, minute)
    case = await razorpay.shop.case(case_id)
    assert (case.status, case.link_withdrawal_reason) == ("escalated", NO_DEADLINE_REASON)
    assert case.closed_at is None and case.active_payment_link_id is not None
    assert 12 <= links.calls.count("cancel") <= 16

    links.cannot_cancel = False
    await withdraw(razorpay, 14 * 60)
    await look(razorpay, 14 * 60 + 1)
    case = await razorpay.shop.case(case_id)
    assert (case.status, case.close_reason) == ("cancelled", NO_DEADLINE_REASON)


@pytest.mark.asyncio
async def test_a_dispute_stays_with_the_person_when_the_link_is_taken_back(
    razorpay: Razorpay,  # noqa: F811
) -> None:
    links = OtherDeadline()
    razorpay.shop.links = links
    case_id = await razorpay.first_message()
    await disputes_the_payment(razorpay, case_id)
    async with razorpay.shop.sessions.begin() as session:
        await session.execute(
            update(RecoveryCase).where(RecoveryCase.id == case_id).values(updated_at=at(90))
        )
    await run_intake(razorpay.shop, 110)
    assert (await razorpay.shop.case(case_id)).status == "escalated"

    links.says = lambda asked: None
    for minute in (111, 112, 113, 114):
        await look(razorpay, minute)
        await withdraw(razorpay, minute)
    case = await razorpay.shop.case(case_id)
    assert (case.status, case.closed_at, case.active_payment_link_id) == ("escalated", None, None)
    assert links.calls.count("cancel") == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("without_end", ["older", "newer"])
async def test_joined_orders_get_no_second_way_beside_a_link_without_an_end(
    razorpay: Razorpay,  # noqa: F811
    without_end: str,
) -> None:
    """Two orders turn out to be one purchase while the link of one cannot be taken back."""
    mine = razorpay.shop
    links = OtherDeadline(says=lambda asked: None, cannot_cancel=True)
    mine.links = links
    second = second_order(mine)
    orders = {"a": mine.order_id, "b": second}
    first, other = ("a", "b") if without_end == "older" else ("b", "a")
    await mine.webhook("a", "failed", 0, order_id=mine.order_id)
    await mine.webhook("b", "failed", 0.5, order_id=second)
    async with mine.sessions.begin() as session:
        for order_id in orders.values():
            purchase_id = await session.scalar(
                select(Purchase.id).where(Purchase.provider_reference == order_id)
            )
            assert purchase_id is not None
            await record_shop_permission(
                session,
                order_purchase_id=purchase_id,
                account_id=mine.account_id,
                order_id=order_id,
                channels=(RecoveryChannel.SMS,),
                recorded_at=at(1),
            )
    await run_intake(mine, 2)
    cases = {}
    async with mine.sessions() as session:
        for name in "ab":
            cases[name] = await session.scalar(
                select(RecoveryCase.id)
                .join(PaymentAttempt, PaymentAttempt.id == RecoveryCase.payment_attempt_id)
                .where(PaymentAttempt.provider_payment_id == mine.payment_id(name))
            )
    assert None not in cases.values()
    # Only one of the two has asked for its link when the orders are joined.
    action = await link_action(mine, cast(UUID, cases[first]))
    await mine.send_link(action.id, 3)
    links.says = lambda asked: asked
    reference = number(mine)
    async with mine.sessions.begin() as session:
        await session.execute(
            update(PaymentAttempt)
            .where(PaymentAttempt.provider_payment_id.in_([mine.payment_id(name) for name in "ab"]))
            .values(merchant_reference=reference)
        )
    for name in "ab":
        async with mine.sessions.begin() as session:
            attempt = await session.scalar(
                select(PaymentAttempt).where(
                    PaymentAttempt.provider_payment_id == mine.payment_id(name)
                )
            )
            assert attempt is not None
            await lock_purchase_for_attempt(session, attempt, observed_at=at(6))
    await withdraw(razorpay, 7)
    for minute in (8, 25, 45, 90):
        async with mine.sessions.begin() as session:
            await session.execute(
                update(RecoveryCase)
                .where(RecoveryCase.id.in_(list(cases.values())))
                .values(updated_at=at(minute - 5))
            )
        await run_intake(mine, minute)
        await run_recovery_action_batch(
            mine.sessions, provider=links.provider, reference_time=at(minute)
        )
        await razorpay.messages(minute + 1)

    kept = await mine.case(cast(UUID, cases[first]))
    stopped = await mine.case(cast(UUID, cases[other]))
    assert stopped.purchase_id == kept.purchase_id
    assert kept.link_withdrawal_reason == NO_DEADLINE_REASON
    assert stopped.active_payment_link_id is None
    assert (len(links.links), razorpay.sent) == (1, [])
