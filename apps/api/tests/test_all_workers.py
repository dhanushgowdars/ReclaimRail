"""One process for all workers: it never goes on with only some of them."""

import asyncio

import pytest

from app.services.worker_supervision_service import WorkerName
from app.workers.all_workers import WorkerStopped, run_all_workers


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fault",
    [None, RuntimeError("broken"), asyncio.CancelledError()],
    ids=["ends", "fails", "cancelled"],
)
async def test_when_one_worker_stops_all_stop(fault: BaseException | None) -> None:
    ended: list[str] = []

    async def works() -> None:
        try:
            await asyncio.Event().wait()
        finally:
            ended.append("cleaned up")

    async def stops() -> None:
        await asyncio.sleep(0)
        if fault is not None:
            raise fault

    with pytest.raises(ExceptionGroup) as raised:
        await run_all_workers(
            {
                WorkerName.OUTBOX: works,
                WorkerName.RECOVERY_ACTION: stops,
                WorkerName.RECOVERY_MESSAGE: works,
            }
        )
    (error,) = raised.value.exceptions
    assert type(error) is (RuntimeError if isinstance(fault, RuntimeError) else WorkerStopped)
    assert ended == ["cleaned up", "cleaned up"]
