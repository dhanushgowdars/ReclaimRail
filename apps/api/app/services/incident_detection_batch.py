"""One pass of the outage detector: read the payments once, compare every group, store each answer.

Groups are stored one by one, so a problem with one of them does not hide the others.
"""

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
)

from app.db.models.incident import RevenueIncident
from app.domain.incidents import IncidentDetectorPolicy, IncidentScope
from app.domain.incidents.cohorts import CohortComparer, CohortFinding, CohortKey
from app.domain.incidents.detector import (
    DEFAULT_INCIDENT_DETECTOR_POLICY,
)
from app.domain.incidents.lifecycle import (
    DEFAULT_LIFECYCLE_POLICY,
    EvidenceKind,
    LifecyclePolicy,
)
from app.services.incident_persistence import (
    IncidentPersistenceResult,
    end_stale_incidents,
    persist_incident_detection,
)
from app.services.incident_window_aggregator import (
    DEFAULT_BASELINE_WINDOW_COUNT,
    DEFAULT_WINDOW_SIZE,
    load_payment_outcomes,
    plan_windows,
)
from app.services.recovery_incident_context import ACTIVE_INCIDENT_STATUSES


@dataclass(frozen=True, slots=True)
class CohortResult:
    finding: CohortFinding
    persistence: IncidentPersistenceResult


@dataclass(frozen=True, slots=True)
class CohortFailure:
    # The kind of group. The shop is left out, because this is written to the log.
    group: str
    error_type: str
    error_message: str


@dataclass(frozen=True, slots=True)
class IncidentDetectionBatchResult:
    detector_run_id: UUID
    reference_time: datetime
    currency: str
    successful_results: tuple[CohortResult, ...]
    failures: tuple[CohortFailure, ...]
    # Drills that are over, and outages that no newer payment supports.
    stale_ended: int = field(default=0)

    @property
    def attempted(self) -> int:
        return len(self.successful_results) + len(
            self.failures,
        )

    @property
    def succeeded(self) -> int:
        return len(self.successful_results)

    @property
    def failed(self) -> int:
        return len(self.failures)


def normalize_payment_methods(
    payment_methods: Sequence[str],
) -> tuple[str, ...]:
    normalized_methods: list[str] = []
    seen: set[str] = set()

    for payment_method in payment_methods:
        normalized_method = payment_method.strip().casefold()

        if not normalized_method:
            raise ValueError(
                "Payment methods cannot contain empty values",
            )

        if normalized_method in seen:
            continue

        seen.add(normalized_method)
        normalized_methods.append(normalized_method)

    if not normalized_methods:
        raise ValueError(
            "At least one payment method is required",
        )

    return tuple(normalized_methods)


async def load_watched_groups(session: AsyncSession, *, currency: str) -> tuple[CohortKey, ...]:
    """Outages that the detector opened and that are not over. A drill has its own end."""
    rows = await session.execute(
        select(
            RevenueIncident.scope,
            RevenueIncident.dimension_value,
            RevenueIncident.account_id,
            RevenueIncident.evidence_kind,
        ).where(
            RevenueIncident.status.in_(ACTIVE_INCIDENT_STATUSES),
            RevenueIncident.currency == currency,
            RevenueIncident.evidence_kind.in_(
                (EvidenceKind.PROVIDER_EVENTS.value, EvidenceKind.SIMULATED_EVENTS.value)
            ),
        ),
    )
    return tuple(
        CohortKey(
            IncidentScope(scope), value, shop, simulated=kind == EvidenceKind.SIMULATED_EVENTS.value
        )
        for scope, value, shop, kind in rows.tuples()
    )


async def run_incident_detection_batch(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    payment_methods: Sequence[str],
    currency: str,
    reference_time: datetime,
    detector_run_id: UUID | None = None,
    window_size: timedelta = DEFAULT_WINDOW_SIZE,
    baseline_window_count: int = DEFAULT_BASELINE_WINDOW_COUNT,
    settle: timedelta = timedelta(0),
    policy: IncidentDetectorPolicy = (DEFAULT_INCIDENT_DETECTOR_POLICY),
    lifecycle_policy: LifecyclePolicy = DEFAULT_LIFECYCLE_POLICY,
) -> IncidentDetectionBatchResult:
    normalized_methods = normalize_payment_methods(
        payment_methods,
    )
    normalized_currency = currency.strip().upper()

    if len(normalized_currency) != 3:
        raise ValueError(
            "Currency must be a three-letter code",
        )

    resolved_run_id = detector_run_id or uuid4()
    plan = plan_windows(
        reference_time - settle,
        window_size=window_size,
        baseline_window_count=baseline_window_count,
    )

    async with session_factory() as session:
        outcomes = await load_payment_outcomes(
            session, payment_methods=normalized_methods, currency=normalized_currency, plan=plan
        )
        watched = await load_watched_groups(session, currency=normalized_currency)

    successful_results: list[CohortResult] = []
    failures: list[CohortFailure] = []

    for finding in CohortComparer(outcomes, plan, policy).compare(watched):
        try:
            async with session_factory() as session, session.begin():
                persistence = await persist_incident_detection(
                    session,
                    detector_run_id=resolved_run_id,
                    metrics=finding.metrics,
                    baseline=finding.baseline,
                    decision=finding.decision,
                    currency=normalized_currency,
                    detected_at=reference_time,
                    comparison=finding.comparison,
                    policy=lifecycle_policy,
                )

            successful_results.append(CohortResult(finding, persistence))

        except asyncio.CancelledError:
            raise

        except Exception as error:
            failures.append(
                CohortFailure(
                    group=f"{finding.key.scope.value}:{finding.key.value}",
                    error_type=type(error).__name__,
                    error_message=str(error),
                ),
            )

    # Last, so that the newest window could still keep an outage alive.
    async with session_factory() as session, session.begin():
        stale_ended = await end_stale_incidents(
            session, now=reference_time, policy=lifecycle_policy
        )

    return IncidentDetectionBatchResult(
        detector_run_id=resolved_run_id,
        reference_time=reference_time,
        currency=normalized_currency,
        successful_results=tuple(successful_results),
        failures=tuple(failures),
        stale_ended=stale_ended,
    )
