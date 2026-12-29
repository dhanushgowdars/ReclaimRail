import argparse
import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.cache import close_redis
from app.core.config import Settings, get_settings
from app.core.database import (
    close_database,
    get_session_factory,
)
from app.domain.customer_messages.ai_modes import AIPart
from app.domain.incidents import IncidentDetectorPolicy
from app.services.customer_message_ai_modes import Gates, no_gate_has_passed
from app.services.customer_message_service import forget_expired_message_texts
from app.services.incident_detection_batch import (
    IncidentDetectionBatchResult,
    run_incident_detection_batch,
)
from app.services.outage_resumption import lifecycle_policy_of
from app.services.payment_ai import desk_of
from app.services.payment_intelligence import (
    DiagnosisSweep,
    count_outages,
    reconcile_downtimes,
)
from app.services.provider_requests import Desk
from app.services.shadow_diagnosis import OpenQuestions, explaining, note_explanations
from app.services.worker_supervision_service import (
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


class IntelligenceSteps:
    """In the shadow, and only with its switch: look at failed purchases again, ask a model where
    the rules leave more than one cause open (no gate lets a question leave today), and keep the
    downtimes right. This is the frequent look; the one of each hour is only a safety net. What
    became of each explanation by a model is noted here for every look, also the one before a plan.

    It never stops the detection, and each step runs without the others. What it returns stands in
    the health of this worker. A problem there does not call the detection itself unhealthy.
    """

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        *,
        desk: Desk | None = None,
    ) -> None:
        self._sessions, self._settings = session_factory, settings
        self._questions = (
            OpenQuestions(session_factory, desk, clock=lambda: utc_now())
            if desk is not None
            else None
        )
        self._sweep = DiagnosisSweep(session_factory, reader_for=explaining(settings))
        self._problems_in_a_row = 0

    async def look_again(self) -> tuple[dict[str, int], bool]:
        result = await self._sweep.run(now=utc_now())
        found = {"diagnoses_stored": result.stored, "diagnoses_failed": result.failed}
        return found, result.failed > 0

    async def ask_what_is_open(self) -> tuple[dict[str, int], bool]:
        assert self._questions is not None
        counts = await self._questions.run()
        names = ("asked", "gate_missing", "citations_exist", "discarded", "failed", "not_stored")
        return (
            {f"explanations_{name}": counts[name] for name in names},
            counts["failed"] + counts["not_stored"] > 0,
        )

    async def read_list(self) -> tuple[dict[str, int], bool]:
        report = await reconcile_downtimes(self._sessions, self._settings, now=utc_now())
        needs_person = report is not None and report.needs_person
        return {"downtime_reads_need_person": int(needs_person)}, needs_person

    async def compare(self) -> tuple[dict[str, int], bool]:
        return await count_outages(self._sessions, now=utc_now()), False

    async def note_answers(self) -> tuple[dict[str, int], bool]:
        counts = await note_explanations(self._sessions, settings=self._settings)
        while_off = counts["while_off"]
        return {"explanations_while_off": while_off}, while_off > 0

    async def run(self) -> dict[str, int]:
        steps: list[Callable[[], Awaitable[tuple[dict[str, int], bool]]]] = []
        if self._settings.shadow_diagnosis_enabled:
            steps.append(self.look_again)
            if self._questions is not None:
                steps.append(self.ask_what_is_open)
            steps += self.read_list, self.compare
        if self._settings.payment_diagnosis_model != "off":
            steps.append(self.note_answers)
        if not steps:
            return {}
        metrics: dict[str, int] = {}
        problem = False
        for step in steps:
            try:
                async with asyncio.timeout(SECONDS_FOR_A_STEP):
                    found, needs_attention = await step()
            except Exception:
                problem = True
                LOGGER.exception("A step in the shadow failed: %s", step.__name__)
            else:
                metrics |= found
                problem = problem or needs_attention
        self._problems_in_a_row = self._problems_in_a_row + 1 if problem else 0
        if problem:
            LOGGER.error("Problems in the shadow, passes in a row: %d", self._problems_in_a_row)
        return metrics | {"shadow_problems_in_a_row": self._problems_in_a_row}


async def run_incident_detection_worker(
    *,
    run_once: bool = False,
    gates: Gates = no_gate_has_passed,
) -> None:
    """``gates`` is for tests. No setting reaches it."""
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

    intelligence = IntelligenceSteps(
        session_factory, settings, desk=desk_of(settings, AIPart.FAILURE_EXPLANATION, gates=gates)
    )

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

                await intelligence.run()
                await asyncio.sleep(
                    settings.incident_poll_interval_seconds,
                )
                continue

            in_the_shadow = await intelligence.run()
            await heartbeat.record_success(
                {
                    "attempted": result.attempted,
                    "succeeded": result.succeeded,
                    "failed": result.failed,
                    "outages_seen": sum(
                        item.finding.is_outage for item in result.successful_results
                    ),
                    "stale_outages_ended": result.stale_ended,
                    **in_the_shadow,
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
