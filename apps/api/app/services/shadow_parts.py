"""Where diagnosis, outages, control group and learning are joined to the running product.

These parts are built apart from the core and take plain values (contracts, section 37). Each has
one file with fixed names, and one switch that is off. While a switch is off, or while its file is
missing or cannot be loaded, nothing is noted and nothing of it runs.

They run in the shadow and never inside a payment or a decision. The transaction of the payment
only notes that there is something to look at. The part runs later, with a session, a transaction
and a time limit of its own, so whatever it does, the payment is stored. Nobody reads what it
gives back.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, fields
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from importlib import import_module
from time import monotonic
from typing import Any, Final
from uuid import UUID, uuid4, uuid5

from sqlalchemy import Connection, Select, TextClause, event, func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Session
from sqlalchemy.sql import visitors
from sqlalchemy.sql.dml import UpdateBase
from sqlalchemy.sql.functions import FunctionElement

from app.core.config import get_settings
from app.db.models.intelligence import (
    DowntimeReadProgress,
    ExperimentAssignment,
    FailureDiagnosis,
    FailureHypothesis,
    LearningSetting,
    OptionBelief,
    ProviderDowntimeNotice,
    ProviderDowntimeRecord,
    PurchaseOutcome,
    ShadowJob,
    StrategyChoice,
)

LOGGER = logging.getLogger("reclaimrail.shadow")
DOWNTIME_EVENTS: Final = "payment.downtime."
OWN_TABLES: Final = frozenset(
    model.__tablename__
    for model in (
        DowntimeReadProgress,
        ExperimentAssignment,
        FailureDiagnosis,
        FailureHypothesis,
        LearningSetting,
        OptionBelief,
        ProviderDowntimeNotice,
        ProviderDowntimeRecord,
        PurchaseOutcome,
        StrategyChoice,
    )
)
JOBS_AT_ONCE: Final = 20
SECONDS_FOR_A_PART: Final = 5
# After this no other job begins in the same round, so the ledger never waits for long.
SECONDS_FOR_A_ROUND: Final = 10.0
LONGEST_WAIT_TO_NOTE_MS: Final = 500
# Five tries within about an hour and a half. Then the row stays with its error, for a person.
MAXIMUM_TRIES: Final = 5
FIRST_PAUSE: Final = timedelta(minutes=1)
HOURS: Final = UUID("b1f6c0de-5ad0-4c1a-9e07-3d5a9e71c84b")

Part = Callable[[AsyncSession, UUID, datetime], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class ShadowParts:
    """Each part gets a session, the ID of what happened, and the time of it."""

    # A failed payment attempt.
    after_failed_payment: Part | None = None
    # A new recovery decision.
    after_decision: Part | None = None
    # A signed event `payment.downtime.*`, as stored in `webhook_events`.
    after_downtime_event: Part | None = None
    # Once an hour. For what no event brings: later facts of a diagnosis, and outcomes that are due.
    # The ID stands for the hour and names no row.
    diagnosis_every_hour: Part | None = None
    learning_every_hour: Part | None = None


# The file of each part, and the functions that it may define. This file need not change for them.
DIAGNOSIS: Final = (
    "app.services.shadow_diagnosis",
    ("after_failed_payment", "after_downtime_event", "diagnosis_every_hour"),
)
LEARNING: Final = "app.services.shadow_learning", ("after_decision", "learning_every_hour")
HOURLY: Final = ("diagnosis_every_hour", "learning_every_hour")
# Only for tests: used in place of what the settings say.
PARTS: ShadowParts | None = None


@lru_cache
def _load(module: str, names: tuple[str, ...]) -> dict[str, Part]:
    try:
        found = import_module(module)
    except Exception:
        LOGGER.exception("%s cannot be loaded. The product goes on without it", module)
        return {}
    return {name: part for name in names if (part := getattr(found, name, None)) is not None}


def parts() -> ShadowParts:
    if PARTS is not None:
        return PARTS
    settings = get_settings()
    found: dict[str, Part] = {}
    if settings.shadow_diagnosis_enabled:
        found |= _load(*DIAGNOSIS)
    if settings.shadow_learning_enabled:
        found |= _load(*LEARNING)
    return ShadowParts(**found)


async def _note(session: AsyncSession, part: str, subject_id: UUID, at: datetime) -> None:
    """Inside the transaction of a payment or a decision. It must never take that along."""
    # What the product itself has not sent yet is not part of this. Its errors stay its own.
    await session.flush()
    try:
        # Everything stands inside the savepoint. An error before it would end the transaction of
        # the payment, and nobody would notice.
        async with session.begin_nested():
            before = await session.scalar(select(func.current_setting("lock_timeout")))
            await _limit(session, "lock_timeout", f"{LONGEST_WAIT_TO_NOTE_MS}")
            await _insert_note(session, part, subject_id, at)
            await _limit(session, "lock_timeout", str(before))
    except Exception:
        LOGGER.exception("Nothing was noted for %s. The product goes on without it", part)


async def _limit(session: AsyncSession, name: str, value: str) -> None:
    await session.execute(select(func.set_config(name, value, True)))


async def _insert_note(session: AsyncSession, part: str, subject_id: UUID, at: datetime) -> None:
    await session.execute(
        insert(ShadowJob)
        .values(id=uuid4(), part=part, subject_id=subject_id, happened_at=at, next_try_at=at)
        .on_conflict_do_nothing(constraint="uq_shadow_jobs_subject")
    )


async def note_failed_payment(session: AsyncSession, attempt_id: UUID, *, at: datetime) -> None:
    if parts().after_failed_payment is not None:
        await _note(session, "after_failed_payment", attempt_id, at)


async def note_decision(session: AsyncSession, decision_id: UUID, *, at: datetime) -> None:
    if parts().after_decision is not None:
        await _note(session, "after_decision", decision_id, at)


async def note_downtime_event(session: AsyncSession, event_id: UUID, *, at: datetime) -> bool:
    """False: nobody reads such events yet."""
    if parts().after_downtime_event is None:
        return False
    await _note(session, "after_downtime_event", event_id, at)
    return True


async def _note_hour(
    session_factory: async_sessionmaker[AsyncSession], now: datetime, names: Sequence[str]
) -> None:
    hour = now.astimezone(UTC).replace(minute=0, second=0, microsecond=0)
    if names:
        async with session_factory.begin() as session:
            for name in names:
                await _note(session, name, uuid5(HOURS, hour.isoformat()), hour)


def _changes_the_connection(function: FunctionElement[Any]) -> bool:
    """Such a lock or setting can outlive the job on a connection that is used again."""
    name = str(getattr(function, "name", "")).casefold()
    return name == "set_config" or name.startswith(("pg_advisory", "pg_try_advisory"))


@contextmanager
def _watched(connection: Connection, session: Session) -> Iterator[None]:
    """Look at everything that a part sends to the database. What it may not do is never sent."""
    refused: list[PermissionError] = []
    transaction, on_connection = session.get_transaction(), connection.get_transaction()

    def refuse(what: str) -> None:
        # Kept, because the part may catch the error itself.
        refused.append(PermissionError(f"A part in the shadow may not {what}"))
        raise refused[-1]

    def before_statement(*sent: Any) -> None:
        statement = getattr(getattr(sent[4], "compiled", None), "statement", None)
        if statement is None or isinstance(statement, TextClause):
            return refuse("send SQL as text")
        for item in visitors.iterate(statement):
            if isinstance(item, TextClause):
                refuse("send SQL as text")
            elif isinstance(item, FunctionElement) and _changes_the_connection(item):
                refuse(f"call {item.name}")
            if isinstance(item, UpdateBase):
                touched: list[Any] = [getattr(item, "table", None)]
            elif isinstance(item, Select) and item._for_update_arg is not None:
                # A payment would have to wait for a row that is held here.
                touched = list(item.get_final_froms())
            else:
                continue
            for table in touched:
                if (name := getattr(table, "name", None)) not in OWN_TABLES:
                    refuse(f"write to or hold {name}")

    def before_commit(ending: Session) -> None:
        # A savepoint is allowed.
        if ending.get_nested_transaction() is None:
            refuse("end the transaction")

    def on_commit(_: Connection) -> None:
        refuse("end the transaction")

    listeners = (
        (connection, "before_cursor_execute", before_statement),
        (connection, "commit", on_commit),
        (session, "before_commit", before_commit),
    )
    for listener in listeners:
        event.listen(*listener)
    try:
        yield
        if (
            session.get_transaction() is not transaction
            or connection.get_transaction() is not on_connection
        ):
            refuse("end the transaction")
        if refused:
            raise refused[0]
    finally:
        for listener in listeners:
            event.remove(*listener)


async def run_shadow_jobs(
    session_factory: async_sessionmaker[AsyncSession], *, now: datetime
) -> int:
    """Give each part what was noted for it. A failure stays here and is tried again later."""
    joined = parts()
    functions = {item.name: part for item in fields(joined) if (part := getattr(joined, item.name))}
    if not functions:
        return 0
    await _note_hour(session_factory, now, [name for name in HOURLY if name in functions])
    async with session_factory() as session:
        waiting = (
            await session.scalars(
                select(ShadowJob)
                .where(
                    ShadowJob.part.in_(functions),
                    ShadowJob.done_at.is_(None),
                    ShadowJob.tries < MAXIMUM_TRIES,
                    ShadowJob.next_try_at <= now,
                )
                .order_by(ShadowJob.next_try_at, ShadowJob.id)
                .limit(JOBS_AT_ONCE)
            )
        ).all()
    done, stop = 0, monotonic() + SECONDS_FOR_A_ROUND
    for job in waiting:
        if monotonic() >= stop:
            # The rest waits. The ledger is next.
            break
        part = functions[job.part]
        try:
            done += await _run_job(session_factory, job, part, now)
        except (Exception, asyncio.CancelledError, SystemExit) as error:
            task = asyncio.current_task()
            if isinstance(error, asyncio.CancelledError) and task is not None and task.cancelling():
                raise  # The worker is stopping. The job stays as it was.
            LOGGER.exception("The part %s failed. The product goes on without it", job.part)
            tries = job.tries + 1
            async with session_factory.begin() as session:
                await session.execute(
                    update(ShadowJob)
                    .where(ShadowJob.id == job.id, ShadowJob.done_at.is_(None))
                    .values(
                        tries=tries,
                        last_error=type(error).__name__,
                        next_try_at=now + FIRST_PAUSE * 4**job.tries,
                    )
                )
    return done


async def _run_job(
    session_factory: async_sessionmaker[AsyncSession], job: ShadowJob, part: Part, now: datetime
) -> bool:
    async with asyncio.timeout(SECONDS_FOR_A_PART), session_factory.begin() as session:
        for limit in ("statement_timeout", "lock_timeout"):
            await _limit(session, limit, f"{SECONDS_FOR_A_PART * 1000}")
        # Another worker may have it. The mark and the rows of the part are stored together.
        held = await session.scalar(
            select(ShadowJob.id)
            .where(ShadowJob.id == job.id, ShadowJob.done_at.is_(None))
            .with_for_update(skip_locked=True)
        )
        if held is None:
            return False
        await session.execute(update(ShadowJob).where(ShadowJob.id == job.id).values(done_at=now))
        connection = (await session.connection()).sync_connection
        assert connection is not None
        with _watched(connection, session.sync_session):
            await part(session, job.subject_id, job.happened_at)
            await session.flush()
        # An error that the part caught itself has ended the transaction. This makes it visible.
        await session.execute(text("SELECT 1"))
    return True
