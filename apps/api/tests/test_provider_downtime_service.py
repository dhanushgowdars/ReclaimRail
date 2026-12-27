"""A lost "resolved" is found again, and a silent provider changes nothing.

The store is kept in memory and the provider is made up. Neither is evidence about Razorpay.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

import pytest

from app.domain.incidents.downtime import (
    DowntimeState,
    DowntimeStatus,
    NoticeEffect,
    ProviderDowntime,
    apply_notice,
)
from app.integrations.razorpay.downtimes import ActiveDowntimes, DowntimeReadError
from app.integrations.razorpay.orders import RazorpayProviderFailureKind
from app.services.provider_downtime_service import (
    FAILURES_UNTIL_A_PERSON_SEES_IT,
    LONGEST_PAUSE,
    MOST_FAILED_ASKS,
    MOST_READS_BY_ID,
    READ_EVERY,
    DowntimeReadOutcome,
    DowntimeReadState,
    StoredDowntime,
    read_downtimes,
)
from tests.test_provider_downtimes import RESOLVED, at, notice

SILENT = DowntimeReadError(RazorpayProviderFailureKind.READ_TIMEOUT)


@dataclass
class MemoryStore:
    records: dict[str, StoredDowntime] = field(default_factory=dict)
    state: DowntimeReadState = DowntimeReadState()

    async def read_state(self) -> DowntimeReadState:
        return self.state

    async def save_read_state(self, state: DowntimeReadState) -> None:
        self.state = state

    async def apply(self, heard: ProviderDowntime) -> NoticeEffect:
        known = self.records.get(heard.downtime_id)
        record, effect = apply_notice(known.downtime if known else None, heard)
        if known is None or effect is not NoticeEffect.IGNORED:
            self.records[heard.downtime_id] = StoredDowntime(record)
        return effect

    async def not_over(self) -> Sequence[StoredDowntime]:
        return [item for item in self.records.values() if not item.downtime.ended]

    async def ask_failed(self, downtime_id: str, *, asked_at: datetime) -> None:
        known = self.records[downtime_id]
        self.records[downtime_id] = replace(
            known, failed_asks=known.failed_asks + 1, last_asked_at=asked_at
        )

    def one(self, name: str = "down_1") -> ProviderDowntime:
        return self.records[name].downtime


@dataclass
class Provider:
    active: list[ProviderDowntime] = field(default_factory=list)
    by_id: dict[str, ProviderDowntime | None | DowntimeReadError] = field(default_factory=dict)
    silent: bool = False
    calls: list[str] = field(default_factory=list)

    async def fetch_active(self, *, now: datetime) -> ActiveDowntimes:
        self.calls.append("list")
        if self.silent:
            raise SILENT
        return ActiveDowntimes(tuple(replace(item, confirmed_at=now) for item in self.active))

    async def fetch(self, downtime_id: str, *, now: datetime) -> ProviderDowntime | None:
        self.calls.append(downtime_id)
        answer = self.by_id.get(downtime_id)
        if isinstance(answer, DowntimeReadError):
            raise answer
        return replace(answer, confirmed_at=now) if answer is not None else None


async def with_open(*names: str) -> MemoryStore:
    store = MemoryStore()
    for name in names or ("down_1",):
        await store.apply(notice(name=name))
    return store


@pytest.mark.asyncio
async def test_a_lost_resolved_event_is_recovered_with_its_real_end() -> None:
    store = await with_open()
    report = await read_downtimes(Provider(by_id={"down_1": RESOLVED}), store, now=at(35))

    assert report.ends_recovered == ("down_1",)
    assert store.one().status is DowntimeStatus.RESOLVED and store.one().ends_at == at(29)
    assert store.one().state_at(at(35)) is DowntimeState.ENDED


@pytest.mark.asyncio
async def test_a_lost_started_event_is_recovered_too() -> None:
    store = MemoryStore()
    report = await read_downtimes(Provider(active=[notice()]), store, now=at(5))
    assert report.listed == 1 and store.one().state_at(at(6)) is DowntimeState.ACTIVE


@pytest.mark.asyncio
async def test_a_listed_downtime_stays_alive_as_long_as_it_is_confirmed() -> None:
    store, provider = await with_open(), Provider(active=[notice()])
    for minute in range(5, 65, 5):
        await read_downtimes(provider, store, now=at(minute))
        assert store.one().state_at(at(minute)) is DowntimeState.ACTIVE
    assert set(provider.calls) == {"list"}
    assert len(store.records) == 1 and store.one().evidence_id == notice().evidence_id


@pytest.mark.asyncio
async def test_silence_changes_no_record_and_the_effect_ends_by_itself() -> None:
    store, provider = await with_open(), Provider(silent=True)
    report = await read_downtimes(provider, store, now=at(5))

    assert report.outcome is DowntimeReadOutcome.PROVIDER_SILENT
    assert store.one() == notice()
    assert store.one().state_at(at(20)) is DowntimeState.UNCONFIRMED and not store.one().ended
    assert provider.calls == ["list"], "nothing is asked by ID when the list is silent"


@pytest.mark.asyncio
async def test_the_pace_is_stored_and_grows_until_a_person_sees_it() -> None:
    store, provider = MemoryStore(), Provider(silent=True)
    now, pauses = at(0), []
    for _ in range(8):
        report = await read_downtimes(provider, store, now=now)
        assert store.state.next_read_at is not None
        pauses.append(store.state.next_read_at - now)
        early = store.state.next_read_at - timedelta(seconds=1)
        assert (await read_downtimes(provider, store, now=early)).outcome == "not_due"
        now = store.state.next_read_at
    assert pauses[:5] == [timedelta(minutes=item) for item in (5, 10, 20, 40, 60)]
    assert max(pauses) == LONGEST_PAUSE and len(provider.calls) == 8
    assert report.needs_person and store.state.failures_in_a_row >= FAILURES_UNTIL_A_PERSON_SEES_IT
    assert store.state.last_failure == "read_timeout"

    provider.silent = False
    await read_downtimes(provider, store, now=now)
    assert store.state == DowntimeReadState(now + READ_EVERY, now)


@pytest.mark.asyncio
async def test_an_unknown_id_is_over_with_an_unknown_end() -> None:
    store = await with_open()
    report = await read_downtimes(Provider(), store, now=at(10))
    assert report.gone == ("down_1",)
    assert store.one().ended and store.one().ends_at is None and store.one().gone_at == at(10)
    assert store.one().status is DowntimeStatus.STARTED, "nobody told us that it was resolved"


@pytest.mark.asyncio
async def test_missing_in_the_list_but_still_going_on_is_not_over() -> None:
    store = await with_open()
    report = await read_downtimes(Provider(by_id={"down_1": notice()}), store, now=at(20))
    assert (report.ends_recovered, report.gone) == ((), ())
    assert store.one().state_at(at(21)) is DowntimeState.ACTIVE


@pytest.mark.asyncio
async def test_no_answer_by_id_never_ends_it_and_a_person_gets_it_at_the_end() -> None:
    store, provider = await with_open(), Provider(by_id={"down_1": SILENT})
    now = at(0)
    for _ in range(MOST_FAILED_ASKS):
        report = await read_downtimes(provider, store, now=now)
        assert report.asked_without_answer == ("down_1",) and not store.one().ended
        now += READ_EVERY
    report = await read_downtimes(provider, store, now=now)
    assert report.given_up == ("down_1",) and not store.one().ended
    assert provider.calls.count("down_1") == MOST_FAILED_ASKS
    # A new notice is new information, so it is asked for again when needed.
    await store.apply(notice(60, DowntimeStatus.UPDATED))
    assert not store.records["down_1"].given_up


@pytest.mark.asyncio
async def test_a_broken_one_never_takes_the_place_of_the_others() -> None:
    names = [f"down_{number:02}" for number in range(MOST_READS_BY_ID * 2)]
    store, provider = await with_open(*names), Provider(by_id=dict.fromkeys(names, SILENT))
    await read_downtimes(provider, store, now=at(5))
    await read_downtimes(provider, store, now=at(10))
    asked = [name for name in provider.calls if name != "list"]
    assert sorted(asked) == names, "each was asked once before any was asked twice"


@pytest.mark.asyncio
async def test_a_planned_downtime_is_only_looked_for_after_its_start() -> None:
    store, provider = MemoryStore(), Provider()
    await store.apply(notice(0, DowntimeStatus.SCHEDULED, begins=60))
    await read_downtimes(provider, store, now=at(5))
    assert provider.calls == ["list"] and not store.one().ended

    provider.by_id["down_1"] = notice(20, DowntimeStatus.CANCELLED, begins=60)
    report = await read_downtimes(provider, store, now=at(61))
    assert report.ends_recovered == ("down_1",)
    assert store.one().status is DowntimeStatus.CANCELLED
