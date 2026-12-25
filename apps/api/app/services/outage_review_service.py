"""One outage and every recovery that it concerns, on one page. Reading only.

A person can understand a whole outage at once. Money is still released purchase by purchase:
there is no way here to approve, start or change anything.
"""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.db.models.incident import (
    IncidentDetectionObservation,
    IncidentEvent,
    RecoveryResumption,
    RevenueIncident,
)
from app.db.models.payment import PaymentAttempt
from app.db.models.recovery import RecoveryApproval, RecoveryApprovalStatus, RecoveryCase
from app.db.models.recovery_decision import RecoveryDecisionRecord
from app.db.models.webhook import WebhookEvent
from app.domain.incidents.lifecycle import EVIDENCE_LABELS, EvidenceKind, counts_until
from app.services.outage_resumption import OPEN_CASES, incident_stops_recovery
from app.services.recovery_incident_context import (
    ACTIVE_INCIDENT_STATUSES,
    case_is_affected,
    incident_counts_at,
)

MOST_OUTAGES: Final = 100
MOST_CASES: Final = 200
MOST_EVENTS: Final = 200
OutageState = Literal["active", "ended", "all"]


class OutageNotFoundError(LookupError):
    pass


@dataclass(frozen=True, slots=True)
class OutageView:
    id: UUID
    # active, evidence_too_old (nobody recorded the end yet) or ended.
    state: str
    pauses_recovery: bool
    evidence_kind: str
    label: str
    scope: str
    affects: str
    # None: seen at several shops, or the shop is not known.
    account_id: str | None
    extent: str | None
    severity: str
    currency: str
    first_detected_at: datetime
    last_bad_window_start: datetime
    last_bad_window_end: datetime
    counts_until: datetime
    ended_at: datetime | None
    ended_because: str | None
    total_attempts: int
    failed_attempts: int
    failure_rate: float
    usual_failure_rate: float
    revenue_at_risk_minor: int
    confidence: float
    reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class OutageCaseView:
    recovery_case_id: UUID
    purchase_id: UUID | None
    amount_minor: int
    currency: str
    status: str
    opened_at: datetime
    # What the rules said last about this case. None: nothing is on record yet.
    intervention: str | None
    hold: str | None
    holds: tuple[str, ...]
    required_approval: tuple[str, ...]
    reconsider_at: datetime | None
    # Its place after the outage. None: not planned, or the outage is not over.
    step: int | None
    turn_at: datetime | None
    # A request that waits for a person. Each one is decided alone.
    approval_id: UUID | None
    approval_expires_at: datetime | None


@dataclass(frozen=True, slots=True)
class ResumptionStepView:
    step: int
    release_at: datetime
    cases: int


@dataclass(frozen=True, slots=True)
class OutageReview:
    outage: OutageView
    comparison: dict[str, object] | None
    history: tuple[IncidentEvent, ...]
    windows: tuple[IncidentDetectionObservation, ...]
    steps: tuple[ResumptionStepView, ...]
    cases: tuple[OutageCaseView, ...]
    # All of them, also when the list is cut.
    case_count: int
    # The price of these purchases. It is neither lost nor recovered money.
    waiting_minor: int
    # Counted over the listed cases.
    by_intervention: dict[str, int]
    by_hold: dict[str, int]
    approvals_waiting: int
    # Never true. A change here would need its own decision by the owner.
    can_be_approved_together: bool = False


def _view(incident: RevenueIncident, now: datetime) -> OutageView:
    until = counts_until(
        window_start=incident.current_window_start,
        window_end=incident.current_window_end,
        detected_at=incident.last_detected_at,
    )
    is_open = incident.status in ACTIVE_INCIDENT_STATUSES
    active = is_open and now <= until
    comparison = _comparison(incident)
    extent = comparison.get("extent") if comparison is not None else None
    return OutageView(
        id=incident.id,
        state="active" if active else "evidence_too_old" if is_open else "ended",
        pauses_recovery=active and incident_stops_recovery(incident),
        evidence_kind=incident.evidence_kind,
        label=EVIDENCE_LABELS[EvidenceKind(incident.evidence_kind)],
        scope=incident.scope,
        affects=incident.dimension_value,
        account_id=incident.account_id,
        extent=str(extent) if extent is not None else None,
        severity=incident.severity,
        currency=incident.currency,
        first_detected_at=incident.first_detected_at,
        last_bad_window_start=incident.current_window_start,
        last_bad_window_end=incident.current_window_end,
        counts_until=until,
        ended_at=incident.resolved_at,
        ended_because=incident.resolution_reason,
        total_attempts=incident.total_attempts,
        failed_attempts=incident.failed_attempts,
        failure_rate=incident.failure_rate,
        usual_failure_rate=incident.baseline_failure_rate,
        revenue_at_risk_minor=incident.revenue_at_risk_minor,
        confidence=incident.confidence,
        reasons=tuple(incident.reason_codes),
    )


def _comparison(incident: RevenueIncident) -> dict[str, object] | None:
    found = incident.evidence.get("comparison")
    return dict(found) if isinstance(found, dict) else None


async def list_outages(
    session: AsyncSession, *, now: datetime, currency: str, state: OutageState, limit: int
) -> tuple[OutageView, ...]:
    counts = incident_counts_at(now)
    wanted = (
        select(RevenueIncident)
        .where(RevenueIncident.currency == currency.strip().upper())
        .order_by(RevenueIncident.last_detected_at.desc(), RevenueIncident.id)
        .limit(min(limit, MOST_OUTAGES))
    )
    if state == "active":
        wanted = wanted.where(counts)
    elif state == "ended":
        wanted = wanted.where(~counts)
    return tuple(_view(incident, now) for incident in await session.scalars(wanted))


async def _cases(
    session: AsyncSession, incident: RevenueIncident
) -> tuple[tuple[OutageCaseView, ...], int, int]:
    """The cases that waited, and while the outage lasts, those that wait now."""
    planned = select(RecoveryResumption.recovery_case_id).where(
        RecoveryResumption.incident_id == incident.id
    )
    concerned: ColumnElement[bool] = RecoveryCase.id.in_(planned)
    if incident.status in ACTIVE_INCIDENT_STATUSES:
        concerned = or_(concerned, RecoveryCase.status.in_(OPEN_CASES) & case_is_affected(incident))
    joined = (
        select(RecoveryCase, RecoveryResumption, RecoveryDecisionRecord)
        .join(PaymentAttempt, PaymentAttempt.id == RecoveryCase.payment_attempt_id)
        .join(WebhookEvent, WebhookEvent.id == PaymentAttempt.state_webhook_event_id)
        .outerjoin(
            RecoveryResumption,
            (RecoveryResumption.recovery_case_id == RecoveryCase.id)
            & (RecoveryResumption.incident_id == incident.id),
        )
        .outerjoin(
            RecoveryDecisionRecord,
            (RecoveryDecisionRecord.recovery_case_id == RecoveryCase.id)
            & RecoveryDecisionRecord.ended_at.is_(None),
        )
        .where(concerned)
    )
    ids = joined.with_only_columns(RecoveryCase.id, RecoveryCase.amount_minor).subquery()
    count, amount = (
        await session.execute(
            select(func.count(), func.coalesce(func.sum(ids.c.amount_minor), 0)).select_from(ids)
        )
    ).one()
    rows = (
        await session.execute(
            joined.order_by(
                RecoveryResumption.position.asc().nulls_last(),
                RecoveryCase.opened_at,
                RecoveryCase.id,
            ).limit(MOST_CASES)
        )
    ).tuples()
    listed = list(rows)
    waiting = {
        approval.recovery_case_id: approval
        for approval in await session.scalars(
            select(RecoveryApproval)
            .where(
                RecoveryApproval.recovery_case_id.in_([case.id for case, _, _ in listed]),
                RecoveryApproval.status == RecoveryApprovalStatus.PENDING.value,
            )
            .order_by(RecoveryApproval.requested_at)
        )
    }
    views = []
    for case, place, decision in listed:
        approval = waiting.get(case.id)
        views.append(
            OutageCaseView(
                recovery_case_id=case.id,
                purchase_id=case.purchase_id,
                amount_minor=case.amount_minor,
                currency=case.currency,
                status=case.status,
                opened_at=case.opened_at,
                intervention=decision.intervention if decision is not None else None,
                hold=decision.hold if decision is not None else None,
                holds=tuple(decision.holds) if decision is not None else (),
                required_approval=(
                    tuple(decision.required_approval) if decision is not None else ()
                ),
                reconsider_at=decision.reconsider_at if decision is not None else None,
                step=place.step if place is not None else None,
                turn_at=place.release_at if place is not None else None,
                approval_id=approval.id if approval is not None else None,
                approval_expires_at=approval.expires_at if approval is not None else None,
            )
        )
    return tuple(views), int(count), int(amount)


async def load_outage_review(
    session: AsyncSession, *, incident_id: UUID, now: datetime
) -> OutageReview:
    incident = await session.get(RevenueIncident, incident_id)
    if incident is None:
        raise OutageNotFoundError(str(incident_id))
    history = await session.scalars(
        select(IncidentEvent)
        .where(IncidentEvent.incident_id == incident_id)
        .order_by(IncidentEvent.sequence_number.desc())
        .limit(MOST_EVENTS)
    )
    windows = await session.scalars(
        select(IncidentDetectionObservation)
        .where(IncidentDetectionObservation.incident_id == incident_id)
        .order_by(IncidentDetectionObservation.window_end.desc())
        .limit(MOST_EVENTS)
    )
    steps = await session.execute(
        select(RecoveryResumption.step, RecoveryResumption.release_at, func.count())
        .where(RecoveryResumption.incident_id == incident_id)
        .group_by(RecoveryResumption.step, RecoveryResumption.release_at)
        .order_by(RecoveryResumption.step)
    )
    cases, count, amount = await _cases(session, incident)
    return OutageReview(
        outage=_view(incident, now),
        comparison=_comparison(incident),
        history=tuple(reversed(history.all())),
        windows=tuple(reversed(windows.all())),
        steps=tuple(ResumptionStepView(*row) for row in steps.tuples()),
        cases=cases,
        case_count=count,
        waiting_minor=amount,
        by_intervention=dict(Counter(case.intervention or "not_decided" for case in cases)),
        by_hold=dict(Counter(case.hold for case in cases if case.hold is not None)),
        approvals_waiting=sum(case.approval_id is not None for case in cases),
    )


def money_at_risk_once(incidents: Sequence[RevenueIncident]) -> int:
    """Add up what outages put at risk without counting one payment twice.

    The same payments can belong to a bank, its method, every method, one shop and all shops.
    Where views overlap in a way that the totals cannot resolve, the larger one counts, so the
    result is a lower limit. Drills and made-up payments put no money at risk.
    """
    views: dict[str | None, list[RevenueIncident]] = {}
    for incident in incidents:
        if incident.evidence_kind not in {
            EvidenceKind.DRILL.value,
            EvidenceKind.SIMULATED_EVENTS.value,
        }:
            views.setdefault(incident.account_id, []).append(incident)

    def total(found: Sequence[RevenueIncident]) -> int:
        everywhere = [item for item in found if item.scope == "global"]
        if everywhere:
            return max(item.revenue_at_risk_minor for item in everywhere)
        methods = {item.dimension_value for item in found if item.scope == "payment_method"}
        return sum(
            item.revenue_at_risk_minor
            for item in found
            if item.scope != "bank" or item.dimension_value.partition(":")[0] not in methods
        )

    shared = total(views.pop(None, []))
    return max(shared, sum(total(found) for found in views.values()))
