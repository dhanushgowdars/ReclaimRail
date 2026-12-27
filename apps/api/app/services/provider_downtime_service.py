"""Keeps the record of Razorpay's downtimes right, also when an event never came.

The event is the fast way and the read is the safe one. A lost "resolved" is found because an
open record is missing from Razorpay's list of active downtimes; it is then asked for by its ID.
A read that fails changes nothing: silence never means that an outage is over. It does not keep
an outage alive either, because a record that nobody confirms stops counting after 15 minutes.

Nothing here pauses or releases a recovery. ``provider_downtime_store`` keeps the records. The
worker reads Razorpay's list only when the owner allows it (``downtime_reads_enabled``).
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace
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
from app.integrations.razorpay.orders import RazorpayProviderFailureKind
from app.services.recovery_incident_context import incident_counts_at

READ_EVERY: Final = timedelta(minutes=5)
LONGEST_PAUSE: Final = timedelta(hours=1)
# After this many bad reads in a row a person sees it. The reads go on once an hour.
BAD_READS_UNTIL_A_PERSON_SEES_IT: Final = 6
MOST_READS_BY_ID: Final = 10
# About eight hours with growing pauses. Then a person has to look.
MOST_ASKS: Final = 12


def _pause_after(times: int) -> timedelta:
    """5, 10, 20, 40 and then 60 minutes."""
    doublings = min(max(times, 1) - 1, 5)
    return min(READ_EVERY * (1 << doublings), LONGEST_PAUSE)


@dataclass(frozen=True, slots=True)
class StoredDowntime:
    downtime: ProviderDowntime
    # Reads by ID that brought no end, since the last event or list that named this downtime.
    # Stored with the record. Without an answer and with a "still going on" are counted alike:
    # either way the list and the record contradict each other.
    asks: int = 0
    last_asked_at: datetime | None = None

    @property
    def given_up(self) -> bool:
        """Nobody asks any more. It is not over: the record stays unconfirmed for a person."""
        return self.asks >= MOST_ASKS

    def due(self, now: datetime) -> bool:
        return not self.given_up and (
            self.last_asked_at is None or now >= self.last_asked_at + _pause_after(self.asks)
        )


@dataclass(frozen=True, slots=True)
class DowntimeReadState:
    """The stored pace and health of the reads for one shop. It survives a restart."""

    next_read_at: datetime | None = None
    last_success_at: datetime | None = None
    failures_in_a_row: int = 0
    last_failure: str | None = None
    # Lists in a row that held an entry which we could not use.
    incomplete_in_a_row: int = 0
    # Open records about which nobody asks any more.
    given_up: tuple[str, ...] = ()

    @property
    def needs_person(self) -> bool:
        return bool(self.given_up) or (
            max(self.failures_in_a_row, self.incomplete_in_a_row)
            >= BAD_READS_UNTIL_A_PERSON_SEES_IT
        )

    def after_success(self, now: datetime) -> "DowntimeReadState":
        return replace(
            self,
            next_read_at=now + READ_EVERY,
            last_success_at=now,
            failures_in_a_row=0,
            last_failure=None,
        )

    def after_failure(self, now: datetime, kind: str) -> "DowntimeReadState":
        failures = self.failures_in_a_row + 1
        return replace(
            self,
            next_read_at=now + _pause_after(failures),
            failures_in_a_row=failures,
            last_failure=kind,
        )


class DowntimeStore(Protocol):
    """Everything belongs to one shop and one origin. The tables come with the shared schema."""

    async def read_state(self) -> DowntimeReadState: ...

    async def save_read_state(self, state: DowntimeReadState) -> None: ...

    async def apply(self, heard: ProviderDowntime) -> NoticeEffect:
        """A notice of an event or of the list: ``apply_notice`` under the lock of the downtime.

        Unless it is ignored, it clears ``asks``. A notice of another shop raises ``ValueError``.
        """
        ...

    async def not_over(self) -> Sequence[StoredDowntime]:
        """Every record for which ``downtime.ended`` is false."""
        ...

    async def asked(
        self, downtime_id: str, *, asked_at: datetime, answer: ProviderDowntime | None
    ) -> None:
        """A read by ID: ``apply_notice`` if there is an answer, and always one more ask."""
        ...


class DowntimeReader(Protocol):
    async def fetch_active(self, *, now: datetime) -> ActiveDowntimes: ...

    async def fetch(self, downtime_id: str, *, now: datetime) -> ProviderDowntime | None: ...


class DowntimeReadOutcome(StrEnum):
    READ = "read"
    NOT_DUE = "not_due"
    # No usable answer. No record was changed.
    NO_USABLE_ANSWER = "no_usable_answer"


@dataclass(frozen=True, slots=True)
class DowntimeReadReport:
    outcome: DowntimeReadOutcome
    listed: int = 0
    # Entries of the list that we could not read, or that belong to another shop.
    unusable: int = 0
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
        return DowntimeReadReport(
            DowntimeReadOutcome.NOT_DUE, given_up=state.given_up, needs_person=state.needs_person
        )
    active: ActiveDowntimes | None = None
    try:
        active = await reader.fetch_active(now=now)
        failure = RazorpayProviderFailureKind.MALFORMED_RESPONSE
    except DowntimeReadError as error:
        failure = error.kind
    if active is None or (active.unreadable and not active.downtimes):
        # A list of which nothing can be read is no better than no list.
        state = state.after_failure(now, failure.value)
        await store.save_read_state(state)
        return DowntimeReadReport(
            DowntimeReadOutcome.NO_USABLE_ANSWER,
            unusable=active.unreadable if active is not None else 0,
            given_up=state.given_up,
            needs_person=state.needs_person,
        )
    # Before anything else, so that a crash below never makes the reads come faster.
    state = state.after_success(now)
    await store.save_read_state(state)
    unusable, listed = active.unreadable, set()
    for downtime in active.downtimes:
        try:
            await store.apply(downtime)
        except ValueError:
            # One entry that does not fit must not stop the others.
            unusable += 1
        listed.add(downtime.downtime_id)

    missing = [
        item
        for item in await store.not_over()
        if item.downtime.downtime_id not in listed and _should_be_listed(item.downtime, now)
    ]
    to_ask = sorted(
        (item for item in missing if item.due(now)),
        # Whoever was never asked comes first, then whoever waited longest.
        key=lambda item: (
            item.last_asked_at is not None,
            item.last_asked_at or item.downtime.begins_at,
            item.downtime.downtime_id,
        ),
    )
    ended: list[str] = []
    gone: list[str] = []
    unanswered: list[str] = []
    given_up = {item.downtime.downtime_id for item in missing if item.given_up}
    for item in to_ask[:MOST_READS_BY_ID]:
        downtime_id = item.downtime.downtime_id
        try:
            answer = await reader.fetch(downtime_id, now=now)
            if answer is None:
                answer = not_known_any_more(item.downtime, asked_at=now)
                gone.append(downtime_id)
            await store.asked(downtime_id, asked_at=now, answer=answer)
        except (DowntimeReadError, ValueError):
            await store.asked(downtime_id, asked_at=now, answer=None)
            unanswered.append(downtime_id)
            answer = None
        if answer is None or not answer.ended:
            if item.asks + 1 >= MOST_ASKS:
                given_up.add(downtime_id)
        elif answer.gone_at is None:
            ended.append(downtime_id)
    state = replace(
        state,
        incomplete_in_a_row=state.incomplete_in_a_row + 1 if unusable else 0,
        given_up=tuple(sorted(given_up)),
    )
    await store.save_read_state(state)
    return DowntimeReadReport(
        outcome=DowntimeReadOutcome.READ,
        listed=len(active.downtimes),
        unusable=unusable,
        ends_recovered=tuple(ended),
        gone=tuple(gone),
        asked_without_answer=tuple(unanswered),
        given_up=state.given_up,
        needs_person=state.needs_person,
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
