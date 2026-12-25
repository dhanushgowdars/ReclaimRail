"""After an outage: who waits, who goes first, and whose outage it was. On a real database."""

import asyncio
from collections import Counter
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, update

from app.db.models.incident import (
    IncidentDetectionObservation,
    IncidentEvent,
    RecoveryResumption,
    RevenueIncident,
)
from app.db.models.payment import PaymentAttempt
from app.db.models.recovery import RecoveryActionStatus, RecoveryCase
from app.db.models.webhook import WebhookEvent
from app.domain.incidents import (
    IncidentScope,
    IncidentSeverity,
    PaymentWindowMetrics,
    build_baseline_profile,
    detect_payment_degradation,
)
from app.domain.incidents.lifecycle import LifecyclePolicy
from app.services.incident_persistence import (
    IncidentPersistenceResult,
    end_stale_incidents,
    persist_incident_detection,
)
from app.services.incident_test_drill_service import create_test_mode_incident_drill
from app.services.outage_resumption import join_resumption
from app.services.recovery_incident_context import load_active_recovery_incident_context
from app.services.recovery_limits import load_purchase_recovery_limits
from tests.test_purchase_recovery_integration import Shop, at, run_intake, shop  # noqa: F401

BAD, GOOD = (100, 60), (100, 3)
SMALL_STEPS = LifecyclePolicy(first_step=2, largest_step=4)


@dataclass
class Outages:
    """A payment method that only this test uses, and what the detector says about it."""

    shop: Shop
    method: str = field(default_factory=lambda: f"m{uuid4().hex[:12]}")
    cases: list[UUID] = field(default_factory=list)

    async def fail(self, name: str, minute: float, **extra: object) -> None:
        await self.shop.webhook(
            name,
            "failed",
            minute,
            order_id=f"order_{name}_{self.shop.order_id[-20:]}",
            extra={"method": self.method, **extra},
        )

    async def case(self, name: str, minute: float, **extra: object) -> UUID:
        await self.fail(name, minute, **extra)
        result = await self.shop.open_case(name, minute + 0.5)
        assert result.recovery_case is not None
        self.cases.append(result.recovery_case.id)
        return result.recovery_case.id

    async def see(
        self,
        window: int,
        seen: tuple[int, int],
        *,
        bank: str | None = None,
        account: str | None = None,
        simulated: bool = False,
        usual: tuple[int, ...] = (5,) * 8,
        policy: LifecyclePolicy = SMALL_STEPS,
    ) -> IncidentPersistenceResult:
        def metrics(index: int, total: int, failed: int) -> PaymentWindowMetrics:
            return PaymentWindowMetrics(
                scope=IncidentScope.BANK if bank else IncidentScope.PAYMENT_METHOD,
                dimension_value=f"{self.method}:{bank}" if bank else self.method,
                window_start=at(5 * index),
                window_end=at(5 * index + 5),
                total_attempts=total,
                failed_attempts=failed,
                total_amount_minor=total * 50_000,
                failed_amount_minor=failed * 20_000,
                failed_purchases=failed,
                shop=account,
                simulated=simulated,
            )

        baseline = build_baseline_profile(
            [metrics(i - 50, 100, failed) for i, failed in enumerate(usual)]
        )
        now = metrics(window, *seen)
        async with self.shop.sessions.begin() as session:
            return await persist_incident_detection(
                session,
                detector_run_id=uuid4(),
                metrics=now,
                baseline=baseline,
                decision=detect_payment_degradation(now, baseline),
                detected_at=at(5 * window + 6),
                policy=policy,
            )

    async def end(self, policy: LifecyclePolicy = SMALL_STEPS) -> UUID:
        """Bad from minute 0 to 5, good from 5 to 15. Recorded as over at minute 16."""
        await self.see(0, BAD)
        await self.see(1, GOOD)
        result = await self.see(2, GOOD, policy=policy)
        assert result.ended_incident and result.incident_id is not None
        return result.incident_id

    async def places(self, incident_id: UUID) -> list[RecoveryResumption]:
        async with self.shop.sessions() as session:
            return list(
                await session.scalars(
                    select(RecoveryResumption)
                    .where(RecoveryResumption.incident_id == incident_id)
                    .order_by(RecoveryResumption.position)
                )
            )

    async def events(self, incident_id: UUID) -> list[IncidentEvent]:
        async with self.shop.sessions() as session:
            return list(
                await session.scalars(
                    select(IncidentEvent)
                    .where(IncidentEvent.incident_id == incident_id)
                    .order_by(IncidentEvent.sequence_number)
                )
            )

    async def paused(self, case_id: UUID, minute: float) -> bool:
        async with self.shop.sessions() as session:
            case = await session.get_one(RecoveryCase, case_id)
            found = await load_active_recovery_incident_context(
                session,
                source_incident_id=None,
                currency="INR",
                payment_method=case.payment_method,
                payment_attempt_id=case.payment_attempt_id,
                as_of=at(minute),
            )
        return found is not None and found.stops_recovery

    async def decision(self, case_id: UUID, minute: float) -> tuple[str, object]:
        plan = await self.shop.replan(case_id, minute)
        (action, *_) = plan.actions
        return action.action_type, action.execute_after


@pytest_asyncio.fixture
async def rail(shop: Shop) -> AsyncIterator[Outages]:  # noqa: F811
    outages = Outages(shop)
    try:
        yield outages
    finally:
        async with shop.sessions.begin() as session:
            for table in (IncidentDetectionObservation, RevenueIncident):
                await session.execute(
                    delete(table).where(table.dimension_value.startswith(outages.method))
                )


@pytest.mark.asyncio
async def test_waiting_cases_start_in_growing_steps_and_never_all_at_once(rail: Outages) -> None:
    for number in range(12):
        await rail.case(f"c{number:02}", number / 4)

    incident_id = await rail.end()

    places = await rail.places(incident_id)
    assert [place.recovery_case_id for place in places] == rail.cases
    assert Counter(place.step for place in places) == {0: 2, 1: 4, 2: 4, 3: 2}
    assert {place.release_at for place in places if place.step == 2} == {at(16 + 20)}

    first, last = rail.cases[0], rail.cases[-1]
    assert (await rail.decision(first, 17))[0] == "create_payment_link"
    assert await rail.decision(last, 17) == ("wait", at(46))
    # Its turn does not permit anything by itself. The usual rules decide from then on.
    assert (await rail.decision(last, 46))[0] == "create_payment_link"


@pytest.mark.asyncio
async def test_a_link_planned_before_the_outage_also_waits_for_its_turn(rail: Outages) -> None:
    for name in ("x", "y"):
        await rail.case(name, 0)
    case_id = await rail.case("z", 1)
    action_id = await rail.shop.plan(case_id, 2)
    await rail.end()

    # The case is in the second step, which starts at minute 26.
    await rail.shop.send_link(action_id, 17)
    assert rail.shop.links.calls == []
    assert (await rail.shop.action(action_id)).status != RecoveryActionStatus.SUCCEEDED.value

    await rail.shop.send_link(await rail.shop.plan(case_id, 27), 28)
    assert rail.shop.links.calls == ["create"]


@pytest.mark.asyncio
async def test_a_new_outage_stops_the_steps_again(rail: Outages) -> None:
    case_id = await rail.case("a", 0)
    await rail.end()
    await rail.see(3, BAD)

    assert await rail.paused(case_id, 21)
    assert (await rail.decision(case_id, 21))[0] == "wait"


@pytest.mark.asyncio
async def test_the_history_says_why_recovery_paused_and_went_on(rail: Outages) -> None:
    await rail.case("a", 0)
    incident_id = await rail.end()

    events = await rail.events(incident_id)

    assert [(event.kind, event.effect) for event in events] == [
        ("opened", "pauses_recovery"),
        ("good_window", "keeps_pausing_recovery"),
        ("good_window", "keeps_pausing_recovery"),
        ("ended", "resumes_recovery_in_steps"),
        ("resumption_planned", "resumes_recovery_in_steps"),
    ]
    assert [event.reasons for event in events[1:4]] == [
        ["one_good_window_can_be_luck"],
        ["enough_good_windows_in_a_row"],
        ["recovered_in_good_windows"],
    ]
    assert events[4].details["cases"] == 1


@pytest.mark.asyncio
async def test_a_gap_between_good_windows_is_no_recovery(rail: Outages) -> None:
    result = await rail.see(0, BAD)
    await rail.see(1, GOOD)
    # Nothing was recorded for the window in between.
    await rail.see(3, GOOD)

    async with rail.shop.sessions() as session:
        incident = await session.get_one(RevenueIncident, result.incident_id)
    assert incident.resolution_reason == "evidence_too_old"


@pytest.mark.asyncio
async def test_an_older_window_is_recorded_and_changes_nothing(rail: Outages) -> None:
    await rail.see(3, BAD)
    await rail.see(4, GOOD)
    result = await rail.see(2, BAD)

    assert result.incident_id is not None
    events = await rail.events(result.incident_id)
    assert (events[-1].kind, events[-1].reasons) == (
        "older_window",
        ["a_newer_window_is_already_known"],
    )
    assert (await rail.see(5, GOOD)).ended_incident


@pytest.mark.asyncio
async def test_a_case_that_opens_late_joins_the_queue_once(rail: Outages) -> None:
    for name in ("a", "b"):
        await rail.case(name, 0)
    incident_id = await rail.end()
    # Failed in the outage, opened a minute after its end. Step 0 is full.
    late = [await rail.case(f"late{number}", 3) for number in range(5)]

    # Two workers at once, and each looks at every case.
    await asyncio.gather(
        *(
            join_resumption(
                rail.shop.sessions, recovery_case_ids=late, now=at(17), policy=SMALL_STEPS
            )
            for _ in range(2)
        ),
        return_exceptions=False,
    )

    places = await rail.places(incident_id)
    assert Counter(place.step for place in places) == {0: 2, 1: 4, 2: 1}
    assert [place.position for place in places] == list(range(7))
    assert len({place.recovery_case_id for place in places}) == 7


@pytest.mark.asyncio
async def test_intake_gives_a_late_case_its_turn_before_it_plans(rail: Outages) -> None:
    for number in range(5):
        await rail.case(f"c{number}", 0)
    await rail.end(LifecyclePolicy())
    await rail.fail("late", 4)

    await run_intake(rail.shop, 20)

    attempt = await rail.shop.attempt("late")
    async with rail.shop.sessions() as session:
        case = await session.scalar(
            select(RecoveryCase).where(RecoveryCase.payment_attempt_id == attempt.id)
        )
        assert case is not None
        limits = await load_purchase_recovery_limits(
            session, purchase_id=case.purchase_id, account_id=rail.shop.account_id
        )
    assert limits.outage_resume_at == at(26)


@pytest.mark.asyncio
async def test_two_workers_end_one_outage_once(rail: Outages) -> None:
    for number in range(4):
        await rail.case(f"c{number}", 0)
    await rail.see(0, BAD)
    await rail.see(1, GOOD)

    async def close() -> int:
        async with rail.shop.sessions.begin() as session:
            return await end_stale_incidents(session, now=at(16), policy=SMALL_STEPS)

    results = await asyncio.gather(rail.see(2, GOOD), rail.see(2, GOOD), close(), close())

    incident_id = (
        next(
            item.incident_id
            for item in results
            if isinstance(item, IncidentPersistenceResult) and item.incident_id
        )
        or (await rail.see(1, GOOD)).incident_id
    )
    assert incident_id is not None
    assert len(await rail.places(incident_id)) == 4
    kinds = Counter(event.kind for event in await rail.events(incident_id))
    assert (kinds["ended"], kinds["resumption_planned"]) == (1, 1)


@pytest.mark.asyncio
async def test_the_outage_of_another_shop_pauses_and_queues_nobody_here(rail: Outages) -> None:
    case_id = await rail.case("a", 0)
    other = f"acc_other_{uuid4().hex}"
    for window, seen in ((0, BAD), (1, GOOD), (2, GOOD)):
        result = await rail.see(window, seen, account=other)
        assert not await rail.paused(case_id, 5 * window + 7)
    assert result.incident_id is not None
    assert await rail.places(result.incident_id) == []

    await rail.see(4, BAD, account=rail.shop.account_id)
    assert await rail.paused(case_id, 26)


@pytest.mark.asyncio
async def test_a_payment_of_an_unknown_shop_is_protected_by_every_outage(rail: Outages) -> None:
    case_id = await rail.case("a", 0)
    async with rail.shop.sessions.begin() as session:
        await session.execute(
            update(PaymentAttempt)
            .where(PaymentAttempt.id == (await rail.shop.attempt("a")).id)
            .values(account_id=None)
        )
    await rail.see(0, BAD, account=f"acc_other_{uuid4().hex}")

    assert await rail.paused(case_id, 7)


@pytest.mark.asyncio
async def test_a_bank_outage_leaves_customers_of_other_banks_alone(rail: Outages) -> None:
    hdfc = await rail.case("h", 0, bank="HDFC")
    icici = await rail.case("i", 0, bank="ICIC")
    nobody_knows = await rail.case("n", 0)
    for window, seen in ((0, BAD), (1, GOOD)):
        await rail.see(window, seen, bank="hdfc")
        paused = [await rail.paused(case, 5 * window + 7) for case in (hdfc, icici, nobody_knows)]
        assert paused == [True, False, True]

    result = await rail.see(2, GOOD, bank="hdfc")

    assert result.incident_id is not None
    places = await rail.places(result.incident_id)
    assert {place.recovery_case_id for place in places} == {hdfc, nobody_knows}


@pytest.mark.asyncio
async def test_made_up_payments_never_pause_a_real_purchase(rail: Outages) -> None:
    real, made_up = await rail.case("real", 0), await rail.case("fake", 0)
    attempt = await rail.shop.attempt("fake")
    async with rail.shop.sessions.begin() as session:
        event = await session.get_one(WebhookEvent, attempt.state_webhook_event_id)
        event.payload = {**event.payload, "reclaimrail_evidence_source": "controlled_synthetic"}

    result = await rail.see(0, BAD, simulated=True)

    assert not await rail.paused(real, 7)
    assert await rail.paused(made_up, 7)
    async with rail.shop.sessions() as session:
        incident = await session.get_one(RevenueIncident, result.incident_id)
    assert incident.evidence_kind == "simulated_events"

    await rail.see(1, GOOD, simulated=True)
    await rail.see(2, GOOD, simulated=True)
    assert [place.recovery_case_id for place in await rail.places(incident.id)] == [made_up]


@pytest.mark.asyncio
async def test_a_drill_ends_by_itself_and_says_that_it_was_one(rail: Outages) -> None:
    case_id = await rail.case("a", 0)
    async with rail.shop.sessions.begin() as session:
        drill = await create_test_mode_incident_drill(
            session,
            payment_method=rail.method,
            currency="INR",
            severity=IncidentSeverity.HIGH,
            duration_minutes=10,
            now=at(1),
        )
    assert await rail.paused(case_id, 5)

    # Over, but the end is not on record yet. Nobody knows whose turn it is, so the case waits.
    assert not await rail.paused(case_id, 12)
    assert (await rail.decision(case_id, 12))[0] == "wait"

    async with rail.shop.sessions.begin() as session:
        await end_stale_incidents(session, now=at(12), policy=SMALL_STEPS)

    async with rail.shop.sessions() as session:
        ended = await session.get_one(RevenueIncident, drill.id)
    assert (ended.evidence_kind, ended.resolution_reason) == ("drill", "drill_over")
    assert [event.kind for event in await rail.events(drill.id)] == [
        "opened",
        "ended",
        "resumption_planned",
    ]
    assert (await rail.decision(case_id, 13))[0] == "create_payment_link"


@pytest.mark.asyncio
async def test_a_stopped_detector_holds_nobody_back_for_long(rail: Outages) -> None:
    case_id = await rail.case("a", 0)
    await rail.see(0, BAD)

    # The evidence counts until minute 15, and an unrecorded end waits 15 minutes more.
    assert (await rail.decision(case_id, 29))[0] == "wait"
    assert (await rail.decision(case_id, 31))[0] == "create_payment_link"


@pytest.mark.asyncio
async def test_a_small_outage_that_paused_nobody_queues_nobody(rail: Outages) -> None:
    case_id = await rail.case("a", 0)
    # This method often has bad windows, so 22 of 100 is only a small outage.
    result = await rail.see(0, (100, 22), usual=(2, 12, 2, 12, 7, 2, 12, 7))
    assert result.created_incident and result.incident_id is not None
    assert not await rail.paused(case_id, 7)
    await rail.see(1, GOOD)
    await rail.see(2, GOOD)

    assert await rail.places(result.incident_id) == []
    events = await rail.events(result.incident_id)
    assert {event.effect for event in events} == {"recovery_continues"}


def test_steps_are_longer_than_a_window_so_that_a_new_problem_is_seen_first() -> None:
    assert LifecyclePolicy().step_every > timedelta(minutes=5)
