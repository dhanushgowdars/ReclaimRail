"""Bring the next Razorpay check of a purchase forward when something depends on it."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.payment import PaymentAttempt
from app.db.models.payment_truth import PaymentTruthReconciliationState
from app.services.order_registration_facts import check_registered_orders_soon


async def check_purchase_payments_now(
    session: AsyncSession, *, purchase_id: UUID, now: datetime
) -> None:
    """Ask about every payment of the purchase at the next turn.

    A pause after errors is kept, so this cannot be used to call Razorpay too often.
    """
    control = PaymentTruthReconciliationState
    await session.execute(
        update(control)
        .where(
            control.payment_attempt_id.in_(
                select(PaymentAttempt.id).where(PaymentAttempt.purchase_id == purchase_id),
            ),
            control.consecutive_failures == 0,
            or_(
                control.blocked_reason.is_(None),
                control.blocked_reason.in_(("checks_complete", "undecided_after_checks")),
            ),
        )
        .values(next_retry_at=now, exhausted_at=None, blocked_reason=None)
        .execution_options(synchronize_session=False),
    )
    await check_registered_orders_soon(session, purchase_id=purchase_id, now=now)
