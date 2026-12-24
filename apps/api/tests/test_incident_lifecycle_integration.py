"""When an outage starts to count, when it ends, and when links are allowed again."""

from collections.abc import AsyncIterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.db.models.incident import IncidentDetectionObservation, RevenueIncident
from app.domain.incidents import (
    IncidentDetectionOutcome,
    IncidentScope,
    PaymentWindowMetrics,
    build_baseline_profile,
    detect_payment_degradation,
)
from app.domain.incidents.lifecycle import counts_until
from app.services.incident_persistence import IncidentPersistenceResult, persist_incident_detection
from app.services.recovery_incident_context import load_active_recovery_incident_context

BEGIN = datetime(2026, 8, 24, 10, tzinfo=UTC)
LENGTH = timedelta(minutes=5)
BAD, GOOD, FEW = (100, 40), (100, 5), (3, 0)


@dataclass
class Rail:
    """One payment method, seen in windows of five minutes."""

    sessions: async_sessionmaker[AsyncSession]
    method: str

    def window(self, index: int, total: int, failed: int) -> PaymentWindowMetrics:
        return PaymentWindowMetrics(
            scope=IncidentScope.PAYMENT_METHOD,
            dimension_value=self.method,
            window_start=BEGIN + index * LENGTH,
            window_end=BEGIN + (index + 1) * LENGTH,
            total_attempts=total,
            failed_attempts=failed,
            total_amount_minor=total * 50_000,
            failed_amount_minor=failed * 20_000,
        )

    async def see(self, index: int, seen: tuple[int, int]) -> IncidentPersistenceResult:
        baseline = build_baseline_profile(
            [self.window(i, 100, failed) for i, failed in enumerate([4, 5, 6, 5, 5, 4, 6, 5])]
        )
        metrics = self.window(index, *seen)
        async with self.sessions.begin() as session:
            return await persist_incident_detection(
                session,
                detector_run_id=uuid4(),
                metrics=metrics,
                baseline=baseline,
                decision=detect_payment_degradation(metrics, baseline),
                # A real detector sees a window only after it ended.
                detected_at=metrics.window_end + timedelta(seconds=30),
            )

    async def stops(self, minutes: float) -> bool:
        """Whether a customer of this method is protected at that minute."""
        async with self.sessions() as session:
            found = await load_active_recovery_incident_context(
                session,
                source_incident_id=None,
                currency="INR",
                payment_method=self.method,
                as_of=BEGIN + timedelta(minutes=minutes),
            )
        return found is not None and found.stops_recovery

    async def incidents(self) -> list[RevenueIncident]:
        async with self.sessions() as session:
            return list(
                await session.scalars(
                    select(RevenueIncident)
                    .where(RevenueIncident.dimension_value == self.method)
                    .order_by(RevenueIncident.first_detected_at)
                )
            )


@pytest_asyncio.fixture
async def rail() -> AsyncIterator[Rail]:
    url = get_settings().database_url
    if url is None or not url.get_secret_value():
        pytest.skip("Database URL is not configured")
    engine = create_async_engine(url.get_secret_value())
    rail = Rail(async_sessionmaker(engine, expire_on_commit=False), f"upi-{uuid4().hex[:12]}")
    try:
        yield rail
    finally:
        async with rail.sessions.begin() as session:
            for table in (IncidentDetectionObservation, RevenueIncident):
                await session.execute(delete(table).where(table.dimension_value == rail.method))
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_detected_outage_protects_customers_although_its_window_has_ended(
    rail: Rail,
) -> None:
    """Every guard used to ask for a window that is still open, so only drills ever counted."""
    assert (await rail.see(20, BAD)).created_incident

    assert await rail.stops(105.5)
    assert await rail.stops(115)
    # Nothing was seen for two windows. That is no longer evidence of an outage.
    assert not await rail.stops(115.1)


@pytest.mark.asyncio
async def test_recovery_resumes_after_two_good_windows_in_a_row(rail: Rail) -> None:
    await rail.see(20, BAD)
    await rail.see(21, GOOD)
    assert await rail.stops(110.5)
    assert (await rail.incidents())[0].status == "open"

    result = await rail.see(22, GOOD)

    assert result.ended_incident
    assert not await rail.stops(110.5)
    (incident,) = await rail.incidents()
    assert (incident.status, incident.resolution_reason) == (
        "resolved",
        "recovered_in_good_windows",
    )


@pytest.mark.asyncio
async def test_a_bad_window_between_good_ones_keeps_the_outage(rail: Rail) -> None:
    for index, seen in ((20, BAD), (21, GOOD), (22, BAD), (23, GOOD)):
        await rail.see(index, seen)

    (incident,) = await rail.incidents()
    assert incident.status == "open"
    assert await rail.stops(120.5)


@pytest.mark.asyncio
async def test_windows_with_few_payments_do_not_show_a_recovery(rail: Rail) -> None:
    await rail.see(20, BAD)
    assert (await rail.see(21, FEW)).outcome is not IncidentDetectionOutcome.NORMAL
    await rail.see(22, FEW)
    assert (await rail.incidents())[0].status == "open"

    await rail.see(23, FEW)

    # It ends because the evidence is old, and the record does not call that a recovery.
    assert (await rail.incidents())[0].resolution_reason == "evidence_too_old"


@pytest.mark.asyncio
async def test_after_a_long_silence_it_is_another_outage(rail: Rail) -> None:
    await rail.see(20, BAD)
    result = await rail.see(40, BAD)

    assert result.created_incident and result.ended_incident
    first, second = await rail.incidents()
    assert (first.status, first.resolution_reason) == ("resolved", "evidence_too_old")
    assert second.status == "open"


@pytest.mark.parametrize(
    ("purchases", "outage"), [(1, False), (2, False), (3, True), (40, True), (None, True)]
)
def test_one_customer_who_tries_again_and_again_is_no_outage(
    purchases: int | None, outage: bool
) -> None:
    rail = Rail(None, "upi")  # type: ignore[arg-type]
    baseline = build_baseline_profile([rail.window(i, 100, 5) for i in range(8)])
    metrics = replace(rail.window(20, *BAD), failed_purchases=purchases)

    decision = detect_payment_degradation(metrics, baseline)

    assert (decision.outcome is IncidentDetectionOutcome.INCIDENT) is outage


def test_a_drill_names_its_own_end() -> None:
    end = BEGIN + timedelta(minutes=30)
    assert counts_until(window_start=BEGIN, window_end=end, detected_at=BEGIN) == end
    assert counts_until(window_start=BEGIN, window_end=end, detected_at=end) == (
        end + timedelta(minutes=60)
    )
