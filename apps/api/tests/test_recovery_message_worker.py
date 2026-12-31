import sys
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID

import pytest

from app.domain.recovery import ContactHoursPolicy
from app.services.original_order_address import AddressLookResult
from app.services.recovery_message_batch import (
    RecoveryMessageBatchFailure,
    RecoveryMessageBatchResult,
)
from app.services.recovery_reminder_service import RecoveryReminderBatchResult
from app.workers import recovery_message_worker

HOURS = ContactHoursPolicy()


def build_settings() -> SimpleNamespace:
    return SimpleNamespace(
        original_order_recovery_enabled=False,
        original_order_reads_per_address=30,
        original_order_read_pause_seconds=3,
        original_order_confirmation_wait_minutes=60,
        original_order_intent_pauses_minutes=(1,),
        original_order_result_pauses_minutes=(1,),
        recovery_action_batch_size=25,
        recovery_action_claim_timeout_seconds=120,
        recovery_action_max_attempts=3,
        recovery_action_poll_interval_seconds=2.0,
        recovery_reminder_enabled=True,
        contact_hours=HOURS,
        contact_fingerprint_key=None,
        customer_message_ai_mode="off",
        customer_message_pause_hours=24,
    )


@pytest.fixture(autouse=True)
def reminders(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    for name in (
        "create_razorpay_payment_link_provider",
        "create_razorpay_order_provider",
        "create_resend_recovery_email_provider",
    ):
        monkeypatch.setattr(recovery_message_worker, name, MagicMock())
    run = AsyncMock(return_value=RecoveryReminderBatchResult())
    monkeypatch.setattr(recovery_message_worker, "run_recovery_reminder_batch", run)
    monkeypatch.setattr(
        recovery_message_worker,
        "look_after_addresses",
        AsyncMock(return_value=AddressLookResult()),
    )
    monkeypatch.setattr(
        recovery_message_worker, "hand_over_abandoned_readings", AsyncMock(return_value=0)
    )
    return run


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["off", "shadow", "assist"])
async def test_nothing_is_sent_before_unread_messages_are_held(
    monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    """In each round. If that fails in "assist", this round sends nothing (T-178)."""
    settings = build_settings()
    settings.customer_message_ai_mode = mode
    done: list[str] = []

    def noted(name: str, result: object = 0, error: Exception | None = None) -> AsyncMock:
        async def part(*_: object, **__: object) -> object:
            done.append(name)
            if error is not None:
                raise error
            return result

        return AsyncMock(side_effect=part)

    parts = {
        "get_settings": MagicMock(return_value=settings),
        "get_session_factory": MagicMock(),
        "create_razorpay_payment_customer_provider": MagicMock(),
        "create_razorpay_payment_link_notification_provider": MagicMock(),
        "close_database": AsyncMock(),
        "hold_what_is_still_to_be_read": noted("hold"),
        "hand_over_abandoned_readings": noted("hand over"),
        "run_recovery_message_batch": noted("send", build_result(discovered=0)),
    }
    for name, part in parts.items():
        monkeypatch.setattr(recovery_message_worker, name, part)
    await recovery_message_worker.run_recovery_message_worker(run_once=True)
    assert done == [*(["hold"] if mode == "assist" else []), "hand over", "send"]

    done.clear()
    monkeypatch.setattr(
        recovery_message_worker,
        "hold_what_is_still_to_be_read",
        noted("hold", error=RuntimeError("the database is away")),
    )
    if mode == "assist":
        with pytest.raises(RuntimeError, match="the database is away"):
            await recovery_message_worker.run_recovery_message_worker(run_once=True)
        assert done == ["hold"]


def build_result(
    *,
    discovered: int = 0,
) -> RecoveryMessageBatchResult:
    return RecoveryMessageBatchResult(
        discovered=discovered,
        succeeded=1 if discovered else 0,
        already_succeeded=0,
        policy_denied=0,
        retryable_failures=0,
        permanent_failures=0,
        skipped=0,
    )


def test_parse_run_once_defaults_to_continuous(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        sys,
        "argv",
        ["recovery_message_worker"],
    )

    assert recovery_message_worker.parse_run_once() is False


def test_parse_run_once_accepts_once_flag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "recovery_message_worker",
            "--once",
        ],
    )

    assert recovery_message_worker.parse_run_once() is True


@pytest.mark.asyncio
async def test_run_once_processes_one_batch_and_closes_resources(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = build_settings()
    session_factory = MagicMock()
    customer_provider = MagicMock()
    notification_provider = MagicMock()
    result = build_result(discovered=1)

    get_settings = MagicMock(
        return_value=settings,
    )
    get_session_factory = MagicMock(
        return_value=session_factory,
    )
    create_customer_provider = MagicMock(
        return_value=customer_provider,
    )
    create_notification_provider = MagicMock(
        return_value=notification_provider,
    )
    run_batch = AsyncMock(
        return_value=result,
    )
    close_database = AsyncMock()

    monkeypatch.setattr(
        recovery_message_worker,
        "get_settings",
        get_settings,
    )
    monkeypatch.setattr(
        recovery_message_worker,
        "get_session_factory",
        get_session_factory,
    )
    monkeypatch.setattr(
        recovery_message_worker,
        "create_razorpay_payment_customer_provider",
        create_customer_provider,
    )
    monkeypatch.setattr(
        recovery_message_worker,
        "create_razorpay_payment_link_notification_provider",
        create_notification_provider,
    )
    monkeypatch.setattr(
        recovery_message_worker,
        "run_recovery_message_batch",
        run_batch,
    )
    monkeypatch.setattr(
        recovery_message_worker,
        "close_database",
        close_database,
    )

    await recovery_message_worker.run_recovery_message_worker(
        run_once=True,
    )

    create_customer_provider.assert_called_once_with(settings)
    create_notification_provider.assert_called_once_with(settings)

    run_batch.assert_awaited_once()

    batch_call = run_batch.await_args
    assert batch_call.kwargs["contact_hours"] is HOURS

    assert batch_call.args[0] is session_factory
    assert batch_call.kwargs["customer_provider"] is customer_provider
    assert batch_call.kwargs["notification_provider"] is notification_provider
    # Real time, or an old answer from Razorpay could never be noticed.
    assert batch_call.kwargs["clock"] is recovery_message_worker.utc_now
    assert batch_call.kwargs["payment_providers"].links is not None
    assert batch_call.kwargs["payment_providers"].orders is not None
    assert batch_call.kwargs["batch_size"] == 25
    assert batch_call.kwargs["claim_timeout"] == timedelta(
        seconds=120,
    )
    assert batch_call.kwargs["maximum_attempts"] == 3

    close_database.assert_awaited_once()


@pytest.mark.asyncio
async def test_run_once_rejects_missing_customer_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        recovery_message_worker,
        "get_settings",
        MagicMock(
            return_value=build_settings(),
        ),
    )
    monkeypatch.setattr(
        recovery_message_worker,
        "create_razorpay_payment_customer_provider",
        MagicMock(
            return_value=None,
        ),
    )
    monkeypatch.setattr(
        recovery_message_worker,
        "create_razorpay_payment_link_notification_provider",
        MagicMock(
            return_value=MagicMock(),
        ),
    )

    with pytest.raises(
        RuntimeError,
        match="Razorpay Key ID and Key Secret",
    ):
        await recovery_message_worker.run_recovery_message_worker(
            run_once=True,
        )


@pytest.mark.asyncio
async def test_run_once_rejects_missing_notification_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        recovery_message_worker,
        "get_settings",
        MagicMock(
            return_value=build_settings(),
        ),
    )
    monkeypatch.setattr(
        recovery_message_worker,
        "create_razorpay_payment_customer_provider",
        MagicMock(
            return_value=MagicMock(),
        ),
    )
    monkeypatch.setattr(
        recovery_message_worker,
        "create_razorpay_payment_link_notification_provider",
        MagicMock(
            return_value=None,
        ),
    )

    with pytest.raises(
        RuntimeError,
        match="Razorpay Key ID and Key Secret",
    ):
        await recovery_message_worker.run_recovery_message_worker(
            run_once=True,
        )


@pytest.mark.asyncio
async def test_run_once_closes_resources_when_batch_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        recovery_message_worker,
        "get_settings",
        MagicMock(
            return_value=build_settings(),
        ),
    )
    monkeypatch.setattr(
        recovery_message_worker,
        "create_razorpay_payment_customer_provider",
        MagicMock(
            return_value=MagicMock(),
        ),
    )
    monkeypatch.setattr(
        recovery_message_worker,
        "create_razorpay_payment_link_notification_provider",
        MagicMock(
            return_value=MagicMock(),
        ),
    )
    monkeypatch.setattr(
        recovery_message_worker,
        "get_session_factory",
        MagicMock(
            return_value=MagicMock(),
        ),
    )

    run_batch = AsyncMock(
        side_effect=RuntimeError(
            "Database temporarily unavailable",
        ),
    )
    close_database = AsyncMock()

    monkeypatch.setattr(
        recovery_message_worker,
        "run_recovery_message_batch",
        run_batch,
    )
    monkeypatch.setattr(
        recovery_message_worker,
        "close_database",
        close_database,
    )

    with pytest.raises(
        RuntimeError,
        match="Database temporarily unavailable",
    ):
        await recovery_message_worker.run_recovery_message_worker(
            run_once=True,
        )

    run_batch.assert_awaited_once()
    close_database.assert_awaited_once()


def test_log_batch_result_logs_each_failure(
    caplog: pytest.LogCaptureFixture,
) -> None:
    result = RecoveryMessageBatchResult(
        discovered=1,
        succeeded=0,
        already_succeeded=0,
        policy_denied=0,
        retryable_failures=1,
        permanent_failures=0,
        skipped=0,
        failures=(
            RecoveryMessageBatchFailure(
                action_id=UUID(
                    "10000000-0000-0000-0000-000000000001",
                ),
                error_type="RecoveryMessageProviderFailure",
                retryable=True,
            ),
        ),
    )

    with caplog.at_level(
        "INFO",
        logger="reclaimrail.recovery-message-worker",
    ):
        recovery_message_worker.log_batch_result(result)

    assert "discovered=1" in caplog.text
    assert "retryable=True" in caplog.text
