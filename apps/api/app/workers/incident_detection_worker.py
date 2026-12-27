import argparse
import asyncio
import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.cache import close_redis
from app.core.config import Settings, get_settings
from app.core.database import (
    close_database,
    get_session_factory,
)
from app.domain.incidents import IncidentDetectorPolicy
from app.services.customer_message_service import forget_expired_message_texts
from app.services.incident_detection_batch import (
    IncidentDetectionBatchResult,
    run_incident_detection_batch,
)
from app.services.outage_resumption import lifecycle_policy_of
from app.services.payment_intelligence import (
    DiagnosisSweep,
    count_outages,
    reader_of,
    reconcile_downtimes,
)
from app.services.worker_supervision_service import (
    NoopWorkerHeartbeatReporter,
    WorkerHeartbeatReporter,
    WorkerName,
    create_worker_heartbeat_reporter,
)

LOGGER = logging.getLogger(
    "reclaimrail.incident-detection-worker",
)
# One read of the list and ten by ID, each with its own limit, fit into this.
SECONDS_FOR_A_STEP = 150


def utc_now() -> datetime:
    return datetime.now(UTC)


def log_batch_result(
    result: IncidentDetectionBatchResult,
) -> None:
    LOGGER.info(
        ("Incident detection batch completed: run_id=%s attempted=%d succeeded=%d failed=%d"),
        result.detector_run_id,
        result.attempted,
        result.succeeded,
        result.failed,
    )

    for failure in result.failures:
        LOGGER.warning(
            ("Outage detection failed: group=%s error_type=%s error=%s"),
            failure.group,
            failure.error_type,
            failure.error_message,
        )


async def run_intelligence(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    sweep: DiagnosisSweep,
    heartbeat: WorkerHeartbeatReporter | NoopWorkerHeartbeatReporter,
) -> None:
    """In the shadow: look at failed purchases again, and keep the downtimes right.

    It runs after the detection. A problem shows in the health of this worker and is tried again
    at the next pass. It never stops the detection, and each step runs without the others.
    """

    async def look_again() -> None:
        result = await sweep.run(now=utc_now())
        if result.stored or result.failed:
            LOGGER.info(
                "Diagnoses: looked=%d stored=%d failed=%d",
                result.looked,
                result.stored,
                result.failed,
            )

    async def read_list() -> None:
        report = await reconcile_downtimes(session_factory, settings, now=utc_now())
        if report is not None and report.needs_person:
            LOGGER.error("Reading downtimes needs a person: %s", report.outcome.value)

    async def compare() -> None:
        found = await count_outages(session_factory, now=utc_now())
        if any(found.values()):
            LOGGER.info("Outages now: %s", found)

    first_problem: Exception | None = None
    for step in (look_again, read_list, compare):
        try:
            async with asyncio.timeout(SECONDS_FOR_A_STEP):
                await step()
        except Exception as error:
            first_problem = first_problem or error
            LOGGER.exception("A step in the shadow failed: %s", step.__name__)
    # Once for each pass, so that one bad moment does not look like three.
    if first_problem is not None:
        await heartbeat.record_failure(first_problem)


async def run_incident_detection_worker(
    *,
    run_once: bool = False,
) -> None:
    settings = get_settings()
    session_factory = get_session_factory()
    heartbeat = create_worker_heartbeat_reporter(
        settings,
        worker_name=WorkerName.INCIDENT_DETECTION,
    )

    window_size = timedelta(
        minutes=settings.incident_window_minutes,
    )

    LOGGER.info(
        (
            "Incident detection worker started: "
            "methods=%s currency=%s window_minutes=%d "
            "baseline_windows=%d mode=%s"
        ),
        ",".join(settings.incident_payment_methods),
        settings.incident_currency,
        settings.incident_window_minutes,
        settings.incident_baseline_window_count,
        "once" if run_once else "continuous",
    )

    sweep = DiagnosisSweep(session_factory, reader=reader_of(settings))

    await heartbeat.start()
    try:
        while True:
            try:
                result = await run_incident_detection_batch(
                    session_factory,
                    payment_methods=(settings.incident_payment_methods),
                    currency=settings.incident_currency,
                    reference_time=utc_now(),
                    window_size=window_size,
                    baseline_window_count=(settings.incident_baseline_window_count),
                    settle=timedelta(seconds=settings.incident_settle_seconds),
                    policy=IncidentDetectorPolicy(
                        minimum_failed_purchases=settings.incident_minimum_failed_purchases,
                    ),
                    lifecycle_policy=lifecycle_policy_of(settings),
                )
            except asyncio.CancelledError:
                raise
            except Exception as error:
                await heartbeat.record_failure(error)
                LOGGER.exception(
                    "Incident detection batch failed",
                )

                if run_once:
                    raise

                await asyncio.sleep(
                    settings.incident_poll_interval_seconds,
                )
                continue

            await heartbeat.record_success(
                {
                    "attempted": result.attempted,
                    "succeeded": result.succeeded,
                    "failed": result.failed,
                    "outages_seen": sum(
                        item.finding.is_outage for item in result.successful_results
                    ),
                    "stale_outages_ended": result.stale_ended,
                },
            )

            log_batch_result(result)

            # Housekeeping that needs no provider. A problem here shows in the worker's health
            # and is tried again at the next pass; it does not stop the detection.
            try:
                forgotten = await forget_expired_message_texts(session_factory, now=utc_now())
            except Exception as error:
                await heartbeat.record_failure(error)
                LOGGER.exception("Could not delete old customer message texts")
            else:
                if forgotten:
                    LOGGER.info("Deleted the text of %d customer messages", forgotten)

            await run_intelligence(session_factory, settings, sweep, heartbeat)

            if run_once:
                return

            await asyncio.sleep(
                settings.incident_poll_interval_seconds,
            )
    finally:
        await heartbeat.stop()
        await asyncio.gather(close_redis(), close_database())
        LOGGER.info(
            "Incident detection worker stopped",
        )


def parse_run_once() -> bool:
    parser = argparse.ArgumentParser(
        description=("Detect ReclaimRail payment degradation incidents."),
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run one detection batch and exit.",
    )

    arguments = parser.parse_args()
    return bool(arguments.once)


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format=("%(asctime)s %(levelname)s %(name)s %(message)s"),
    )

    try:
        asyncio.run(
            run_incident_detection_worker(
                run_once=parse_run_once(),
            ),
        )
    except KeyboardInterrupt:
        LOGGER.info(
            "Incident detection worker interrupted",
        )


if __name__ == "__main__":
    main()
