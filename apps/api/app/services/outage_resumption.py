"""Bring recovery back in steps after an outage, and keep the history of the outage.

When an outage ends, every waiting case would start within minutes: many links, many messages, on
a rail that has only just recovered. Instead each case gets a place in a queue. A place only ever
makes a case wait. When its time has come, the usual rules, approvals and checks decide as always.
"""

from collections import Counter
from collections.abc import Collection, Sequence
from datetime import datetime, timedelta
from typing import Final
from uuid import UUID, uuid4

from sqlalchemy import case, func, insert, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.db.models.incident import (
    IncidentEvent,
    RecoveryResumption,
    RevenueIncident,
    RevenueIncidentStatus,
)
from app.db.models.payment import PaymentAttempt
from app.db.models.recovery import RecoveryCase
from app.db.models.webhook import WebhookEvent
from app.domain.incidents import IncidentSeverity
from app.domain.incidents.lifecycle import (
    DEFAULT_LIFECYCLE_POLICY,
    UNRECORDED_END_WAIT,
    IncidentEventKind,
    LifecyclePolicy,
    RecoveryEffect,
    counts_until,
)
from app.domain.recovery import DEFAULT_RECOVERY_POLICY, RecoveryCaseStatus
from app.services.recovery_incident_context import (
    ACTIVE_INCIDENT_STATUSES,
    case_is_affected,
    incident_concerns,
    load_rail,
)

STOPPING_SEVERITIES: Final = tuple(
    severity.value for severity in DEFAULT_RECOVERY_POLICY.circuit_breaker_severities
)
OPEN_CASES: Final = tuple(
    status.value
    for status in RecoveryCaseStatus
    if status
    not in {
        RecoveryCaseStatus.RECOVERED,
        RecoveryCaseStatus.EXHAUSTED,
        RecoveryCaseStatus.CANCELLED,
        RecoveryCaseStatus.ESCALATED,
    }
)
# Cases that open later than this after an outage are not part of its wave.
LATE_ARRIVALS: Final = timedelta(days=1)


def lifecycle_policy_of(settings: Settings) -> LifecyclePolicy:
    return LifecyclePolicy(
        good_windows_to_resume=settings.incident_good_windows_to_resume,
        first_step=settings.outage_resume_first_step_cases,
        largest_step=settings.outage_resume_largest_step_cases,
        step_every=timedelta(minutes=settings.outage_resume_step_minutes),
    )


def incident_stops_recovery(incident: RevenueIncident) -> bool:
    return IncidentSeverity(incident.severity) in DEFAULT_RECOVERY_POLICY.circuit_breaker_severities


async def add_incident_event(
    session: AsyncSession,
    incident: RevenueIncident,
    *,
    kind: IncidentEventKind,
    effect: RecoveryEffect,
    reasons: Sequence[str],
    details: dict[str, object],
    occurred_at: datetime,
) -> None:
    """Add to the history. The caller holds the lock of the incident."""
    last = await session.scalar(
        select(func.max(IncidentEvent.sequence_number)).where(
            IncidentEvent.incident_id == incident.id
        ),
    )
    session.add(
        IncidentEvent(
            incident_id=incident.id,
            sequence_number=(last or 0) + 1,
            kind=kind.value,
            effect=effect.value,
            reasons=list(reasons),
            details=details,
            occurred_at=occurred_at,
        ),
    )
    await session.flush()


async def plan_resumption(
    session: AsyncSession,
    incident: RevenueIncident,
    *,
    planned_at: datetime,
    policy: LifecyclePolicy = DEFAULT_LIFECYCLE_POLICY,
) -> int:
    """Give every open case that this outage concerned its turn. The caller holds the lock."""
    until = counts_until(
        window_start=incident.current_window_start,
        window_end=incident.current_window_end,
        detected_at=incident.last_detected_at,
    )
    # An outage found too late, or one too small to pause anything, held nobody back.
    if not incident_stops_recovery(incident) or until < incident.first_detected_at:
        return 0
    waits_longer = case(
        (RecoveryCase.next_action_at > planned_at + UNRECORDED_END_WAIT, 1), else_=0
    )
    cases = tuple(
        await session.scalars(
            select(RecoveryCase.id)
            .join(PaymentAttempt, PaymentAttempt.id == RecoveryCase.payment_attempt_id)
            .join(WebhookEvent, WebhookEvent.id == PaymentAttempt.state_webhook_event_id)
            .where(
                RecoveryCase.status.in_(OPEN_CASES),
                RecoveryCase.opened_at <= planned_at,
                case_is_affected(incident),
            )
            # Cases that wait for something else anyway do not take the first places.
            .order_by(waits_longer, RecoveryCase.opened_at, RecoveryCase.id),
        )
    )
    steps = [policy.step_of(position) for position in range(len(cases))]
    if cases:
        await session.execute(
            insert(RecoveryResumption),
            [
                {
                    "id": uuid4(),
                    "incident_id": incident.id,
                    "recovery_case_id": case_id,
                    "position": position,
                    "step": step,
                    "release_at": policy.release_at(planned_at, step),
                    "planned_at": planned_at,
                }
                for position, (case_id, step) in enumerate(zip(cases, steps, strict=True))
            ],
        )
    sizes = Counter(steps)
    await add_incident_event(
        session,
        incident,
        kind=IncidentEventKind.RESUMPTION_PLANNED,
        effect=RecoveryEffect.RESUMES_IN_STEPS if cases else RecoveryEffect.CONTINUES,
        reasons=["cases_go_on_in_steps" if cases else "no_case_was_waiting"],
        details={
            "cases": len(cases),
            "steps": [
                {
                    "step": step,
                    "cases": sizes[step],
                    "release_at": policy.release_at(planned_at, step).isoformat(),
                }
                for step in sorted(sizes)
            ],
        },
        occurred_at=planned_at,
    )
    return len(cases)


async def join_resumption(
    sessions: async_sessionmaker[AsyncSession],
    *,
    recovery_case_ids: Collection[UUID],
    now: datetime,
    policy: LifecyclePolicy = DEFAULT_LIFECYCLE_POLICY,
) -> int:
    """Give a turn to cases that opened after the end, although they failed in the outage.

    Without this they would all start at once. Called without any lock on a case: the end of an
    outage locks the incident first and the cases second, and so does this.
    """
    joined = 0
    for case_id in recovery_case_ids:
        async with sessions.begin() as session:
            row = (
                await session.execute(
                    select(RecoveryCase, PaymentAttempt.state_event_created_at)
                    .join(PaymentAttempt, PaymentAttempt.id == RecoveryCase.payment_attempt_id)
                    .where(RecoveryCase.id == case_id),
                )
            ).one_or_none()
            if row is None:
                continue
            recovery_case, failed_at = row
            rail = await load_rail(session, payment_attempt_id=recovery_case.payment_attempt_id)
            ended = await session.scalars(
                select(RevenueIncident)
                .where(
                    RevenueIncident.status == RevenueIncidentStatus.RESOLVED.value,
                    RevenueIncident.severity.in_(STOPPING_SEVERITIES),
                    RevenueIncident.resolved_at >= now - LATE_ARRIVALS,
                    RevenueIncident.resolved_at >= failed_at,
                    RevenueIncident.currency == recovery_case.currency,
                    incident_concerns(rail, method=recovery_case.payment_method),
                    select(IncidentEvent.id)
                    .where(
                        IncidentEvent.incident_id == RevenueIncident.id,
                        IncidentEvent.kind == IncidentEventKind.RESUMPTION_PLANNED.value,
                    )
                    .exists(),
                    ~select(RecoveryResumption.id)
                    .where(
                        RecoveryResumption.incident_id == RevenueIncident.id,
                        RecoveryResumption.recovery_case_id == case_id,
                    )
                    .exists(),
                )
                .order_by(RevenueIncident.id),
            )
            for incident in ended.all():
                length = incident.current_window_end - incident.current_window_start
                if incident.resolved_at is None or failed_at < incident.first_detected_at - (
                    2 * length
                ):
                    continue
                await session.execute(
                    select(RevenueIncident.id)
                    .where(RevenueIncident.id == incident.id)
                    .with_for_update(),
                )
                # Another worker may have given it a place while this one waited for the lock.
                if await _has_a_place(session, incident.id, case_id):
                    continue
                await _take_a_place(session, incident, case_id, now=now, policy=policy)
                joined += 1
    return joined


async def _has_a_place(session: AsyncSession, incident_id: UUID, case_id: UUID) -> bool:
    found = await session.scalar(
        select(RecoveryResumption.id).where(
            RecoveryResumption.incident_id == incident_id,
            RecoveryResumption.recovery_case_id == case_id,
        )
    )
    return found is not None


async def _take_a_place(
    session: AsyncSession,
    incident: RevenueIncident,
    case_id: UUID,
    *,
    now: datetime,
    policy: LifecyclePolicy,
) -> None:
    ended_at = incident.resolved_at
    assert ended_at is not None
    taken = Counter(
        await session.scalars(
            select(RecoveryResumption.step).where(RecoveryResumption.incident_id == incident.id)
        )
    )
    # The step that is running now, or the next one with room.
    step = max(0, (now - ended_at) // policy.step_every)
    while taken[step] >= policy.size_of(step):
        step += 1
    position = await session.scalar(
        select(func.max(RecoveryResumption.position)).where(
            RecoveryResumption.incident_id == incident.id
        )
    )
    release_at = policy.release_at(ended_at, step)
    session.add(
        RecoveryResumption(
            incident_id=incident.id,
            recovery_case_id=case_id,
            position=0 if position is None else position + 1,
            step=step,
            release_at=release_at,
            planned_at=now,
        ),
    )
    await add_incident_event(
        session,
        incident,
        kind=IncidentEventKind.JOINED_RESUMPTION,
        effect=RecoveryEffect.RESUMES_IN_STEPS,
        reasons=["the_payment_failed_in_the_outage_and_the_case_opened_later"],
        details={"cases": 1, "step": step, "release_at": release_at.isoformat()},
        occurred_at=now,
    )


async def load_outage_resume_at(session: AsyncSession, *, purchase_id: UUID) -> datetime | None:
    """Until when an outage that no longer counts still makes this purchase wait."""
    moments = []
    planned = await session.scalar(
        select(func.max(RecoveryResumption.release_at))
        .join(RecoveryCase, RecoveryCase.id == RecoveryResumption.recovery_case_id)
        .where(RecoveryCase.purchase_id == purchase_id),
    )
    if planned is not None:
        moments.append(planned)
    # An outage whose evidence ran out and whose end nobody has recorded yet.
    some_outage = await session.scalar(
        select(RevenueIncident.id)
        .where(
            RevenueIncident.status.in_(ACTIVE_INCIDENT_STATUSES),
            RevenueIncident.severity.in_(STOPPING_SEVERITIES),
        )
        .limit(1),
    )
    if some_outage is not None:
        cases = await session.scalars(
            select(RecoveryCase).where(RecoveryCase.purchase_id == purchase_id)
        )
        for recovery_case in cases.all():
            rail = await load_rail(session, payment_attempt_id=recovery_case.payment_attempt_id)
            for incident in await session.scalars(
                select(RevenueIncident).where(
                    RevenueIncident.status.in_(ACTIVE_INCIDENT_STATUSES),
                    RevenueIncident.severity.in_(STOPPING_SEVERITIES),
                    RevenueIncident.currency == recovery_case.currency,
                    or_(
                        RevenueIncident.id == recovery_case.source_incident_id,
                        incident_concerns(rail, method=recovery_case.payment_method),
                    ),
                ),
            ):
                moments.append(
                    counts_until(
                        window_start=incident.current_window_start,
                        window_end=incident.current_window_end,
                        detected_at=incident.last_detected_at,
                    )
                    + UNRECORDED_END_WAIT
                )
    return max(moments, default=None)
