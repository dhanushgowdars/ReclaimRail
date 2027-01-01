"""Bring the next Razorpay check of a purchase forward, and see whether one is on its way."""

import asyncio
from collections.abc import Awaitable
from datetime import datetime, timedelta
from typing import Final, TypeVar
from uuid import UUID

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.payment import PaymentAttempt
from app.db.models.payment_truth import PaymentTruthReconciliationState
from app.integrations.razorpay.orders import (
    RazorpayOrderProviderError,
    RazorpayProviderFailureKind,
)
from app.services.order_registration_facts import check_registered_orders_soon

Answer = TypeVar("Answer")

# The end of one question. The limit of the client counts for each step and for each piece of the
# answer that arrives, so a slow answer could take any time.
ANSWER_WITHIN: Final = timedelta(seconds=20)

# How long nobody else asks about a payment whose question has no answer yet. A check asks twice at
# most, and each question ends after ANSWER_WITHIN. After a crash the payment is asked about again
# when this time is over.
QUESTION_STAYS_OPEN: Final = timedelta(minutes=1)


async def answer_in_time(question: Awaitable[Answer]) -> Answer:
    """The answer of Razorpay. After ANSWER_WITHIN it counts as "Razorpay did not answer"."""
    try:
        async with asyncio.timeout(ANSWER_WITHIN.total_seconds()):
            return await question
    except TimeoutError as error:
        raise RazorpayOrderProviderError(
            "Razorpay took too long to answer",
            retryable=True,
            kind=RazorpayProviderFailureKind.READ_TIMEOUT,
        ) from error


def question_is_open(state: PaymentTruthReconciliationState, *, now: datetime) -> bool:
    """Whether a worker asks Razorpay about this payment right now.

    ``last_attempt_at`` is stored before the question. The answer, or its absence, brings the time
    of the last success or failure up to it.
    """
    asked = state.last_attempt_at
    return (
        asked is not None
        and asked > now - QUESTION_STAYS_OPEN
        and all(
            ended is None or ended < asked
            for ended in (state.last_success_at, state.last_failure_at)
        )
    )


async def razorpay_is_being_asked(
    session: AsyncSession, *, payment_attempt_id: UUID, now: datetime
) -> bool:
    """The same for a payment whose lock the caller holds. Its answer may end the recovery."""
    state = await session.get(
        PaymentTruthReconciliationState, payment_attempt_id, populate_existing=True
    )
    return state is not None and question_is_open(state, now=now)


async def check_purchase_payments_now(
    session: AsyncSession,
    *,
    purchase_id: UUID,
    now: datetime,
    at_most_every: timedelta | None = None,
) -> None:
    """Ask about every payment of the purchase at the next turn.

    A pause after errors is kept, so this cannot be used to call Razorpay too often.
    With `at_most_every`, a payment that was asked about within that time keeps its own turn.
    A reported order is never asked about before its normal gap is over.
    """
    control = PaymentTruthReconciliationState
    await session.execute(
        update(control)
        .where(
            control.payment_attempt_id.in_(
                select(PaymentAttempt.id).where(PaymentAttempt.purchase_id == purchase_id),
            ),
            # Razorpay was silent, or its answer could not be stored.
            control.consecutive_failures == 0,
            control.attempt_count == 0,
            or_(
                control.blocked_reason.is_(None),
                control.blocked_reason.in_(("checks_complete", "undecided_after_checks")),
            ),
            *(
                [
                    or_(
                        control.last_attempt_at.is_(None),
                        control.last_attempt_at <= now - at_most_every,
                    )
                ]
                if at_most_every is not None
                else []
            ),
        )
        .values(next_retry_at=now, exhausted_at=None, blocked_reason=None)
        .execution_options(synchronize_session=False),
    )
    await check_registered_orders_soon(session, purchase_id=purchase_id, now=now)
