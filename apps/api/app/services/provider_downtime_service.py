"""Keeps the record of Razorpay's downtimes right, also when an event never came.

The event is the fast way and the read is the safe one. A lost "resolved" is found because an
open record is missing from Razorpay's list of active downtimes; it is then asked for by its ID.
A read that fails changes nothing: silence never means that an outage is over. It does not keep
an outage alive either, because a record that nobody confirms stops counting after 15 minutes.

Nothing here is started by a worker yet, and nothing here pauses or releases a recovery. The store
is a contract: the tables behind it belong to the shared database.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Final, Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.incident import RevenueIncident
from app.domain.incidents import IncidentScope, IncidentSeverity
from app.domain.incidents.downtime import (
    DowntimeStatus,
    NoticeEffect,
    ProviderDowntime,
    not_known_any_more,
)
from app.domain.incidents.fusion import OwnSignal
from app.domain.incidents.lifecycle import EvidenceKind
from app.integrations.razorpay.downtimes import ActiveDowntimes, DowntimeReadError
from app.services.recovery_incident_context import incident_counts_at

READ_EVERY: Final = timedelta(minutes=5)
LONGEST_PAUSE: Final = timedelta(hours=1)
# After this many failures in a row a person sees it. The reads go on once an hour.
FAILURES_UNTIL_A_PERSON_SEES_IT: Final = 6
# One downtime that never gets a usable answer must not take the place of the others.
MOST_READS_BY_ID: Final = 10
MOST_FAILED_ASKS: Final = 5


@dataclass(frozen=True, slots=True)
class StoredDowntime:
    downtime: ProviderDowntime
    # Reads by ID without a usable answer since the last notice. Stored with the record.
    failed_asks: int = 0
    last_asked_at: datetime | None = None

    @property
    def given_up(self) -> bool:
        """Nobody asks any more. It is not over: the record stays unconfirmed for a person."""
        return self.failed_asks >= MOST_FAILED_ASKS


@dataclass(frozen=True, slots=True)
class DowntimeReadState:
    """The stored pace of the reads for one shop. It survives a restart."""

    next_read_at: datetime | None = None
    last_success_at: datetime | None = None
    failures_in_a_row: int = 0
    last_failure: str | None = None

    @property
    def needs_person(self) -> bool:
        return self.failures_in_a_row >= FAILURES_UNTIL_A_PERSON_SEES_IT

    def after_success(self, now: datetime) -> "DowntimeReadState":
        return DowntimeReadState(next_read_at=now + READ_EVERY, last_success_at=now)

    def after_failure(self, now: datetime, kind: str) -> "DowntimeReadState":
        failures = self.failures_in_a_row + 1
        # 5, 10, 20, 40 and then 60 minutes.
        pause = min(READ_EVERY * 2 ** min(failures - 1, 5), LONGEST_PAUSE)
        return DowntimeReadState(now + pause, self.last_success_at, failures, kind)


class DowntimeStore(Protocol):
    """Everything belongs to one shop and one origin. The tables come with the shared schema."""

    async def read_state(self) -> DowntimeReadState: ...

    async def save_read_state(self, state: DowntimeReadState) -> None: ...

    async def apply(self, heard: ProviderDowntime) -> NoticeEffect:
        """``apply_notice`` under the lock of the downtime. A new notice clears ``failed_asks``."""
        ...

    async def not_over(self) -> Sequence[StoredDowntime]:
        """Every record for which ``downtime.ended`` is false."""
        ...

    async def ask_failed(self, downtime_id: str, *, asked_at: datetime) -> None: ...


class DowntimeReader(Protocol):
    async def fetch_active(self, *, now: datetime) -> ActiveDowntimes: ...

    async def fetch(self, downtime_id: str, *, now: datetime) -> ProviderDowntime | None: ...


class DowntimeReadOutcome(StrEnum):
    READ = "read"
    NOT_DUE = "not_due"
    # No usable answer. No record was changed.
    PROVIDER_SILENT = "provider_silent"


@dataclass(frozen=True, slots=True)
class DowntimeReadReport:
    outcome: DowntimeReadOutcome
    listed: int = 0
    unreadable: int = 0
    # Ended without an event that we got.
    ends_recovered: tuple[str, ...] = ()
    # Neither in the list nor known by ID.
    gone: tuple[str, ...] = ()
    asked_without_answer: tuple[str, ...] = ()
    # Asked too often. A person has to look.
    given_up: tuple[str, ...] = ()
    needs_person: bool = False


async def read_downtimes(
    reader: DowntimeReader, store: DowntimeStore, *, now: datetime
) -> DowntimeReadReport:
    """One read, if it is due: the list, then at most ten open records that are not in it.

    The caller runs one of these at a time for each shop.
    """
    state = await store.read_state()
    if state.next_read_at is not None and now < state.next_read_at:
        return DowntimeReadReport(DowntimeReadOutcome.NOT_DUE, needs_person=state.needs_person)
    try:
        active = await reader.fetch_active(now=now)
    except DowntimeReadError as error:
        state = state.after_failure(now, error.kind.value)
        await store.save_read_state(state)
        return DowntimeReadReport(
            DowntimeReadOutcome.PROVIDER_SILENT, needs_person=state.needs_person
        )
    # Before anything else, so that a crash below never makes the reads come faster.
    await store.save_read_state(state.after_success(now))
    for downtime in active.downtimes:
        await store.apply(downtime)

    listed = {item.downtime_id for item in active.downtimes}
    missing = [
        item
        for item in await store.not_over()
        if item.downtime.downtime_id not in listed and _should_be_listed(item.downtime, now)
    ]
    given_up = tuple(item.downtime.downtime_id for item in missing if item.given_up)
    to_ask = sorted(
        (item for item in missing if not item.given_up),
        # Whoever waited longest comes first, so that nobody waits for ever.
        key=lambda item: (item.last_asked_at or item.downtime.begins_at, item.downtime.downtime_id),
    )
    ended: list[str] = []
    gone: list[str] = []
    unanswered: list[str] = []
    for item in to_ask[:MOST_READS_BY_ID]:
        downtime_id = item.downtime.downtime_id
        try:
            answer = await reader.fetch(downtime_id, now=now)
        except DowntimeReadError:
            await store.ask_failed(downtime_id, asked_at=now)
            unanswered.append(downtime_id)
            continue
        if answer is None:
            await store.apply(not_known_any_more(item.downtime, asked_at=now))
            gone.append(downtime_id)
            continue
        await store.apply(answer)
        if answer.ended:
            ended.append(downtime_id)
    return DowntimeReadReport(
        outcome=DowntimeReadOutcome.READ,
        listed=len(active.downtimes),
        unreadable=active.unreadable,
        ends_recovered=tuple(ended),
        gone=tuple(gone),
        asked_without_answer=tuple(unanswered),
        given_up=given_up,
    )


def _should_be_listed(downtime: ProviderDowntime, now: datetime) -> bool:
    """Razorpay's list leaves out what is only planned."""
    return downtime.status is not DowntimeStatus.SCHEDULED or downtime.begins_at <= now


async def load_own_signals(
    session: AsyncSession, *, now: datetime, account_id: str | None = None
) -> tuple[OwnSignal, ...]:
    """The outages that our detector measured and that still count. Read only.

    One reason of failure across methods is no outage of a rail, so that scope is left out.
    """
    query = select(RevenueIncident).where(
        incident_counts_at(now),
        RevenueIncident.scope != IncidentScope.ERROR_SIGNATURE.value,
    )
    if account_id is not None:
        query = query.where(
            RevenueIncident.account_id.is_(None) | (RevenueIncident.account_id == account_id)
        )
    signals = []
    for item in await session.scalars(query.order_by(RevenueIncident.first_detected_at)):
        method, _, bank = item.dimension_value.partition(":")
        whole = item.scope == IncidentScope.GLOBAL.value
        signals.append(
            OwnSignal(
                incident_id=str(item.id),
                method=None if whole else method,
                bank=bank or None if item.scope == IncidentScope.BANK.value else None,
                severity=IncidentSeverity(item.severity),
                evidence_kind=EvidenceKind(item.evidence_kind),
                first_seen_at=item.first_detected_at,
                last_seen_at=item.last_detected_at,
                account_id=item.account_id,
            )
        )
    return tuple(signals)
