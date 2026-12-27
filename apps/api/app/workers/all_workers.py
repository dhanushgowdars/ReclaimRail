"""Every worker in one process, for a small server. The separate workers stay as they are.

Usage: python -m app.workers.all_workers

Each worker keeps its own loop, claims and heartbeat. They lock rows in PostgreSQL, so it makes no
difference whether they share a process, and more of them may run elsewhere. If one of them stops,
all stop with an error, and whoever started the process starts it again.
"""

import asyncio
import contextlib
import logging
import signal
import sys
from collections.abc import Awaitable, Callable, Mapping
from types import MappingProxyType
from typing import Final

from app.services.worker_supervision_service import WorkerName
from app.workers.customer_message_worker import run_customer_message_worker
from app.workers.incident_detection_worker import run_incident_detection_worker
from app.workers.outbox_worker import run_outbox_worker
from app.workers.payment_consumer_worker import run_payment_consumer_worker
from app.workers.payment_lab_recovery_worker import run_payment_lab_recovery_worker
from app.workers.recovery_action_worker import run_recovery_action_worker
from app.workers.recovery_compensation_worker import run_recovery_compensation_worker
from app.workers.recovery_message_worker import run_recovery_message_worker
from app.workers.recovery_outcome_worker import run_recovery_outcome_worker

LOGGER = logging.getLogger("reclaimrail.all-workers")

Worker = Callable[[], Awaitable[None]]

WORKERS: Final[Mapping[WorkerName, Worker]] = MappingProxyType(
    {
        WorkerName.OUTBOX: run_outbox_worker,
        WorkerName.PAYMENT_CONSUMER: run_payment_consumer_worker,
        WorkerName.PAYMENT_LAB_RECOVERY: run_payment_lab_recovery_worker,
        WorkerName.RECOVERY_ACTION: run_recovery_action_worker,
        WorkerName.RECOVERY_MESSAGE: run_recovery_message_worker,
        WorkerName.RECOVERY_COMPENSATION: run_recovery_compensation_worker,
        WorkerName.RECOVERY_OUTCOME: run_recovery_outcome_worker,
        WorkerName.INCIDENT_DETECTION: run_incident_detection_worker,
        WorkerName.CUSTOMER_MESSAGE: run_customer_message_worker,
    }
)


class WorkerStopped(RuntimeError):
    """A worker ended although nobody asked it to."""


async def _keep(name: WorkerName, run: Worker) -> None:
    try:
        await run()
    except asyncio.CancelledError:
        task = asyncio.current_task()
        if task is None or task.cancelling():
            raise
        # Cancelled from inside. A task group takes that for a quiet end and lets the others go on.
    raise WorkerStopped(name.value)


async def run_all_workers(workers: Mapping[WorkerName, Worker] = WORKERS) -> None:
    async with asyncio.TaskGroup() as group:
        for name, run in workers.items():
            group.create_task(_keep(name, run), name=name.value)


async def _until_told_to_stop() -> None:
    task = asyncio.current_task()
    assert task is not None
    # Windows has no such handler; there the start script ends the process.
    with contextlib.suppress(NotImplementedError):
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, task.cancel)
    await run_all_workers()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    LOGGER.info("Starting %d workers in one process", len(WORKERS))
    try:
        asyncio.run(_until_told_to_stop())
    except (KeyboardInterrupt, asyncio.CancelledError):
        LOGGER.info("All workers stopped")
    except BaseExceptionGroup as errors:
        for error in errors.exceptions:
            LOGGER.error("A worker stopped, so all stop", exc_info=error)
        sys.exit(1)


if __name__ == "__main__":
    main()
