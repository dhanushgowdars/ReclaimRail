"""Keeps every word about a refund and works out from all of them what was really returned.

Nothing is asked of Razorpay here, and nothing follows from a refund except that our own records
say the truth again: no case, link, message or approval.
"""

from datetime import datetime
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.payment import PaymentAttempt, PaymentStateTransition
from app.db.models.payment_refund import PaymentRefundNotice
from app.db.models.webhook import WebhookEvent
from app.domain.payments import (
    PaymentLifecycleEvent,
    PaymentState,
    RefundKind,
    RefundNotice,
    RefundPicture,
    ToldTotal,
    read_refunds,
)
from app.domain.recovery.contracts import PaymentEvidenceSource
from app.integrations.razorpay.payment_events import RazorpayPaymentEntity, told_total

# Only these name a total. A payment that failed or is only held has none.
_SETTLED = frozenset({PaymentState.CAPTURED, PaymentState.REFUNDED})


def _told(
    source: str, total_minor: int, state: str, *, event_created_at: datetime, heard_at: datetime
) -> ToldTotal:
    """A signed event has the time of what happened. An answer of the API carries the time at which
    the payment began, so only our own clock says when it was so."""
    asked = source == PaymentEvidenceSource.PROVIDER_PAYMENT_API
    return ToldTotal(
        at=heard_at if asked else event_created_at,
        total_minor=total_minor,
        called_refunded=state == PaymentState.REFUNDED.value,
        is_an_answer=asked,
    )


async def _earlier_totals(session: AsyncSession, attempt: PaymentAttempt) -> list[ToldTotal]:
    transition = PaymentStateTransition
    rows = await session.execute(
        select(
            transition.evidence_source,
            transition.event_created_at,
            transition.processed_at,
            WebhookEvent.payload["payload"]["payment"]["entity"],
        )
        .join(WebhookEvent, WebhookEvent.id == transition.webhook_event_id)
        .where(
            transition.payment_attempt_id == attempt.id,
            transition.incoming_state.in_([state.value for state in _SETTLED]),
        )
    )
    found = []
    for source, event_created_at, heard_at, entity in rows.tuples():
        payment = RazorpayPaymentEntity.model_validate(entity)
        total = told_total(payment)
        if total is not None:
            found.append(
                _told(
                    source,
                    total,
                    payment.status,
                    event_created_at=event_created_at,
                    heard_at=heard_at,
                )
            )
    return found


async def _earlier_notices(session: AsyncSession, attempt: PaymentAttempt) -> list[RefundNotice]:
    rows = await session.scalars(
        select(PaymentRefundNotice).where(PaymentRefundNotice.payment_attempt_id == attempt.id)
    )
    return [
        RefundNotice(
            refund_id=row.refund_id,
            kind=RefundKind(row.kind),
            amount_minor=row.amount_minor,
            currency=row.currency,
            refund_created_at=row.refund_created_at,
            happened_at=row.happened_at,
            contradicts_itself=row.contradicts_itself,
        )
        for row in rows
    ]


async def hear_refunds(
    session: AsyncSession,
    attempt: PaymentAttempt,
    event: PaymentLifecycleEvent,
    *,
    heard_at: datetime,
    evidence_source: PaymentEvidenceSource,
) -> RefundPicture | None:
    """Store the refund that the event names, and read all that is known about this payment.

    The caller holds the lock of the payment and has checked that the event belongs to it. None:
    nobody ever spoke of a refund, or the event says nothing about money that came.
    """
    if event.state not in _SETTLED:
        return None
    if (
        event.refund is None
        and not event.amount_refunded_minor
        and not attempt.amount_refunded_minor
        and attempt.refund_changed_at is None
    ):
        return None
    totals = await _earlier_totals(session, attempt)
    if event.amount_refunded_minor is not None:
        totals.append(
            _told(
                evidence_source,
                event.amount_refunded_minor,
                event.state.value,
                event_created_at=event.event_created_at,
                heard_at=heard_at,
            )
        )
    notices = await _earlier_notices(session, attempt)
    if event.refund is not None:
        notices.append(event.refund)
        session.add(
            PaymentRefundNotice(
                id=uuid4(),
                payment_attempt_id=attempt.id,
                webhook_event_id=event.webhook_event_id,
                provider=event.provider,
                refund_id=event.refund.refund_id,
                kind=event.refund.kind.value,
                amount_minor=event.refund.amount_minor,
                currency=event.refund.currency,
                contradicts_itself=event.refund.contradicts_itself,
                refund_created_at=event.refund.refund_created_at,
                happened_at=event.refund.happened_at,
                received_at=heard_at,
            )
        )
    return read_refunds(
        amount_minor=attempt.amount_minor,
        currency=attempt.currency,
        totals=totals,
        notices=notices,
    )
