import asyncio
import sys
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID

import pytest

from app.integrations.razorpay.payment_links import (
    RazorpayPaymentLinkProvider,
)
from app.services.recovery_outcome_batch import (
    RecoveryOutcomeBatchResult,
)
from app.workers import recovery_outcome_worker
from app.workers.recovery_outcome_worker import (
    LEDGER_PAUSE,
    LONGEST_PAUSE,
    parse_run_once,
    pause_between_links,
    run_recovery_outcome_worker,
)

NOW = datetime(
    2026,
    8,
    25,
    19,
    30,
    tzinfo=UTC,
)


@pytest.fixture(autouse=True)
def nothing_beside(monkeypatch: pytest.MonkeyPatch) -> None:
    """The jobs for endings and notices have their own tests, with a database."""

    async def run(self: object) -> dict[str, int]:
        return {}

    monkeypatch.setattr("app.services.shop_side_jobs.ShopSideJobs.run", run)


def create_settings() -> SimpleNamespace:
    return SimpleNamespace(
        recovery_outcome_batch_size=25,
        recovery_outcome_poll_interval_seconds=30.0,
    )


def create_batch_result(
    *,
    discovered_action_ids: tuple[UUID, ...] = (),
) -> RecoveryOutcomeBatchResult:
    return RecoveryOutcomeBatchResult(
        discovered_action_ids=discovered_action_ids,
        reconciliation_results=(),
        failures=(),
        skipped_action_ids=(),
    )


def test_parse_run_once_defaults_to_continuous(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        sys,
        "argv",
        ["recovery_outcome_worker"],
    )

    assert parse_run_once() is False


def test_parse_run_once_accepts_once_flag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "recovery_outcome_worker",
            "--once",
        ],
    )

    assert parse_run_once() is True


@pytest.mark.asyncio
async def test_run_once_executes_batch_and_closes_database(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = create_settings()
    provider = MagicMock(
        spec=RazorpayPaymentLinkProvider,
    )
    session_factory = MagicMock(
        name="session_factory",
    )
    run_batch = AsyncMock(
        return_value=create_batch_result(),
    )
    close_database = AsyncMock()

    monkeypatch.setattr(
        recovery_outcome_worker,
        "get_settings",
        MagicMock(
            return_value=settings,
        ),
    )
    monkeypatch.setattr(
        recovery_outcome_worker,
        "create_razorpay_payment_link_provider",
        MagicMock(
            return_value=provider,
        ),
    )
    monkeypatch.setattr(
        recovery_outcome_worker,
        "get_session_factory",
        MagicMock(
            return_value=session_factory,
        ),
    )
    monkeypatch.setattr(
        recovery_outcome_worker,
        "run_recovery_outcome_batch",
        run_batch,
    )
    monkeypatch.setattr(
        recovery_outcome_worker,
        "close_database",
        close_database,
    )
    monkeypatch.setattr(
        recovery_outcome_worker,
        "utc_now",
        MagicMock(
            return_value=NOW,
        ),
    )

    await run_recovery_outcome_worker(
        run_once=True,
    )

    run_batch.assert_awaited_once_with(
        session_factory,
        provider=provider,
        reference_time=NOW,
        batch_size=25,
    )
    close_database.assert_awaited_once_with()


@pytest.mark.asyncio
async def test_run_once_closes_database_after_batch_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = MagicMock(
        spec=RazorpayPaymentLinkProvider,
    )
    close_database = AsyncMock()

    monkeypatch.setattr(
        recovery_outcome_worker,
        "get_settings",
        MagicMock(
            return_value=create_settings(),
        ),
    )
    monkeypatch.setattr(
        recovery_outcome_worker,
        "create_razorpay_payment_link_provider",
        MagicMock(
            return_value=provider,
        ),
    )
    monkeypatch.setattr(
        recovery_outcome_worker,
        "get_session_factory",
        MagicMock(
            return_value=MagicMock(),
        ),
    )
    monkeypatch.setattr(
        recovery_outcome_worker,
        "run_recovery_outcome_batch",
        AsyncMock(
            side_effect=RuntimeError(
                "database unavailable",
            ),
        ),
    )
    monkeypatch.setattr(
        recovery_outcome_worker,
        "close_database",
        close_database,
    )

    with pytest.raises(
        RuntimeError,
        match="database unavailable",
    ):
        await run_recovery_outcome_worker(
            run_once=True,
        )

    close_database.assert_awaited_once_with()


@pytest.mark.asyncio
async def test_missing_credentials_fail_before_database_initialization(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    get_session_factory = MagicMock()
    close_database = AsyncMock()

    monkeypatch.setattr(
        recovery_outcome_worker,
        "get_settings",
        MagicMock(
            return_value=create_settings(),
        ),
    )
    monkeypatch.setattr(
        recovery_outcome_worker,
        "create_razorpay_payment_link_provider",
        MagicMock(
            return_value=None,
        ),
    )
    monkeypatch.setattr(
        recovery_outcome_worker,
        "get_session_factory",
        get_session_factory,
    )
    monkeypatch.setattr(
        recovery_outcome_worker,
        "close_database",
        close_database,
    )

    with pytest.raises(
        RuntimeError,
        match="Key ID and Key Secret",
    ):
        await run_recovery_outcome_worker(
            run_once=True,
        )

    get_session_factory.assert_not_called()
    close_database.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "discovered_action_ids",
    [
        (),
        (UUID("97000000-0000-0000-0000-000000000001"),),
    ],
)
async def test_continuous_batch_sleeps_and_closes_on_cancellation(
    monkeypatch: pytest.MonkeyPatch,
    discovered_action_ids: tuple[UUID, ...],
) -> None:
    provider = MagicMock(
        spec=RazorpayPaymentLinkProvider,
    )
    close_database = AsyncMock()
    sleep = AsyncMock(
        side_effect=asyncio.CancelledError(),
    )

    monkeypatch.setattr(
        recovery_outcome_worker,
        "get_settings",
        MagicMock(
            return_value=create_settings(),
        ),
    )
    monkeypatch.setattr(
        recovery_outcome_worker,
        "create_razorpay_payment_link_provider",
        MagicMock(
            return_value=provider,
        ),
    )
    monkeypatch.setattr(
        recovery_outcome_worker,
        "get_session_factory",
        MagicMock(
            return_value=MagicMock(),
        ),
    )
    monkeypatch.setattr(
        recovery_outcome_worker,
        "run_recovery_outcome_batch",
        AsyncMock(
            return_value=create_batch_result(
                discovered_action_ids=discovered_action_ids,
            ),
        ),
    )
    monkeypatch.setattr(recovery_outcome_worker, "last_link_check", AsyncMock(return_value=None))
    monkeypatch.setattr(
        recovery_outcome_worker,
        "close_database",
        close_database,
    )
    monkeypatch.setattr(
        recovery_outcome_worker.asyncio,
        "sleep",
        sleep,
    )

    with pytest.raises(
        asyncio.CancelledError,
    ):
        await run_recovery_outcome_worker(
            run_once=False,
        )

    # The ledger is looked at again soon. Links wait for their own pause.
    sleep.assert_awaited_once_with(LEDGER_PAUSE)
    close_database.assert_awaited_once_with()


def test_the_pause_follows_the_settings_and_never_goes_below_the_limit() -> None:
    assert pause_between_links(batch_size=1, configured=120.0) == 120.0
    assert pause_between_links(batch_size=5, configured=1200.0) == 240.0
    # An older file with 25 links every 30 seconds. They are never asked about together.
    assert pause_between_links(batch_size=25, configured=30.0) == 120.0


@pytest.mark.asyncio
async def test_links_follow_number_and_pause_of_the_settings_and_back_off_after_429(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AR-21. The clock is ours, so hours pass at once."""
    clock = {"now": 1_000.0}
    asked: list[tuple[float, int]] = []
    refused = {"rounds": 0}
    broken: dict[str, Exception | None] = {"ledger": None}
    last_look: dict[str, datetime | None] = {"at": None}

    async def last_link_check(_: object) -> datetime | None:
        return last_look["at"]

    settings = create_settings()
    settings.recovery_outcome_batch_size = 4
    settings.recovery_outcome_poll_interval_seconds = 480.0

    async def run_batch(*_: object, batch_size: int, **__: object) -> RecoveryOutcomeBatchResult:
        if batch_size:
            asked.append((clock["now"], batch_size))
            refused["rounds"] -= 1
        return replace(
            create_batch_result(),
            rate_limited=bool(batch_size) and refused["rounds"] >= 0,
            ledger_error=broken["ledger"],
        )

    async def sleep(seconds: float) -> None:
        clock["now"] += seconds
        if clock["now"] > until:
            raise asyncio.CancelledError

    for name, value in {
        "get_settings": lambda: settings,
        "create_razorpay_payment_link_provider": lambda _: MagicMock(),
        "get_session_factory": MagicMock(),
        "create_worker_heartbeat_reporter": lambda *_, **__: AsyncMock(),
        "run_recovery_outcome_batch": run_batch,
        "last_link_check": last_link_check,
        "utc_now": lambda: NOW,
        "monotonic": lambda: clock["now"],
        "close_database": AsyncMock(),
        "close_redis": AsyncMock(),
    }.items():
        monkeypatch.setattr(recovery_outcome_worker, name, value)
    monkeypatch.setattr(recovery_outcome_worker.asyncio, "sleep", sleep)

    async def times(rounds_refused: int, seconds: float) -> list[float]:
        nonlocal until
        asked.clear()
        refused["rounds"], start = rounds_refused, clock["now"]
        until = start + seconds
        with pytest.raises(asyncio.CancelledError):
            await run_recovery_outcome_worker()
        return [moment - start for moment, _ in asked]

    until = 0.0
    assert await times(0, 400) == [0, 120, 240, 360]
    assert {size for _, size in asked} == {1}
    # Two refusals: 240 and 480 seconds. The good round after them ends it.
    assert await times(2, 1000) == [0, 240, 720, 840, 960]
    # However often it is refused, it looks again within an hour.
    gaps = await times(100, 20 * LONGEST_PAUSE)
    assert max(later - earlier for earlier, later in zip(gaps, gaps[1:], strict=False)) == (
        LONGEST_PAUSE
    )

    # A faulty row of the ledger does not hide the refusal.
    broken["ledger"] = RuntimeError("a row")
    assert await times(2, 1000) == [0, 240, 720, 840, 960]
    # A restart goes on with the pause that was running.
    last_look["at"] = NOW - timedelta(seconds=40)
    assert await times(0, 220) == [80, 200]
