"""Where diagnosis, outages, control group and learning are joined to the running product.

These parts are built apart from the core and take plain values (contracts, section 37). Here is
the only place that names them. Until a part is entered in ``PARTS`` nothing is noted and nothing
runs.

They run in the shadow and never inside a payment or a decision. The transaction of the payment
only notes that there is something to look at. The part runs later, with a session, a transaction
and a time limit of its own, so whatever it does, the payment is stored. Nobody reads what it
gives back.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, fields
from datetime import datetime, timedelta
from typing import Final
from uuid import UUID, uuid4, uuid5

from sqlalchemy import event, func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import ORMExecuteState, Session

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
from app.services.payment_intelligence_parts import (
    diagnose_after_failed_payment,
    store_downtime_event,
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
    # About once an hour, for example to read outcomes that are due. The ID stands for the hour.
    every_hour: Part | None = None


PARTS = ShadowParts(
    after_failed_payment=diagnose_after_failed_payment,
    after_downtime_event=store_downtime_event,
)


async def _note(session: AsyncSession, part: str, subject_id: UUID, at: datetime) -> None:
    await session.execute(
        insert(ShadowJob)
        .values(id=uuid4(), part=part, subject_id=subject_id, happened_at=at, next_try_at=at)
        .on_conflict_do_nothing(constraint="uq_shadow_jobs_subject")
    )


async def note_failed_payment(session: AsyncSession, attempt_id: UUID, *, at: datetime) -> None:
    if PARTS.after_failed_payment is not None:
        await _note(session, "after_failed_payment", attempt_id, at)


async def note_decision(session: AsyncSession, decision_id: UUID, *, at: datetime) -> None:
    if PARTS.after_decision is not None:
        await _note(session, "after_decision", decision_id, at)


async def note_downtime_event(session: AsyncSession, event_id: UUID, *, at: datetime) -> bool:
    """False: nobody reads such events yet."""
    if PARTS.after_downtime_event is None:
        return False
    await _note(session, "after_downtime_event", event_id, at)
    return True


async def _note_hour(session_factory: async_sessionmaker[AsyncSession], now: datetime) -> None:
    hour = int(now.timestamp()) // 3600
    async with session_factory.begin() as session:
        await _note(session, "every_hour", uuid5(HOURS, str(hour)), now)


def _only_own_tables(session: Session) -> None:
    """A part that touches a row of the product fails, and all it wrote goes with it."""

    def refuse(table: object) -> None:
        name = getattr(table, "name", None)
        if name not in OWN_TABLES:
            raise PermissionError(f"A part in the shadow may not write to {name}")

    def before_flush(flushed: Session, *_: object) -> None:
        for row in (*flushed.new, *flushed.dirty, *flushed.deleted):
            refuse(row.__table__)

    def on_execute(state: ORMExecuteState) -> None:
        if state.is_insert or state.is_update or state.is_delete:
            refuse(getattr(state.statement, "table", None))

    event.listen(session, "before_flush", before_flush)
    event.listen(session, "do_orm_execute", on_execute)


async def run_shadow_jobs(
    session_factory: async_sessionmaker[AsyncSession], *, now: datetime
) -> int:
    """Give each part what was noted for it. A failure stays here and is tried again later."""
    parts: dict[str, Part | None] = {item.name: getattr(PARTS, item.name) for item in fields(PARTS)}
    wanted = [name for name, part in parts.items() if part is not None]
    if not wanted:
        return 0
    if PARTS.every_hour is not None:
        await _note_hour(session_factory, now)
    async with session_factory() as session:
        waiting = (
            await session.scalars(
                select(ShadowJob)
                .where(
                    ShadowJob.part.in_(wanted),
                    ShadowJob.done_at.is_(None),
                    ShadowJob.tries < MAXIMUM_TRIES,
                    ShadowJob.next_try_at <= now,
                )
                .order_by(ShadowJob.next_try_at, ShadowJob.id)
                .limit(JOBS_AT_ONCE)
            )
        ).all()
    done = 0
    for job in waiting:
        part = parts[job.part]
        assert part is not None
        try:
            done += await _run_job(session_factory, job, part, now)
        except Exception as error:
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
            await session.execute(
                select(func.set_config(limit, f"{SECONDS_FOR_A_PART * 1000}", True))
            )
        # Another worker may have it. The mark and the rows of the part are stored together.
        held = await session.scalar(
            select(ShadowJob.id)
            .where(ShadowJob.id == job.id, ShadowJob.done_at.is_(None))
            .with_for_update(skip_locked=True)
        )
        if held is None:
            return False
        await session.execute(update(ShadowJob).where(ShadowJob.id == job.id).values(done_at=now))
        _only_own_tables(session.sync_session)
        await part(session, job.subject_id, job.happened_at)
        await session.flush()
        # An error that the part caught itself has ended the transaction. This makes it visible.
        await session.execute(text("SELECT 1"))
    return True
