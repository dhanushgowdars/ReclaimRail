"""A question about a demo order that failed was asked too. It is not repeated in the next round.

PostgreSQL with an invented Razorpay. The worker makes a round about every second (T-176).
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import delete, select

from app.core.database import close_database, get_session_factory
from app.db.models.payment_lab import PaymentLabRun
from app.integrations.razorpay.orders import (
    RazorpayOrderPayment,
    RazorpayOrderProviderError,
)
from app.services.payment_lab_provider_verification import (
    verify_payment_lab_provider_evidence_batch,
)

NOW = datetime(2026, 12, 31, 6, tzinfo=UTC)


class Razorpay:
    def __init__(self, order_id: str, failure: Exception | None) -> None:
        self.order_id, self.failure = order_id, failure
        self.asked: list[int] = []
        self.second = 0

    async def fetch_order_payments(self, order_id: str) -> tuple[RazorpayOrderPayment, ...]:
        if order_id != self.order_id:
            return ()
        self.asked.append(self.second)
        if self.failure is not None:
            raise self.failure
        return ()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure",
    [
        None,
        RazorpayOrderProviderError("too many requests", retryable=True, status_code=429),
        RuntimeError("no connection"),
    ],
    ids=["an answer", "too many requests", "no connection"],
)
async def test_every_question_is_followed_by_a_pause(failure: Exception | None) -> None:
    sessions, order_id = get_session_factory(), f"order_Pause{uuid4().hex[:10]}"
    async with sessions.begin() as session:
        run = PaymentLabRun(
            client_request_id=uuid4(),
            mode="guided",
            provenance="razorpay_test",
            status="checkout_ready",
            amount_minor=349_900,
            currency="INR",
            payment_method="card",
            receipt=f"r{uuid4().hex[:20]}",
            provider_order_id=order_id,
            provider_order_status="created",
            provider_created_at=NOW,
            checkout_expires_at=NOW + timedelta(minutes=10),
        )
        session.add(run)
        await session.flush()
        run_id = run.id
    razorpay = Razorpay(order_id, failure)
    failures = 0
    try:
        for razorpay.second in range(60):
            result = await verify_payment_lab_provider_evidence_batch(
                sessions,
                provider=razorpay,  # type: ignore[arg-type]
                reference_time=NOW + timedelta(seconds=razorpay.second),
                batch_size=25,
            )
            failures += result.failures
        async with sessions() as session:
            stored = await session.scalar(select(PaymentLabRun).where(PaymentLabRun.id == run_id))
    finally:
        async with sessions.begin() as session:
            await session.execute(delete(PaymentLabRun).where(PaymentLabRun.id == run_id))
        await close_database()

    assert razorpay.asked == [0, 15, 30, 45]
    assert failures == (4 if failure else 0)
    assert stored is not None
    assert stored.provider_evidence_checked_at == NOW + timedelta(seconds=45)
    # A failed question says nothing about the payment.
    assert (stored.status, stored.version) == ("checkout_ready", 0)
