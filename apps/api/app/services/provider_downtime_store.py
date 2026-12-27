"""Stored downtimes. The record says what ``apply_notice`` says, under the lock of its row."""

from collections.abc import Mapping, Sequence
from dataclasses import fields
from datetime import datetime
from typing import Any, Final
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models.intelligence import DowntimeReadProgress, ProviderDowntimeRecord
from app.domain.incidents.downtime import (
    CONFIRMED_FOR,
    DowntimeSeverity,
    DowntimeStatus,
    Instrument,
    NoticeEffect,
    NoticeOrigin,
    ProviderDowntime,
    apply_notice,
)
from app.services.provider_downtime_service import READ_EVERY, DowntimeReadState, StoredDowntime

PROVIDER: Final = "razorpay"


def _columns(item: ProviderDowntime) -> dict[str, Any]:
    named = {field.name: getattr(item.instrument, field.name) for field in fields(Instrument)}
    return {
        "method": item.method,
        "instrument": {name: value for name, value in named.items() if value is not None},
        "unknown_fields": list(item.unknown_fields),
        "status": item.status.value,
        "severity": item.severity.value,
        "severities": [[moment.isoformat(), word.value] for moment, word in item.severities],
        "scheduled": item.scheduled,
        "begins_at": item.begins_at,
        "ends_at": item.ends_at,
        "updated_at": item.updated_at,
        "confirmed_at": item.confirmed_at,
        "gone_at": item.gone_at,
    }


def downtime_of(row: ProviderDowntimeRecord) -> ProviderDowntime:
    return ProviderDowntime(
        downtime_id=row.downtime_id,
        method=row.method,
        instrument=Instrument(**row.instrument),
        status=DowntimeStatus(row.status),
        severity=DowntimeSeverity(row.severity),
        scheduled=row.scheduled,
        begins_at=row.begins_at,
        ends_at=row.ends_at,
        updated_at=row.updated_at,
        confirmed_at=row.confirmed_at,
        origin=NoticeOrigin(row.origin),
        account_id=row.account_id,
        unknown_fields=tuple(row.unknown_fields),
        gone_at=row.gone_at,
        severities=tuple(
            (datetime.fromisoformat(moment), DowntimeSeverity(word))
            for moment, word in row.severities
        ),
    )


def _write(row: ProviderDowntimeRecord, values: Mapping[str, Any]) -> None:
    for name, value in values.items():
        setattr(row, name, value)


async def _locked(
    session: AsyncSession, *, account_id: str | None, origin: NoticeOrigin, downtime_id: str
) -> ProviderDowntimeRecord:
    found = await session.execute(
        select(ProviderDowntimeRecord)
        .where(
            ProviderDowntimeRecord.provider == PROVIDER,
            ProviderDowntimeRecord.account_id == account_id,
            ProviderDowntimeRecord.origin == origin.value,
            ProviderDowntimeRecord.downtime_id == downtime_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return found.scalar_one()


def _news(before: ProviderDowntime, after: ProviderDowntime) -> dict[str, Any]:
    """The time of the change, if it may change a decision. A mere repeat changes none."""
    if (before.state_at(after.confirmed_at), before.severity) == (
        after.state_at(after.confirmed_at),
        after.severity,
    ):
        return {}
    # The real time, and not the beginning of this transaction. It may have waited for a row.
    return {"changed_at": func.clock_timestamp()}


async def store_notice(session: AsyncSession, heard: ProviderDowntime) -> tuple[UUID, NoticeEffect]:
    """One notice, whatever came before it and whoever stores another one at the same moment."""
    if heard.account_id is None:
        raise ValueError("A downtime is stored for one shop, and this notice names none")
    added = await session.scalar(
        insert(ProviderDowntimeRecord)
        .values(
            provider=PROVIDER,
            account_id=heard.account_id,
            origin=heard.origin.value,
            downtime_id=heard.downtime_id,
            **_columns(heard),
        )
        .on_conflict_do_nothing(constraint="uq_provider_downtimes_id")
        .returning(ProviderDowntimeRecord.id)
    )
    if added is not None:
        return added, NoticeEffect.NEW
    row = await _locked(
        session,
        account_id=heard.account_id,
        origin=heard.origin,
        downtime_id=heard.downtime_id,
    )
    before = downtime_of(row)
    record, effect = apply_notice(before, heard)
    if effect is not NoticeEffect.IGNORED:
        _write(row, _columns(record) | {"asks": 0, "last_asked_at": None} | _news(before, record))
        await session.flush()
    return row.id, effect


async def load_downtimes(
    session: AsyncSession, *, since: datetime, until: datetime, account_id: str | None = None
) -> tuple[ProviderDowntime, ...]:
    """Every record that may say something about this time. Without a shop: of all shops."""
    found = await load_downtime_records(session, since=since, until=until, account_id=account_id)
    return tuple(item for _, item in found)


async def load_downtime_records(
    session: AsyncSession, *, since: datetime, until: datetime, account_id: str | None
) -> tuple[tuple[UUID, ProviderDowntime], ...]:
    """The same, with the ID of each row."""
    row = ProviderDowntimeRecord
    query = select(row).where(
        row.provider == PROVIDER,
        row.begins_at <= until,
        or_(row.confirmed_at >= since - CONFIRMED_FOR, row.ends_at >= since),
    )
    if account_id is not None:
        query = query.where(row.account_id == account_id)
    rows = await session.scalars(query.order_by(row.begins_at, row.downtime_id, row.origin))
    return tuple((item.id, downtime_of(item)) for item in rows)


def _state_of(row: DowntimeReadProgress) -> DowntimeReadState:
    return DowntimeReadState(
        next_read_at=row.next_read_at,
        last_success_at=row.last_success_at,
        failures_in_a_row=row.failures_in_a_row,
        last_failure=row.last_failure,
        incomplete_in_a_row=row.incomplete_in_a_row,
        given_up=tuple(row.given_up),
    )


class SqlDowntimeStore:
    """``DowntimeStore`` for one shop and one origin. Each step is a transaction of its own, so
    that no answer of the provider is waited for while a row is locked."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        account_id: str,
        origin: NoticeOrigin,
        now: datetime,
    ) -> None:
        self._sessions, self._now = session_factory, now
        self._account_id, self._origin = account_id, origin

    async def read_state(self) -> DowntimeReadState:
        """The state, and if a read is due, this caller has it. A second worker or a restart in
        the middle finds the next time already set."""
        async with self._sessions.begin() as session:
            row = await self._progress(session)
            state = _state_of(row)
            if state.next_read_at is None or state.next_read_at <= self._now:
                row.next_read_at = self._now + READ_EVERY
            return state

    async def _progress(self, session: AsyncSession) -> DowntimeReadProgress:
        key = {"account_id": self._account_id, "origin": self._origin.value}
        await session.execute(insert(DowntimeReadProgress).values(**key).on_conflict_do_nothing())
        return await session.get_one(
            DowntimeReadProgress, (self._account_id, self._origin.value), with_for_update=True
        )

    async def save_read_state(self, state: DowntimeReadState) -> None:
        async with self._sessions.begin() as session:
            row = await self._progress(session)
            row.next_read_at = state.next_read_at
            row.last_success_at = state.last_success_at
            row.failures_in_a_row = state.failures_in_a_row
            row.last_failure = state.last_failure
            row.incomplete_in_a_row = state.incomplete_in_a_row
            row.given_up = list(state.given_up)

    async def apply(self, heard: ProviderDowntime) -> NoticeEffect:
        if (heard.account_id, heard.origin) != (self._account_id, self._origin):
            raise ValueError("A notice of another shop or origin")
        async with self._sessions.begin() as session:
            return (await store_notice(session, heard))[1]

    async def not_over(self) -> Sequence[StoredDowntime]:
        row = ProviderDowntimeRecord
        async with self._sessions() as session:
            found = await session.scalars(
                select(row).where(
                    row.provider == PROVIDER,
                    row.account_id == self._account_id,
                    row.origin == self._origin.value,
                    row.status.not_in(
                        (DowntimeStatus.RESOLVED.value, DowntimeStatus.CANCELLED.value)
                    ),
                    row.gone_at.is_(None),
                )
            )
            return [StoredDowntime(downtime_of(i), i.asks, i.last_asked_at) for i in found]

    async def asked(
        self, downtime_id: str, *, asked_at: datetime, answer: ProviderDowntime | None
    ) -> None:
        async with self._sessions.begin() as session:
            row = await _locked(
                session,
                account_id=self._account_id,
                origin=self._origin,
                downtime_id=downtime_id,
            )
            if answer is not None:
                before = downtime_of(row)
                record = apply_notice(before, answer)[0]
                _write(row, _columns(record) | _news(before, record))
            row.asks += 1
            row.last_asked_at = asked_at


async def latest_state(
    session: AsyncSession, *, account_id: str, origin: NoticeOrigin
) -> DowntimeReadState | None:
    """For a page or a person. It takes no turn. None: nobody ever read."""
    row = await session.get(DowntimeReadProgress, (account_id, origin.value))
    return _state_of(row) if row is not None else None
