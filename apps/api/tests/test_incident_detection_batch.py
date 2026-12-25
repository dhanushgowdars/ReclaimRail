import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.incidents.cohorts import PaymentOutcome
from app.services import incident_detection_batch
from app.services.incident_detection_batch import (
    normalize_payment_methods,
    run_incident_detection_batch,
)

REFERENCE_TIME = datetime(
    2026,
    8,
    24,
    12,
    0,
    tzinfo=UTC,
)


def create_session_factory() -> tuple[
    MagicMock,
    MagicMock,
]:
    session = MagicMock(spec=AsyncSession)

    transaction_context = MagicMock()
    transaction_context.__aenter__ = AsyncMock(
        return_value=None,
    )
    transaction_context.__aexit__ = AsyncMock(
        return_value=None,
    )
    session.begin.return_value = transaction_context

    session_context = MagicMock()
    session_context.__aenter__ = AsyncMock(
        return_value=session,
    )
    session_context.__aexit__ = AsyncMock(
        return_value=None,
    )

    session_factory = MagicMock(
        return_value=session_context,
    )

    return session_factory, session


def test_normalizes_and_deduplicates_payment_methods() -> None:
    result = normalize_payment_methods(
        [
            " UPI ",
            "card",
            "upi",
            " CARD ",
            "netbanking",
        ],
    )

    assert result == (
        "upi",
        "card",
        "netbanking",
    )


def test_rejects_empty_payment_method_configuration() -> None:
    with pytest.raises(
        ValueError,
        match="At least one",
    ):
        normalize_payment_methods([])

    with pytest.raises(
        ValueError,
        match="empty values",
    ):
        normalize_payment_methods(["upi", " "])


def outcome(method: str, *, failed: bool = False) -> PaymentOutcome:
    return PaymentOutcome(
        occurred_at=REFERENCE_TIME - timedelta(minutes=1),
        amount_minor=100,
        failed=failed,
        purchase=uuid4().hex,
        method=method,
        shop="shop-a",
    )


@pytest.mark.asyncio
async def test_a_problem_with_one_group_does_not_hide_the_others(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sessions, _ = create_session_factory()
    load = AsyncMock(return_value=[outcome("upi"), outcome("card")])
    stored = MagicMock()
    persist = AsyncMock(side_effect=[RuntimeError("card history unavailable"), stored])
    monkeypatch.setattr(incident_detection_batch, "load_payment_outcomes", load)
    monkeypatch.setattr(incident_detection_batch, "load_watched_groups", AsyncMock(return_value=()))
    monkeypatch.setattr(incident_detection_batch, "persist_incident_detection", persist)
    monkeypatch.setattr(incident_detection_batch, "end_stale_incidents", AsyncMock(return_value=2))
    run_id = uuid4()

    result = await run_incident_detection_batch(
        sessions,
        payment_methods=[" UPI ", "card", "upi"],
        currency="inr",
        reference_time=REFERENCE_TIME,
        detector_run_id=run_id,
    )

    assert (result.attempted, result.succeeded, result.failed) == (2, 1, 1)
    assert (result.currency, result.detector_run_id, result.stale_ended) == ("INR", run_id, 2)
    assert load.await_args is not None
    assert load.await_args.kwargs["payment_methods"] == ("upi", "card")
    (failure,) = result.failures
    # The shop is not named, because this text goes to the log.
    assert (failure.group, failure.error_type) == ("payment_method:card", "RuntimeError")
    (good,) = result.successful_results
    assert (good.finding.key.value, good.persistence) == ("upi", stored)
    assert {call.kwargs["detector_run_id"] for call in persist.await_args_list} == {run_id}


@pytest.mark.asyncio
async def test_propagates_worker_cancellation(monkeypatch: pytest.MonkeyPatch) -> None:
    sessions, _ = create_session_factory()
    monkeypatch.setattr(
        incident_detection_batch, "load_payment_outcomes", AsyncMock(return_value=[outcome("upi")])
    )
    monkeypatch.setattr(incident_detection_batch, "load_watched_groups", AsyncMock(return_value=()))
    monkeypatch.setattr(
        incident_detection_batch,
        "persist_incident_detection",
        AsyncMock(side_effect=asyncio.CancelledError),
    )

    with pytest.raises(asyncio.CancelledError):
        await run_incident_detection_batch(
            sessions, payment_methods=["upi"], currency="INR", reference_time=REFERENCE_TIME
        )
