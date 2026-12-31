"""Keeps the days customers named, and the mode and answers of each AI part, in PostgreSQL."""

from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Final
from uuid import UUID

from sqlalchemy import Select, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models.customer_message import CustomerMessage, CustomerMessageAIJob
from app.db.models.payment_promise import (
    AIPartAnswerRecord,
    AIPartModeRecord,
    PaymentPromiseRecord,
)
from app.db.models.purchase import Purchase
from app.domain.customer_messages.ai_modes import AIMode, AIPart, AnswerFate, PartMode
from app.domain.promises.promise import (
    HOLDING,
    ContactHold,
    Promise,
    PromiseReason,
    PromiseState,
    hold_of,
)
from app.services.customer_message_ai_modes import AnswerRecord

_ROOT = func.coalesce(Purchase.joined_into_id, Purchase.id)


def promise_of(row: PaymentPromiseRecord) -> Promise:
    return Promise(
        promise_id=row.promise_id,
        account_id=row.account_id,
        purchase_id=row.purchase_id,
        message_id=row.message_id,
        state=PromiseState(row.state),
        reason=PromiseReason(row.reason),
        sent_at=row.sent_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
        day=row.day,
        due_at=row.due_at,
        next_look_at=row.next_look_at,
        looks=row.looks,
        asked_at=row.asked_at,
        decided_by=row.decided_by,
        accepted_at=row.accepted_at,
        noticed=PromiseReason(row.noticed) if row.noticed is not None else None,
        call_ids=tuple(row.call_ids),
        rules_version=row.rules_version,
        version=row.version,
    )


def _values(promise: Promise) -> dict[str, object]:
    return {
        "promise_id": promise.promise_id,
        "account_id": promise.account_id,
        "purchase_id": promise.purchase_id,
        "message_id": promise.message_id,
        "state": promise.state.value,
        "reason": promise.reason.value,
        "sent_at": promise.sent_at,
        "created_at": promise.created_at,
        "updated_at": promise.updated_at,
        "day": promise.day,
        "due_at": promise.due_at,
        "next_look_at": promise.next_look_at,
        "looks": promise.looks,
        "asked_at": promise.asked_at,
        "decided_by": promise.decided_by,
        "accepted_at": promise.accepted_at,
        "noticed": promise.noticed.value if promise.noticed is not None else None,
        "call_ids": list(promise.call_ids),
        "rules_version": promise.rules_version,
        "version": promise.version,
    }


def _of_purchase(purchase_id: UUID) -> Select[tuple[PaymentPromiseRecord]]:
    """Of every order of the purchase, whichever of them ``purchase_id`` names."""
    root = select(_ROOT).where(Purchase.id == purchase_id).scalar_subquery()
    return (
        select(PaymentPromiseRecord)
        .where(PaymentPromiseRecord.purchase_id.in_(select(Purchase.id).where(root == _ROOT)))
        .order_by(PaymentPromiseRecord.created_at, PaymentPromiseRecord.promise_id)
        .execution_options(populate_existing=True)
    )


async def load_promise_hold(session: AsyncSession, purchase_id: UUID) -> ContactHold | None:
    """In the session of the other facts, so that both show the same moment."""
    held = _of_purchase(purchase_id).where(
        PaymentPromiseRecord.state.in_([state.value for state in HOLDING])
    )
    return hold_of([promise_of(row) for row in await session.scalars(held)])


class _NotSavedError(Exception):
    """A version does not fit. Nothing of the change may stay."""


class StoredPromises:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = session_factory

    async def of_message(self, message_id: UUID) -> Promise | None:
        async with self._sessions() as session:
            row = await session.scalar(
                select(PaymentPromiseRecord).where(PaymentPromiseRecord.message_id == message_id)
            )
            return promise_of(row) if row is not None else None

    async def get(self, promise_id: UUID, *, account_id: str) -> Promise | None:
        async with self._sessions() as session:
            row = await session.scalar(
                select(PaymentPromiseRecord).where(
                    PaymentPromiseRecord.promise_id == promise_id,
                    PaymentPromiseRecord.account_id == account_id,
                )
            )
            return promise_of(row) if row is not None else None

    async def of_purchase(self, purchase_id: UUID) -> tuple[Promise, ...]:
        async with self._sessions() as session:
            return tuple(
                promise_of(row) for row in await session.scalars(_of_purchase(purchase_id))
            )

    async def due(self, now: datetime, *, limit: int) -> tuple[Promise, ...]:
        async with self._sessions() as session:
            rows = await session.scalars(
                select(PaymentPromiseRecord)
                .where(
                    PaymentPromiseRecord.state.in_(
                        [PromiseState.WAITING.value, PromiseState.LOOKING.value]
                    ),
                    PaymentPromiseRecord.next_look_at <= now,
                )
                .order_by(PaymentPromiseRecord.next_look_at, PaymentPromiseRecord.promise_id)
                .limit(limit)
            )
            return tuple(promise_of(row) for row in rows)

    async def save(
        self, *promises: Promise, purchase_id: UUID, seen: Mapping[UUID, int] | None = None
    ) -> bool:
        try:
            async with self._sessions.begin() as session:
                await _lock_purchase_of_all_orders(session, purchase_id)
                if seen is not None:
                    stored = await session.scalars(_of_purchase(purchase_id))
                    if {row.promise_id: row.version for row in stored} != dict(seen):
                        return False
                for promise in promises:
                    await self._write(session, promise)
        except _NotSavedError:
            return False
        return True

    @staticmethod
    async def _write(session: AsyncSession, promise: Promise) -> None:
        row, values = PaymentPromiseRecord, _values(promise)
        if promise.version == 1:
            # Refused for a known promise and for a message that has one already.
            done = await session.scalar(
                insert(row).values(**values).on_conflict_do_nothing().returning(row.promise_id)
            )
        else:
            done = await session.scalar(
                update(row)
                .where(row.promise_id == promise.promise_id, row.version == promise.version - 1)
                .values(**values)
                .returning(row.promise_id)
                .execution_options(synchronize_session=False)
            )
        if done is None:
            raise _NotSavedError


async def _lock_purchase_of_all_orders(session: AsyncSession, purchase_id: UUID) -> None:
    """One change of the promises of a purchase at a time. No row of the product is locked."""
    find = select(_ROOT).where(Purchase.id == purchase_id)
    root = await session.scalar(find)
    for _ in range(5):
        name = f"payment-promises:{root}"
        await session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(name, 0))))
        # The order may have been joined into another purchase while this waited for the lock.
        now = await session.scalar(find)
        if now == root:
            return
        root = now
    raise _NotSavedError


# --- Modes of the AI parts. ---------------------------------------------------------------------


LONGEST_WAIT_FOR_A_LOCK_MS: Final = 500


@asynccontextmanager
async def without_long_waits(session: AsyncSession) -> AsyncIterator[None]:
    """A savepoint that gives up on a lock soon. An error ends the savepoint and its limit only.

    Whoever holds a table of the modes, such as a migration, must not stop the rounds of the
    message worker with it. The parts in the shadow have a limit of their own and may set none.
    """
    async with session.begin_nested():
        before = await session.scalar(select(func.current_setting("lock_timeout")))
        limit = f"{LONGEST_WAIT_FOR_A_LOCK_MS}"
        await session.execute(select(func.set_config("lock_timeout", limit, True)))
        yield
        await session.execute(select(func.set_config("lock_timeout", before, True)))


async def lock_reader_choice(session: AsyncSession, account_id: str, *, to_change: bool) -> None:
    """Until the transaction ends. A message that comes in while a person lets a model help is
    seen by one of the two: it finds the new mode, or the change finds its job."""
    lock = func.pg_advisory_xact_lock if to_change else func.pg_advisory_xact_lock_shared
    name = f"message_reader_mode:{account_id}"
    await session.execute(select(lock(func.hashtextextended(name, 0))))


class StoredModes:
    """In one session: ``AIModes.answered`` keeps an answer, counts and goes back in the
    transaction of its caller, with the row of the mode locked from the first step on."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, account_id: str, part: AIPart) -> PartMode | None:
        # A read that fails ends here. Whoever asked says "off" and goes on in its transaction.
        async with self._session.begin_nested():
            row = await self._session.get(
                AIPartModeRecord, (account_id, part.value), populate_existing=True
            )
        return _mode(row) if row is not None else None

    async def save(self, mode: PartMode) -> bool:
        row = AIPartModeRecord
        if mode.changed_at is None or mode.changed_by is None:
            raise ValueError("A stored mode names the person and the time")
        values = {
            "mode": mode.mode.value,
            "reader_version": mode.reader_version,
            "changed_at": mode.changed_at,
            "changed_by": mode.changed_by,
            "reason": mode.reason,
            "open_notice": mode.open_notice,
            "version": mode.version,
        }
        if mode.part is AIPart.MESSAGE_READER and mode.mode.adds_care:
            # Contact waits for what is still to be read, too. The jobs before the mode, as in
            # ``add_answer``.
            await lock_reader_choice(self._session, mode.account_id, to_change=True)
            await self._session.execute(
                update(CustomerMessageAIJob)
                .where(
                    CustomerMessageAIJob.message_id.in_(
                        select(CustomerMessage.id).where(
                            CustomerMessage.account_id == mode.account_id
                        )
                    ),
                    CustomerMessageAIJob.state.in_(["queued", "running"]),
                )
                .values(holds_contact=True)
                .execution_options(synchronize_session=False)
            )
        if mode.version == 1:
            done = await self._session.scalar(
                insert(row)
                .values(account_id=mode.account_id, part=mode.part.value, **values)
                .on_conflict_do_nothing()
                .returning(row.version)
            )
        else:
            done = await self._session.scalar(
                update(row)
                .where(
                    row.account_id == mode.account_id,
                    row.part == mode.part.value,
                    row.version == mode.version - 1,
                )
                .values(**values)
                .returning(row.version)
                .execution_options(synchronize_session=False)
            )
        return done is not None

    async def add_answer(self, answer: AnswerRecord) -> bool:
        await self._session.execute(
            select(AIPartModeRecord.version)
            .where(
                AIPartModeRecord.account_id == answer.account_id,
                AIPartModeRecord.part == answer.part.value,
            )
            .with_for_update()
        )
        new = await self._session.scalar(
            insert(AIPartAnswerRecord)
            .values(
                call_id=answer.call_id,
                account_id=answer.account_id,
                part=answer.part.value,
                mode=answer.mode.value,
                mode_version=answer.mode_version,
                fate=answer.fate.value,
                reason=answer.reason,
                answered_at=answer.answered_at,
            )
            .on_conflict_do_nothing()
            .returning(AIPartAnswerRecord.call_id)
        )
        return new is not None

    async def latest_with_effect(
        self, account_id: str, part: AIPart, *, since_version: int, limit: int
    ) -> tuple[AnswerFate, ...]:
        row = AIPartAnswerRecord
        fates = await self._session.scalars(
            select(row.fate)
            .where(
                row.account_id == account_id,
                row.part == part.value,
                row.mode.in_([mode.value for mode in AIMode if mode.adds_care]),
                row.mode_version >= since_version,
                row.fate != AnswerFate.NO_ANSWER.value,
            )
            .order_by(row.answered_at.desc(), row.call_id)
            .limit(limit)
        )
        return tuple(AnswerFate(fate) for fate in fates)


def _mode(row: AIPartModeRecord) -> PartMode:
    return PartMode(
        account_id=row.account_id,
        part=AIPart(row.part),
        mode=AIMode(row.mode),
        reader_version=row.reader_version,
        changed_at=row.changed_at,
        changed_by=row.changed_by,
        reason=row.reason,
        open_notice=row.open_notice,
        version=row.version,
    )
