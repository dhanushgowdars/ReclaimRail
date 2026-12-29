import argparse
import asyncio
import logging
from datetime import UTC, datetime, timedelta

from app.core.cache import close_redis
from app.core.config import get_settings
from app.core.database import (
    close_database,
    get_session_factory,
)
from app.integrations.razorpay.payment_customers import (
    create_razorpay_payment_customer_provider,
)
from app.integrations.razorpay.payment_links import (
    create_razorpay_payment_link_provider,
)
from app.integrations.razorpay.test_mode import why_razorpay_cannot_be_asked
from app.services.original_order_service import original_order_rules
from app.services.recovery_action_batch import (
    RecoveryActionBatchResult,
    run_recovery_action_batch,
)
from app.services.worker_supervision_service import (
    WorkerName,
    create_worker_heartbeat_reporter,
)

LOGGER = logging.getLogger(
    "reclaimrail.recovery-action-worker",
)


def utc_now() -> datetime:
    return datetime.now(UTC)


def log_batch_result(
    result: RecoveryActionBatchResult,
) -> None:
    LOGGER.info(
        (
            "Recovery action batch completed: "
            "discovered=%d succeeded=%d "
            "already_succeeded=%d policy_denied=%d "
            "expired_approvals=%d "
            "needs_check=%d needs_person=%d "
            "retryable_failures=%d "
            "permanent_failures=%d skipped=%d"
        ),
        result.discovered,
        result.succeeded,
        result.already_succeeded,
        result.policy_denied,
        result.expired_approvals,
        result.needs_check,
        result.needs_person,
        result.retryable_failures,
        result.permanent_failures,
        result.skipped,
    )

    for failure in result.failures:
        LOGGER.warning(
            ("Recovery action failed: action_id=%s error_type=%s retryable=%s"),
            failure.action_id,
            failure.error_type,
            failure.retryable,
        )


async def run_recovery_action_worker(
    *,
    run_once: bool = False,
) -> None:
    settings = get_settings()

    payment_link_provider = create_razorpay_payment_link_provider(
        settings,
    )
    customer_provider = create_razorpay_payment_customer_provider(
        settings,
    )

    if payment_link_provider is None or customer_provider is None:
        raise RuntimeError(
            why_razorpay_cannot_be_asked(settings, "the recovery action worker"),
        )

    session_factory = get_session_factory()
    heartbeat = create_worker_heartbeat_reporter(
        settings,
        worker_name=WorkerName.RECOVERY_ACTION,
    )

    claim_timeout = timedelta(
        seconds=settings.recovery_action_claim_timeout_seconds,
    )
    payment_link_lifetime = timedelta(
        hours=settings.recovery_payment_link_expiry_hours,
    )
    original_order = original_order_rules(settings)

    LOGGER.info(
        (
            "Recovery action worker started: "
            "batch_size=%d "
            "claim_timeout_seconds=%d "
            "maximum_attempts=%d payment_link_expiry_hours=%d mode=%s"
        ),
        settings.recovery_action_batch_size,
        settings.recovery_action_claim_timeout_seconds,
        settings.recovery_action_max_attempts,
        settings.recovery_payment_link_expiry_hours,
        "once" if run_once else "continuous",
    )

    await heartbeat.start()
    try:
        while True:
            try:
                result = await run_recovery_action_batch(
                    session_factory,
                    provider=payment_link_provider,
                    customer_provider=customer_provider,
                    reference_time=utc_now(),
                    batch_size=settings.recovery_action_batch_size,
                    claim_timeout=claim_timeout,
                    maximum_attempts=settings.recovery_action_max_attempts,
                    payment_link_lifetime=payment_link_lifetime,
                    original_order=original_order,
                    contact_hours=settings.contact_hours,
                    approval_threshold_minor=settings.recovery_approval_threshold_minor,
                )
            except asyncio.CancelledError:
                raise
            except Exception as error:
                await heartbeat.record_failure(error)
                LOGGER.exception(
                    "Recovery action batch failed",
                )

                if run_once:
                    raise

                await asyncio.sleep(
                    settings.recovery_action_poll_interval_seconds,
                )
                continue

            await heartbeat.record_success(
                {
                    "discovered": result.discovered,
                    "succeeded": result.succeeded,
                    "retryable_failures": result.retryable_failures,
                    "expired_approvals": result.expired_approvals,
                    "needs_check": result.needs_check,
                    "needs_person": result.needs_person,
                },
            )

            if result.discovered > 0:
                log_batch_result(
                    result,
                )

            if run_once:
                return

            if result.discovered == 0:
                await asyncio.sleep(
                    settings.recovery_action_poll_interval_seconds,
                )
    finally:
        await heartbeat.stop()
        await asyncio.gather(close_redis(), close_database())

        LOGGER.info(
            "Recovery action worker stopped",
        )


def parse_run_once() -> bool:
    parser = argparse.ArgumentParser(
        description="Execute ReclaimRail bounded recovery actions.",
    )

    parser.add_argument(
        "--once",
        action="store_true",
        help="Process at most one recovery-action batch and exit.",
    )

    arguments = parser.parse_args()

    return bool(
        arguments.once,
    )


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    try:
        asyncio.run(
            run_recovery_action_worker(
                run_once=parse_run_once(),
            ),
        )
    except KeyboardInterrupt:
        LOGGER.info(
            "Recovery action worker interrupted",
        )


if __name__ == "__main__":
    main()
