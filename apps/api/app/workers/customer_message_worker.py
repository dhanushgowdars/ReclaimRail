"""Move up customer messages that waited too long, and compare AI and rules when that is on.

The first part always runs and needs no provider. The second is off unless
``RECLAIMRAIL_CUSTOMER_MESSAGE_AI_MODE`` says otherwise, and never changes a decision. Whatever the
settings say, no provider is asked while its gate has not passed. Beside them it looks after
promised days and what the guard for other agents leaves to do.
"""

import argparse
import asyncio
import logging
from collections import Counter
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Final

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.cache import close_redis
from app.core.config import Settings, get_settings
from app.core.database import close_database, get_session_factory
from app.db.models.customer_message import AIProviderCircuit, CustomerMessage
from app.domain.customer_messages.claims import PauseState
from app.services.awaited_readings import hold_what_is_still_to_be_read
from app.services.customer_message_ai_modes import Gates, no_gate_has_passed
from app.services.customer_message_ai_service import (
    OutsideReader,
    close_waiting_jobs,
    policy_from,
    reader_from,
    run_next_reading,
)
from app.services.customer_message_limits import forget_old_usage
from app.services.customer_message_service import due_pauses, move_pause_up
from app.services.guard_query_store import forget_old_questions
from app.services.guard_runtime import check_payments_after_charges
from app.services.promise_runtime import look_after_promises
from app.services.worker_supervision_service import (
    WorkerName,
    create_worker_heartbeat_reporter,
)

LOGGER = logging.getLogger("reclaimrail.customer-message-worker")
READINGS_PER_PASS: Final = 20

Metrics = dict[str, int | float | str | bool | None]


class PartsFailedError(RuntimeError):
    """The round went on to its end, and these parts of it failed. The names of parts only."""


def parts_that_failed(metrics: Metrics) -> list[str]:
    ending = "_round_failed"
    return [name.removesuffix(ending) for name in metrics if name.endswith(ending)]


def utc_now() -> datetime:
    return datetime.now(UTC)


async def run_customer_message_pass(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    settings: Settings,
    outside: OutsideReader | None,
    clock: Callable[[], datetime] = utc_now,
) -> Metrics:
    """One round of everything. The numbers show in the worker's health."""
    pause_limit = timedelta(hours=settings.customer_message_pause_hours)
    async with session_factory() as session:
        due = await due_pauses(session, now=clock())
    failed = 0
    for message_id in due:
        try:
            await move_pause_up(
                session_factory, message_id=message_id, now=clock(), pause_limit=pause_limit
            )
        except Exception as error:
            # One broken message must not hold up the others. It stays due.
            failed += 1
            LOGGER.error("Could not move message %s up: %s", message_id, type(error).__name__)
    beside = await _beside_the_rules(
        session_factory, settings=settings, outside=outside, clock=clock
    ) | await _beside_the_messages(session_factory, settings=settings, clock=clock)
    async with session_factory() as session:
        states: dict[str, int] = {
            state: count
            for state, count in (
                await session.execute(
                    select(CustomerMessage.pause_state, func.count())
                    .where(
                        CustomerMessage.pause_state.in_(
                            [PauseState.ESCALATED.value, PauseState.OVERDUE.value]
                        )
                    )
                    .group_by(CustomerMessage.pause_state)
                )
            ).tuples()
        }
        circuit = (
            await session.get(AIProviderCircuit, outside.provider) if outside is not None else None
        )
    return {
        "escalated_messages": states.get(PauseState.ESCALATED.value, 0),
        "overdue_messages": states.get(PauseState.OVERDUE.value, 0),
        "could_not_move_up": failed,
        "ai_mode": settings.customer_message_ai_mode,
        # Switched on, and still nobody may be asked.
        "ai_gate_missing": outside is not None and bool(outside.missing()),
        "ai_provider_needs_operator": circuit is not None and circuit.needs_operator,
        **beside,
    }


async def _alone(name: str, part: Callable[[], Awaitable[Metrics]]) -> Metrics:
    """An error ends this part of the round and nothing else."""
    try:
        return await part()
    except Exception as error:
        LOGGER.error("The round for %s failed: %s", name, type(error).__name__)
        return {f"{name}_round_failed": True}


async def _beside_the_rules(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    settings: Settings,
    outside: OutsideReader | None,
    clock: Callable[[], datetime],
) -> Metrics:
    """The comparison with an AI. The rules have acted long before."""
    results: Counter[str] = Counter()

    async def readings() -> Metrics:
        if outside is None:
            results["switched_off"] = await close_waiting_jobs(
                session_factory,
                now=clock(),
                pause_limit=timedelta(hours=settings.customer_message_pause_hours),
            )
            return {}
        if outside.mode.adds_care:
            await hold_what_is_still_to_be_read(session_factory)
        policy = policy_from(settings)
        for _ in range(READINGS_PER_PASS):
            result = await run_next_reading(
                session_factory, outside=outside, policy=policy, clock=clock
            )
            if result is None:
                break
            results[result.value] += 1
        return {}

    failed = await _alone("readings", readings)
    # What was done before an error still counts.
    return failed | {f"ai_{name}": count for name, count in results.items()}


async def _beside_the_messages(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    settings: Settings,
    clock: Callable[[], datetime],
) -> Metrics:
    """Promised days, what questions of other agents leave to do, and old counters."""

    async def promises() -> Metrics:
        looked = await look_after_promises(session_factory, settings=settings, clock=clock)
        return {f"promises_{name}": count for name, count in looked.items()}

    async def charges() -> Metrics:
        return {
            "guard_payment_checks": await check_payments_after_charges(session_factory, now=clock())
        }

    async def questions() -> Metrics:
        async with session_factory.begin() as session:
            return {"guard_questions_forgotten": await forget_old_questions(session, now=clock())}

    async def clean_up() -> Metrics:
        await forget_old_usage(session_factory, clock())
        return {}

    metrics: Metrics = {}
    for part in (promises, charges, questions, clean_up):
        metrics |= await _alone(part.__name__, part)
    return metrics


async def run_customer_message_worker(
    *, run_once: bool = False, gates: Gates = no_gate_has_passed
) -> None:
    """``gates`` is for tests. No process hands one over, so the ones of the code hold."""
    settings = get_settings()
    session_factory = get_session_factory()
    outside = reader_from(settings, gates=gates)
    heartbeat = create_worker_heartbeat_reporter(settings, worker_name=WorkerName.CUSTOMER_MESSAGE)
    LOGGER.info("Customer message worker started: ai_mode=%s", settings.customer_message_ai_mode)
    await heartbeat.start()
    try:
        while True:
            try:
                metrics = await run_customer_message_pass(
                    session_factory, settings=settings, outside=outside
                )
            except Exception as error:
                await heartbeat.record_failure(error)
                # The type only: a database error may repeat stored values.
                LOGGER.error("Customer message pass failed: %s", type(error).__name__)
                if run_once:
                    raise
            else:
                if parts := parts_that_failed(metrics):
                    # Every other part has done its work. The worker is still not healthy.
                    failure = PartsFailedError(", ".join(parts))
                    await heartbeat.record_failure(failure, metrics)
                    if run_once:
                        raise failure
                else:
                    await heartbeat.record_success(metrics)
            if run_once:
                return
            await asyncio.sleep(settings.customer_message_worker_poll_seconds)
    finally:
        await heartbeat.stop()
        await asyncio.gather(close_redis(), close_database())
        LOGGER.info("Customer message worker stopped")


def parse_run_once() -> bool:
    parser = argparse.ArgumentParser(description="Look after waiting customer messages.")
    parser.add_argument("--once", action="store_true", help="Run one pass and exit.")
    return bool(parser.parse_args().once)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    try:
        asyncio.run(run_customer_message_worker(run_once=parse_run_once()))
    except KeyboardInterrupt:
        LOGGER.info("Customer message worker interrupted")


if __name__ == "__main__":
    main()
