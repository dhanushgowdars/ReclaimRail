import sys
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from app.domain.incidents import IncidentDetectorPolicy
from app.domain.incidents.lifecycle import LifecyclePolicy
from app.services.incident_detection_batch import (
    IncidentDetectionBatchResult,
)
from app.workers import incident_detection_worker
from app.workers.incident_detection_worker import (
    parse_run_once,
    run_incident_detection_worker,
)

REFERENCE_TIME = datetime(
    2026,
    8,
    24,
    12,
    0,
    tzinfo=UTC,
)


def create_settings() -> SimpleNamespace:
    return SimpleNamespace(
        incident_payment_methods=(
            "upi",
            "card",
        ),
        incident_currency="INR",
        incident_window_minutes=5,
        incident_baseline_window_count=12,
        incident_poll_interval_seconds=60.0,
        incident_settle_seconds=60,
        incident_good_windows_to_resume=3,
        incident_minimum_failed_purchases=4,
        outage_resume_first_step_cases=2,
        outage_resume_largest_step_cases=50,
        outage_resume_step_minutes=15,
        payment_diagnosis_model="off",
    )


def create_batch_result() -> IncidentDetectionBatchResult:
    return IncidentDetectionBatchResult(
        detector_run_id=uuid4(),
        reference_time=REFERENCE_TIME,
        currency="INR",
        successful_results=(),
        failures=(),
    )


def test_parse_run_once_defaults_to_continuous(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        sys,
        "argv",
        ["incident_detection_worker"],
    )

    assert parse_run_once() is False


def test_parse_run_once_accepts_once_flag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "incident_detection_worker",
            "--once",
        ],
    )

    assert parse_run_once() is True


@pytest.mark.asyncio
@pytest.mark.parametrize("deletion", [3, RuntimeError("deletion failed")])
async def test_run_once_executes_batch_and_closes_database(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    deletion: int | Exception,
) -> None:
    forget = AsyncMock(side_effect=[deletion])
    monkeypatch.setattr(incident_detection_worker, "forget_expired_message_texts", forget)
    in_the_shadow = AsyncMock()
    monkeypatch.setattr(incident_detection_worker, "run_intelligence", in_the_shadow)
    caplog.set_level("INFO")
    settings = create_settings()
    session_factory = MagicMock()

    run_batch = AsyncMock(
        return_value=create_batch_result(),
    )
    close_database = AsyncMock()

    monkeypatch.setattr(
        incident_detection_worker,
        "get_settings",
        MagicMock(return_value=settings),
    )
    monkeypatch.setattr(
        incident_detection_worker,
        "get_session_factory",
        MagicMock(return_value=session_factory),
    )
    monkeypatch.setattr(
        incident_detection_worker,
        "run_incident_detection_batch",
        run_batch,
    )
    monkeypatch.setattr(
        incident_detection_worker,
        "close_database",
        close_database,
    )
    monkeypatch.setattr(
        incident_detection_worker,
        "utc_now",
        MagicMock(return_value=REFERENCE_TIME),
    )

    await run_incident_detection_worker(
        run_once=True,
    )

    in_the_shadow.assert_awaited_once()
    run_batch.assert_awaited_once_with(
        session_factory,
        payment_methods=("upi", "card"),
        currency="INR",
        reference_time=REFERENCE_TIME,
        window_size=incident_detection_worker.timedelta(
            minutes=5,
        ),
        baseline_window_count=12,
        settle=timedelta(seconds=60),
        policy=IncidentDetectorPolicy(minimum_failed_purchases=4),
        lifecycle_policy=LifecyclePolicy(
            good_windows_to_resume=3,
            first_step=2,
            largest_step=50,
            step_every=timedelta(minutes=15),
        ),
    )
    close_database.assert_awaited_once_with()
    # Old message texts are deleted at each pass. A problem there never stops the detection.
    forget.assert_awaited_once_with(session_factory, now=REFERENCE_TIME)
    expected = "Deleted the text of 3" if deletion == 3 else "Could not delete old customer message"
    assert expected in caplog.text


@pytest.mark.asyncio
async def test_run_once_closes_database_after_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = create_settings()
    session_factory = MagicMock()

    run_batch = AsyncMock(
        side_effect=RuntimeError(
            "database unavailable",
        ),
    )
    close_database = AsyncMock()

    monkeypatch.setattr(
        incident_detection_worker,
        "get_settings",
        MagicMock(return_value=settings),
    )
    monkeypatch.setattr(
        incident_detection_worker,
        "get_session_factory",
        MagicMock(return_value=session_factory),
    )
    monkeypatch.setattr(
        incident_detection_worker,
        "run_incident_detection_batch",
        run_batch,
    )
    monkeypatch.setattr(
        incident_detection_worker,
        "close_database",
        close_database,
    )
    monkeypatch.setattr(
        incident_detection_worker,
        "utc_now",
        MagicMock(return_value=REFERENCE_TIME),
    )

    with pytest.raises(
        RuntimeError,
        match="database unavailable",
    ):
        await run_incident_detection_worker(
            run_once=True,
        )

    close_database.assert_awaited_once_with()


@pytest.mark.asyncio
async def test_a_fault_in_the_shadow_stops_neither_the_detection_nor_the_other_steps(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    sweep = SimpleNamespace(run=AsyncMock(side_effect=RuntimeError("first")))
    reads = AsyncMock(side_effect=ConnectionError("second"))
    compare = AsyncMock(return_value={"outages_both": 1})
    monkeypatch.setattr(incident_detection_worker, "reconcile_downtimes", reads)
    monkeypatch.setattr(incident_detection_worker, "count_outages", compare)
    heartbeat = SimpleNamespace(record_failure=AsyncMock())
    caplog.set_level("INFO")

    await incident_detection_worker.run_intelligence(
        MagicMock(),
        MagicMock(),
        sweep,  # type: ignore[arg-type]
        heartbeat,  # type: ignore[arg-type]
    )

    assert reads.await_count == compare.await_count == 1
    heartbeat.record_failure.assert_awaited_once()
    assert isinstance(heartbeat.record_failure.await_args.args[0], RuntimeError)
    assert "outages_both" in caplog.text
