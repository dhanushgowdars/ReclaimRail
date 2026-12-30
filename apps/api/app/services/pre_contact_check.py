"""One fresh look at Razorpay before any message about a payment leaves.

The first message, the reminder, the message to a shop and every opening of an address on the
original order use it. Razorpay is asked about our link or the order to pay, and about every
order we know of, while no database lock is held. The caller then locks the purchase, reads
its own facts again and compares: a message leaves only when nothing moved and the answer is
still fresh. Silence, a missing payment or an unknown state never count as "not paid".

It can only see orders we know: those with a payment try and those the shop registered. A
customer who pays on an order nobody told us about stays invisible, so the result says how much
was visible and never "the customer has not paid".
"""

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Final
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.order_registration import OrderRegistrationStatus
from app.db.models.payment import PaymentAttempt
from app.db.models.recovery import RecoveryAction
from app.domain.recovery import RecoveryActionType
from app.integrations.razorpay.orders import (
    RazorpayOrderPaymentStatus,
    RazorpayOrderProvider,
    RazorpayOrderProviderError,
    RazorpayOrderStatus,
)
from app.integrations.razorpay.payment_links import (
    RazorpayPaymentLinkProvider,
    RazorpayPaymentLinkProviderError,
    RazorpayPaymentLinkStatus,
)
from app.services.order_registration_facts import load_registered_orders

Clock = Callable[[], datetime]

# Asking may take this long, and a message must leave within this time after the question.
EVIDENCE_MAX_AGE: Final = timedelta(seconds=10)
# Waits before the first message is tried again. The last one repeats until the link ends.
POSTPONEMENTS: Final = tuple(timedelta(minutes=minutes) for minutes in (5, 10, 20, 40, 60))
# Registering an order makes it known. It never proves that a shop registered all of them, so
# the claim stays the same.
VISIBILITY: Final = "known_orders_only"


class PreContactProblem(StrEnum):
    LINK_NOT_ACTIVE = "link_not_active"
    # Razorpay does not say that the link ends when we allowed it to end at the latest.
    LINK_DEADLINE_NOT_CONFIRMED = "link_deadline_not_confirmed"
    PAYMENT_BEING_CHECKED = "payment_being_checked"
    RAZORPAY_UNAVAILABLE = "razorpay_unavailable"
    ANSWER_INCOMPLETE = "answer_incomplete"
    # Only for an opening: Razorpay knows a failed try that we have not judged yet.
    ATTEMPT_NOT_JUDGED = "attempt_not_judged"
    ANSWER_TOO_OLD = "answer_too_old"
    FACTS_CHANGED = "facts_changed"


@dataclass(frozen=True, slots=True)
class PreContactProviders:
    # None where no link is involved.
    links: RazorpayPaymentLinkProvider | None
    orders: RazorpayOrderProvider


@dataclass(frozen=True, slots=True)
class OrderToPay:
    """The original order that a customer is about to pay, as the shop reported it."""

    order_id: str
    amount_minor: int
    currency: str


@dataclass(frozen=True, slots=True)
class KnownFacts:
    """What we had stored when the question was asked. Equal means that nothing moved."""

    purchase_id: UUID
    link_id: str | None
    link_expires_at: datetime | None
    # Every known order, with the payments we have seen on it and their states.
    orders: Mapping[str, tuple[tuple[str, str], ...]]
    # Payments without an order. Asking about orders can never show what became of them.
    without_order: tuple[str, ...] = ()
    to_pay: OrderToPay | None = None


@dataclass(frozen=True, slots=True)
class FreshAnswer:
    known: KnownFacts
    asked_at: datetime
    problem: PreContactProblem | None = None


async def load_known_facts(
    session: AsyncSession,
    *,
    purchase_id: UUID,
    recovery_case_id: UUID,
    link_id: str | None = None,
    to_pay: OrderToPay | None = None,
) -> KnownFacts:
    """Read the orders and payments of the purchase, and our own link if there is one."""
    link = (
        await session.scalar(
            select(RecoveryAction).where(
                RecoveryAction.recovery_case_id == recovery_case_id,
                RecoveryAction.action_type == RecoveryActionType.CREATE_PAYMENT_LINK.value,
                RecoveryAction.provider_action_id == link_id,
            ),
        )
        if link_id is not None
        else None
    )
    rows = await session.execute(
        select(
            PaymentAttempt.provider_order_id,
            PaymentAttempt.provider_payment_id,
            PaymentAttempt.current_state,
        )
        .where(PaymentAttempt.purchase_id == purchase_id)
        .order_by(PaymentAttempt.provider_payment_id),
    )
    orders: dict[str, list[tuple[str, str]]] = {}
    without_order: list[str] = []
    if link is not None and link.provider_order_id is not None:
        orders[link.provider_order_id] = []
    if to_pay is not None:
        orders[to_pay.order_id] = []
    # Orders the shop reported are asked about too, even before anybody tried to pay on them.
    for reported in await load_registered_orders(session, purchase_id=purchase_id):
        if reported.status == OrderRegistrationStatus.VERIFIED.value:
            orders[reported.provider_order_id] = []
    for order_id, payment_id, state in rows.tuples():
        if order_id is None:
            without_order.append(payment_id)
        else:
            orders.setdefault(order_id, []).append((payment_id, state))
    return KnownFacts(
        purchase_id=purchase_id,
        link_id=link_id,
        link_expires_at=link.provider_action_expires_at if link is not None else None,
        orders={order_id: tuple(payments) for order_id, payments in sorted(orders.items())},
        without_order=tuple(without_order),
        to_pay=to_pay,
    )


async def _ask_about_order(
    provider: RazorpayOrderProvider, to_pay: OrderToPay
) -> PreContactProblem | None:
    order = await provider.fetch_order(to_pay.order_id)
    if order.status is RazorpayOrderStatus.PAID or order.amount_paid_minor > 0:
        return PreContactProblem.PAYMENT_BEING_CHECKED
    if (order.order_id, order.amount_minor, order.currency) != (
        to_pay.order_id,
        to_pay.amount_minor,
        to_pay.currency,
    ) or order.amount_due_minor != to_pay.amount_minor:
        return PreContactProblem.ANSWER_INCOMPLETE
    return None


async def _ask_about_link(
    provider: RazorpayPaymentLinkProvider | None, link_id: str, *, must_end_by: datetime | None
) -> PreContactProblem | None:
    if provider is None:
        raise ValueError("A link can only be checked with its provider")
    link = await provider.fetch_payment_link(link_id)
    if link.payment_link_id != link_id:
        return PreContactProblem.ANSWER_INCOMPLETE
    if link.status in {RazorpayPaymentLinkStatus.EXPIRED, RazorpayPaymentLinkStatus.CANCELLED}:
        return PreContactProblem.LINK_NOT_ACTIVE
    if link.status is not RazorpayPaymentLinkStatus.CREATED:
        return PreContactProblem.PAYMENT_BEING_CHECKED
    if not link.ends_by(must_end_by):
        return PreContactProblem.LINK_DEADLINE_NOT_CONFIRMED
    return None


async def _ask(providers: PreContactProviders, known: KnownFacts) -> PreContactProblem | None:
    no_deadline = None
    if known.link_id is not None:
        problem = await _ask_about_link(
            providers.links, known.link_id, must_end_by=known.link_expires_at
        )
        if problem is PreContactProblem.LINK_DEADLINE_NOT_CONFIRMED:
            # Said last: it must never hide a payment that has to be checked.
            no_deadline = problem
        elif problem is not None:
            return problem
    if known.to_pay is not None:
        problem = await _ask_about_order(providers.orders, known.to_pay)
        if problem is not None:
            return problem
    answers = await asyncio.gather(
        *(providers.orders.fetch_order_payments(order_id) for order_id in known.orders)
    )
    incomplete = bool(known.without_order) or not known.orders
    unjudged = False
    for expected, payments in zip(known.orders.values(), answers, strict=True):
        # A payment that is not failed stops us, even when the rest of the answer is odd.
        if any(payment.status is not RazorpayOrderPaymentStatus.FAILED for payment in payments):
            return PreContactProblem.PAYMENT_BEING_CHECKED
        names = {name for name, _ in expected}
        answered = {item.payment_id for item in payments}
        incomplete |= not names <= answered
        unjudged |= not answered <= names
    if incomplete:
        return PreContactProblem.ANSWER_INCOMPLETE
    # The waiting time after a failure starts only when we know the failure (DEC-192).
    if unjudged and known.to_pay is not None:
        return PreContactProblem.ATTEMPT_NOT_JUDGED
    return no_deadline


async def ask_razorpay(
    providers: PreContactProviders, known: KnownFacts, *, clock: Clock
) -> FreshAnswer:
    """Ask about the link or the order to pay, and every known order. Hold no database lock."""
    asked_at = clock()
    try:
        async with asyncio.timeout(EVIDENCE_MAX_AGE.total_seconds()):
            problem = await _ask(providers, known)
    except (TimeoutError, RazorpayPaymentLinkProviderError, RazorpayOrderProviderError):
        problem = PreContactProblem.RAZORPAY_UNAVAILABLE
    return FreshAnswer(known, asked_at, problem)


def judge_answer(
    answer: FreshAnswer, known_now: KnownFacts, *, now: datetime
) -> PreContactProblem | None:
    """What stops the message. Call it under lock, with the stored facts read again."""
    if answer.problem is not None:
        return answer.problem
    if answer.known != known_now:
        return PreContactProblem.FACTS_CHANGED
    if known_now.link_expires_at is not None and now >= known_now.link_expires_at:
        # Razorpay can be late in ending it. Nobody is sent to a link that is over for us.
        return PreContactProblem.LINK_NOT_ACTIVE
    if not timedelta(0) <= now - answer.asked_at <= EVIDENCE_MAX_AGE:
        return PreContactProblem.ANSWER_TOO_OLD
    return None


# The link will not become a good one by waiting.
LINK_IS_NO_USE: Final = frozenset(
    {PreContactProblem.LINK_NOT_ACTIVE, PreContactProblem.LINK_DEADLINE_NOT_CONFIRMED}
)


def next_try(known: KnownFacts, *, times_before: int, now: datetime) -> datetime | None:
    """When to look again, or None when the link will be over by then."""
    at = now + POSTPONEMENTS[min(times_before, len(POSTPONEMENTS) - 1)]
    if known.link_expires_at is not None and at >= known.link_expires_at:
        return None
    return at
