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
    BAD_READS_UNTIL_A_PERSON_SEES_IT,
    LONGEST_PAUSE,
    MOST_ASKS,
    MOST_READS_BY_ID,
    READ_EVERY,
    DowntimeReadOutcome,
    DowntimeReadReport,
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

    async def asked(
        self, downtime_id: str, *, asked_at: datetime, answer: ProviderDowntime | None
    ) -> None:
        known = self.records[downtime_id]
        record = known.downtime if answer is None else apply_notice(known.downtime, answer)[0]
        self.records[downtime_id] = StoredDowntime(record, known.asks + 1, asked_at)

    def one(self, name: str = "down_1") -> ProviderDowntime:
        return self.records[name].downtime


@dataclass
class Provider:
    active: list[ProviderDowntime] = field(default_factory=list)
    by_id: dict[str, ProviderDowntime | None | DowntimeReadError] = field(default_factory=dict)
    silent: bool = False
    unreadable: int = 0
    calls: list[str] = field(default_factory=list)

    async def fetch_active(self, *, now: datetime) -> ActiveDowntimes:
        self.calls.append("list")
        if self.silent:
            raise SILENT
        return ActiveDowntimes(
            tuple(replace(item, confirmed_at=now) for item in self.active), self.unreadable
        )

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

    assert report.outcome is DowntimeReadOutcome.NO_USABLE_ANSWER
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
    assert report.needs_person and store.state.failures_in_a_row >= BAD_READS_UNTIL_A_PERSON_SEES_IT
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


async def follow(store: MemoryStore, provider: Provider, *, hours: int) -> DowntimeReadReport:
    """The worker for some hours, at its normal pace."""
    for minute in range(5, hours * 60 + 1, 5):
        report = await read_downtimes(provider, store, now=at(minute))
    return report


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", [SILENT, notice()], ids=["silent", "still going on"])
async def test_asking_by_id_has_a_growing_pause_and_an_end(
    answer: ProviderDowntime | DowntimeReadError,
) -> None:
    store, provider = await with_open(), Provider(by_id={"down_1": answer})
    await follow(store, provider, hours=2)
    assert provider.calls.count("down_1") <= 6, "5, 10, 20, 40 and 60 minutes apart"

    report = await follow(store, provider, hours=24)
    assert provider.calls.count("down_1") == MOST_ASKS
    assert report.given_up == ("down_1",) and report.needs_person and store.state.needs_person
    assert store.one().state_at(at(24 * 60)) is DowntimeState.UNCONFIRMED
    assert not store.one().ended, "a person decides, not the silence"

    early = await read_downtimes(provider, store, now=at(24 * 60 + 1))
    assert early.outcome == "not_due" and early.given_up == ("down_1",) and early.needs_person

    # A new notice is new information, so it is asked for again when needed.
    await store.apply(notice(24 * 60 + 2, DowntimeStatus.UPDATED))
    provider.by_id["down_1"] = notice(24 * 60 + 3, DowntimeStatus.RESOLVED, ends=24 * 60 + 3)
    report = await read_downtimes(provider, store, now=at(24 * 60 + 5))
    assert report.ends_recovered == ("down_1",) and not store.state.needs_person


@pytest.mark.asyncio
async def test_old_contradictions_never_hide_a_newer_lost_end() -> None:
    names = [f"down_{number:02}" for number in range(MOST_READS_BY_ID)]
    store = await with_open(*names)
    await store.apply(notice(2, name="newer", begins=2))
    provider = Provider(by_id={name: notice(name=name) for name in names})
    provider.by_id["newer"] = notice(3, DowntimeStatus.RESOLVED, name="newer", begins=2, ends=3)
    await follow(store, provider, hours=1)
    assert store.one("newer").ends_at == at(3)


@pytest.mark.asyncio
async def test_one_entry_of_another_shop_does_not_stop_the_others() -> None:
    store = await with_open()
    provider = Provider(active=[notice(account=None), notice(name="down_2")])
    report = await follow(store, provider, hours=1)
    assert report.unusable == 1 and store.one("down_2").state_at(at(60)) is DowntimeState.ACTIVE
    assert store.one().account_id == "acc_1"
    assert report.needs_person, "a person sees that something is wrong here"

    provider.active = [notice(), notice(name="down_2")]
    assert not (await read_downtimes(provider, store, now=at(65))).needs_person


@pytest.mark.asyncio
async def test_a_list_that_nobody_can_read_is_a_failure() -> None:
    store, provider = await with_open(), Provider(unreadable=7)
    report = await read_downtimes(provider, store, now=at(5))
    assert (report.outcome, report.unusable) == (DowntimeReadOutcome.NO_USABLE_ANSWER, 7)
    assert store.state.last_failure == "malformed_response" and store.one() == notice()
    assert (await follow(store, provider, hours=10)).needs_person
    assert store.state.last_success_at is None and set(provider.calls) == {"list"}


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
