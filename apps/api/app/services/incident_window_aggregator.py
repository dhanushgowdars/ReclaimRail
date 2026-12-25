"""Reads the first answer about every payment in the time that the detector looks at."""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Final

from sqlalchemy import exists, func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.db.models.payment import PaymentAttempt, PaymentStateTransition
from app.db.models.webhook import WebhookEvent
from app.domain.incidents.cohorts import PaymentOutcome, WindowPlan
from app.services.recovery_incident_context import bank_of_event, simulated_event

DEFAULT_WINDOW_SIZE: Final = timedelta(minutes=5)
DEFAULT_BASELINE_WINDOW_COUNT: Final = 12

SUPPORTED_PAYMENT_OUTCOMES: Final = (
    "failed",
    "authorized",
    "captured",
)

EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)


def _validate_window_configuration(
    window_size: timedelta,
    baseline_window_count: int,
) -> int:
    window_seconds = window_size.total_seconds()

    if window_seconds <= 0:
        raise ValueError("Window size must be positive")

    if not window_seconds.is_integer():
        raise ValueError("Window size must use whole seconds")

    if baseline_window_count < 1:
        raise ValueError("Baseline window count must be positive")

    return int(window_seconds)


def resolve_latest_closed_window_end(
    reference_time: datetime,
    window_size: timedelta = DEFAULT_WINDOW_SIZE,
) -> datetime:
    if reference_time.tzinfo is None or reference_time.utcoffset() is None:
        raise ValueError("Reference time must be timezone-aware")

    window_seconds = _validate_window_configuration(
        window_size,
        baseline_window_count=1,
    )

    reference_utc = reference_time.astimezone(UTC)
    elapsed_seconds = int(
        (reference_utc - EPOCH).total_seconds(),
    )
    closed_boundary_seconds = (elapsed_seconds // window_seconds) * window_seconds

    return EPOCH + timedelta(
        seconds=closed_boundary_seconds,
    )


def plan_windows(
    reference_time: datetime,
    *,
    window_size: timedelta = DEFAULT_WINDOW_SIZE,
    baseline_window_count: int = DEFAULT_BASELINE_WINDOW_COUNT,
) -> WindowPlan:
    _validate_window_configuration(window_size, baseline_window_count)
    return WindowPlan(
        end=resolve_latest_closed_window_end(reference_time, window_size),
        size=window_size,
        baseline_count=baseline_window_count,
    )


async def load_payment_outcomes(
    session: AsyncSession,
    *,
    payment_methods: Sequence[str],
    currency: str,
    plan: WindowPlan,
) -> list[PaymentOutcome]:
    """The first answer counts. A success that comes hours later does not rewrite the past."""
    seen, earlier = PaymentStateTransition, aliased(PaymentStateTransition)
    method = func.lower(func.btrim(func.coalesce(PaymentAttempt.method, "unknown")))
    rows = await session.execute(
        select(
            seen.event_created_at,
            PaymentAttempt.amount_minor,
            seen.incoming_state,
            func.coalesce(PaymentAttempt.purchase_id, PaymentAttempt.id),
            method,
            bank_of_event(),
            PaymentAttempt.account_id,
            simulated_event(),
            PaymentAttempt.error_code,
            PaymentAttempt.error_reason,
        )
        .join(PaymentAttempt, PaymentAttempt.id == seen.payment_attempt_id)
        .join(WebhookEvent, WebhookEvent.id == seen.webhook_event_id)
        .where(
            seen.event_created_at >= plan.start,
            seen.event_created_at < plan.end,
            seen.incoming_state.in_(SUPPORTED_PAYMENT_OUTCOMES),
            func.upper(PaymentAttempt.currency) == currency.strip().upper(),
            method.in_([item.strip().casefold() for item in payment_methods]),
            ~exists().where(
                earlier.payment_attempt_id == seen.payment_attempt_id,
                earlier.incoming_state.in_(SUPPORTED_PAYMENT_OUTCOMES),
                tuple_(earlier.event_created_at, earlier.processed_at, earlier.id)
                < tuple_(seen.event_created_at, seen.processed_at, seen.id),
            ),
        )
        .order_by(seen.event_created_at, seen.payment_attempt_id),
    )
    return [
        PaymentOutcome(
            occurred_at=moment,
            amount_minor=amount,
            failed=state == "failed",
            purchase=str(purchase),
            method=name,
            bank=bank,
            shop=shop,
            simulated=simulated,
            error_code=code,
            error_reason=reason,
        )
        for (
            moment,
            amount,
            state,
            purchase,
            name,
            bank,
            shop,
            simulated,
            code,
            reason,
        ) in rows.tuples()
    ]
