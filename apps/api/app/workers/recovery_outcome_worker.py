import argparse
import asyncio
import logging
from datetime import UTC, datetime
from time import monotonic

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.cache import close_redis
from app.core.config import get_settings
from app.core.database import (
    close_database,
    get_session_factory,
)
from app.integrations.razorpay.payment_links import (
    create_razorpay_payment_link_provider,
)
from app.integrations.razorpay.test_mode import why_razorpay_cannot_be_asked
from app.services.recovery_outcome_batch import (
    RecoveryOutcomeBatchResult,
    last_link_check,
    run_recovery_outcome_batch,
)
from app.services.shadow_parts import run_shadow_jobs
from app.services.shop_side_jobs import ShopSideJobs
from app.services.worker_supervision_service import (
    WorkerName,
    create_worker_heartbeat_reporter,
)

LOGGER = logging.getLogger(
    "reclaimrail.recovery-outcome-worker",
)
# The ledger is brought up to date this often. That asks nobody outside.
LEDGER_PAUSE = 10.0
# Whatever the settings say: at most one link in this many seconds, because Razorpay Test Mode is
# shared and answers "too many requests" (T-36). This is the pace that was always used. A shorter
# pause means more questions at Razorpay, and that waits for the owner (DEC-227).
SECONDS_PER_LINK = 120.0
LONGEST_PAUSE = 3600.0


def pause_between_links(*, batch_size: int, configured: float) -> float:
    """`batch_size` links in `configured` seconds, one at a time and never as a burst."""
    return max(configured / batch_size, SECONDS_PER_LINK)


async def _rest_of_the_pause(
    session_factory: async_sessionmaker[AsyncSession], pause: float
) -> float:
    try:
        last = await last_link_check(session_factory)
    except Exception:
        LOGGER.exception("The time of the last look at a link is not known. Waiting a whole pause")
        return pause
    waited = pause if last is None else (utc_now() - last).total_seconds()
    return min(max(pause - waited, 0.0), pause)


def utc_now() -> datetime:
    return datetime.now(UTC)


def log_batch_result(
    result: RecoveryOutcomeBatchResult,
) -> None:
    LOGGER.info(
        (
            "Recovery outcome batch completed: "
            "discovered=%d reconciled=%d "
            "already_current=%d recovered=%d "
            "duplicate_collection_prevented=%d "
            "retryable_failures=%d permanent_failures=%d "
            "skipped=%d"
        ),
        result.discovered,
        result.reconciled,
        result.already_current,
        result.recovered,
        result.duplicate_collection_prevented,
        result.retryable_failures,
        result.permanent_failures,
        result.skipped,
    )

    for failure in result.failures:
        LOGGER.warning(
            ("Recovery outcome reconciliation failed: action_id=%s error_type=%s retryable=%s"),
            failure.recovery_action_id,
            failure.error_type,
            failure.retryable,
        )


async def run_recovery_outcome_worker(
    *,
    run_once: bool = False,
) -> None:
    settings = get_settings()

    provider = create_razorpay_payment_link_provider(
        settings,
    )

    if provider is None:
        raise RuntimeError(
            why_razorpay_cannot_be_asked(settings, "the recovery outcome worker"),
        )

    session_factory = get_session_factory()
    heartbeat = create_worker_heartbeat_reporter(
        settings,
        worker_name=WorkerName.RECOVERY_OUTCOME,
    )

    # Events of Razorpay bring changes at once. Reading links is only the fallback for lost ones.
    usual_pause = pause_between_links(
        batch_size=settings.recovery_outcome_batch_size,
        configured=settings.recovery_outcome_poll_interval_seconds,
    )
    side_jobs = ShopSideJobs(session_factory, settings, utc_now)
    links_in_a_round = settings.recovery_outcome_batch_size if run_once else 1
    links_pause, links_due_at = usual_pause, 0.0

    LOGGER.info(
        ("Recovery outcome worker started: batch_size=%d poll_interval_seconds=%s mode=%s"),
        settings.recovery_outcome_batch_size,
        usual_pause,
        "once" if run_once else "continuous",
    )

    await heartbeat.start()
    beside = None if run_once else asyncio.create_task(side_jobs.run_beside(pause=LEDGER_PAUSE))
    try:
        if not run_once:
            links_due_at = monotonic() + await _rest_of_the_pause(session_factory, usual_pause)
        while True:
            links_due = run_once or monotonic() >= links_due_at
            if links_due:
                links_due_at = monotonic() + links_pause
            try:
                result = await run_recovery_outcome_batch(
                    session_factory,
                    provider=provider,
                    reference_time=utc_now(),
                    batch_size=links_in_a_round if links_due else 0,
                )
            except asyncio.CancelledError:
                raise
            except Exception as error:
                await heartbeat.record_failure(error)
                LOGGER.exception(
                    "Recovery outcome batch failed",
                )

                if run_once:
                    raise

                await asyncio.sleep(LEDGER_PAUSE)
                continue

            if links_due:
                # "Too many requests" doubles the pause each time. The first good round ends that.
                links_pause = (
                    min(links_pause * 2, LONGEST_PAUSE) if result.rate_limited else usual_pause
                )
                links_due_at = monotonic() + links_pause

            if result.ledger_error is not None:
                await heartbeat.record_failure(result.ledger_error)
                if run_once:
                    raise result.ledger_error
                await asyncio.sleep(LEDGER_PAUSE)
                continue

            try:
                await run_shadow_jobs(session_factory, now=utc_now())
            except Exception:
                LOGGER.exception("The shadow parts could not run. The ledger goes on without them")
            if run_once:
                side_jobs.last = await side_jobs.run()
            await heartbeat.record_success(
                {
                    **side_jobs.last,
                    "discovered": result.discovered,
                    "reconciled": result.reconciled,
                    "recovered": result.recovered,
                },
            )

            if result.discovered > 0:
                log_batch_result(result)

            if run_once:
                return

            await asyncio.sleep(LEDGER_PAUSE)
    finally:
        if beside is not None:
            beside.cancel()
            await asyncio.gather(beside, return_exceptions=True)
        await heartbeat.stop()
        await asyncio.gather(close_redis(), close_database())

        LOGGER.info(
            "Recovery outcome worker stopped",
        )


def parse_run_once() -> bool:
    parser = argparse.ArgumentParser(
        description=("Reconcile ReclaimRail Payment Link outcomes."),
    )

    parser.add_argument(
        "--once",
        action="store_true",
        help=("Process at most one recovery-outcome batch and exit."),
    )

    arguments = parser.parse_args()

    return bool(arguments.once)


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    try:
        asyncio.run(
            run_recovery_outcome_worker(
                run_once=parse_run_once(),
            ),
        )
    except KeyboardInterrupt:
        LOGGER.info(
            "Recovery outcome worker interrupted",
        )


if __name__ == "__main__":
    main()
