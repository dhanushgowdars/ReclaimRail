"""Current payment-rail incident context for bounded recovery decisions.

An incident can begin after a recovery case is opened.  Provider actions must
therefore re-check the active rail state rather than relying only on the
incident identifier captured when the case was created.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final
from uuid import UUID

from sqlalchemy import and_, case, desc, false, func, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.core.config import get_settings
from app.db.models.incident import RevenueIncident, RevenueIncidentStatus
from app.db.models.payment import PaymentAttempt
from app.db.models.recovery import RecoveryCase
from app.db.models.webhook import WebhookEvent
from app.domain.incidents import IncidentSeverity
from app.domain.incidents.downtime import NoticeOrigin
from app.domain.incidents.lifecycle import WINDOWS_AN_OUTAGE_COUNTS, EvidenceKind
from app.domain.recovery import DEFAULT_RECOVERY_POLICY

ACTIVE_INCIDENT_STATUSES = frozenset(
    {
        RevenueIncidentStatus.OPEN.value,
        RevenueIncidentStatus.INVESTIGATING.value,
        RevenueIncidentStatus.MITIGATING.value,
    },
)


# Payments that our own tests made up. Razorpay is never asked about them.
SIMULATED_SOURCES = ("controlled_synthetic", "synthetic_test_fixture")
_ENTITY = WebhookEvent.payload["payload"]["payment"]["entity"]


def bank_of_event() -> ColumnElement[str | None]:
    """The bank Razorpay names: of the account for netbanking, of the card for cards."""
    return func.lower(
        func.coalesce(
            func.nullif(_ENTITY["bank"].astext, ""),
            func.nullif(_ENTITY["card"]["issuer"].astext, ""),
        )
    )


def simulated_event() -> ColumnElement[bool]:
    source = func.lower(func.btrim(WebhookEvent.payload["reclaimrail_evidence_source"].astext))
    return func.coalesce(source.in_(SIMULATED_SOURCES), False)


@dataclass(frozen=True, slots=True)
class Rail:
    """Which way one payment took, as far as Razorpay told us."""

    shop: str | None = None
    bank: str | None = None
    simulated: bool = False


async def load_rail(session: AsyncSession, *, payment_attempt_id: UUID) -> Rail:
    row = (
        await session.execute(
            select(PaymentAttempt.account_id, bank_of_event(), simulated_event())
            .join(WebhookEvent, WebhookEvent.id == PaymentAttempt.state_webhook_event_id)
            .where(PaymentAttempt.id == payment_attempt_id),
        )
    ).one_or_none()
    return Rail(*row) if row is not None else Rail()


def incident_concerns(rail: Rail, *, method: str | None) -> ColumnElement[bool]:
    """Whether an outage concerns a payment. What we do not know is not ruled out.

    An outage of one shop never reaches another shop, and one made of invented payments never
    reaches a real purchase.
    """
    row = RevenueIncident
    named = (method or "").strip().casefold()
    in_method = func.split_part(row.dimension_value, ":", 1) == named
    return and_(
        or_(row.account_id.is_(None), row.account_id == rail.shop) if rail.shop else true(),
        true() if rail.simulated else row.evidence_kind != EvidenceKind.SIMULATED_EVENTS.value,
        or_(
            row.scope == "global",
            and_(row.scope == "payment_method", row.dimension_value == named) if named else false(),
            and_(
                row.scope == "bank",
                in_method,
                true() if rail.bank is None else row.dimension_value == f"{named}:{rail.bank}",
            )
            if named
            else false(),
        ),
    )


def case_is_affected(incident: RevenueIncident) -> ColumnElement[bool]:
    """The same question from the other side, for queries that join a case and its payment."""
    method = func.lower(func.btrim(RecoveryCase.payment_method))
    named, _, bank = incident.dimension_value.partition(":")
    reach: ColumnElement[bool] = false()
    if incident.scope == "global":
        reach = true()
    elif incident.scope == "payment_method":
        reach = method == incident.dimension_value
    elif incident.scope == "bank":
        reach = and_(method == named, func.coalesce(bank_of_event(), bank) == bank)
    return and_(
        RecoveryCase.currency == incident.currency,
        or_(
            RecoveryCase.source_incident_id == incident.id,
            and_(
                reach,
                or_(
                    PaymentAttempt.account_id.is_(None),
                    PaymentAttempt.account_id == incident.account_id,
                )
                if incident.account_id is not None
                else true(),
                simulated_event()
                if incident.evidence_kind == EvidenceKind.SIMULATED_EVENTS.value
                else true(),
            ),
        ),
    )


def incident_counts_at(moment: datetime) -> ColumnElement[bool]:
    """The same rule as ``counts_until``, for queries."""
    row = RevenueIncident
    return and_(
        row.status.in_(ACTIVE_INCIDENT_STATUSES),
        or_(
            row.current_window_end >= moment,
            and_(
                row.current_window_end <= row.last_detected_at,
                row.current_window_end
                + WINDOWS_AN_OUTAGE_COUNTS * (row.current_window_end - row.current_window_start)
                >= moment,
            ),
        ),
    )


@dataclass(frozen=True, slots=True)
class ActiveRecoveryIncidentContext:
    # An incident of our own detector, or the stored record of a notice from Razorpay.
    incident_id: UUID
    severity: IncidentSeverity
    scope: str
    dimension_value: str
    evidence_kind: EvidenceKind = EvidenceKind.UNVERIFIED
    # Set for a notice from Razorpay.
    notice_origin: NoticeOrigin | None = None

    @property
    def own_incident_id(self) -> UUID | None:
        """For the source of a case, which is always an incident of our own."""
        return self.incident_id if self.notice_origin is None else None

    @property
    def stops_recovery(self) -> bool:
        return self.severity in DEFAULT_RECOVERY_POLICY.circuit_breaker_severities


_RANK: Final = {severity: rank for rank, severity in enumerate(IncidentSeverity)}


def _severity_rank() -> ColumnElement[int]:
    return case(
        (RevenueIncident.severity == IncidentSeverity.CRITICAL.value, 4),
        (RevenueIncident.severity == IncidentSeverity.HIGH.value, 3),
        (RevenueIncident.severity == IncidentSeverity.MEDIUM.value, 2),
        else_=1,
    )


async def load_active_recovery_incident_context(
    session: AsyncSession,
    *,
    source_incident_id: UUID | None,
    currency: str,
    payment_method: str | None,
    payment_attempt_id: UUID | None = None,
    as_of: datetime | None = None,
) -> ActiveRecoveryIncidentContext | None:
    """Return the strongest active outage relevant to this recovery case.

    A stored source incident is retained as evidence, while global, method and
    bank incidents are evaluated dynamically for every decision.

    Two sources: our own detector, and Razorpay's notices if a switch that is off lets them count.
    Neither can take back what the other one says, so a second source only adds caution. Every
    place that plans, approves, sends or shows a way to pay asks here.
    """
    moment = as_of or datetime.now(UTC)
    own = await load_own_incident_context(
        session,
        source_incident_id=source_incident_id,
        currency=currency,
        payment_method=payment_method,
        payment_attempt_id=payment_attempt_id,
        as_of=moment,
    )
    if (
        payment_attempt_id is None
        or not get_settings().provider_outage_pause_enabled
        or (own is not None and own.stops_recovery)
    ):
        return own
    # Here and not above: that file needs this one.
    from app.services.payment_outage_notices import load_payment_notices, strongest_notice

    notices = await load_payment_notices(
        session, payment_attempt_id=payment_attempt_id, as_of=moment
    )
    told = strongest_notice(notices)
    if told is None or (own is not None and _RANK[own.severity] >= _RANK[told.severity]):
        return own
    return ActiveRecoveryIncidentContext(
        incident_id=told.record_id,
        severity=told.severity,
        scope=told.scope,
        dimension_value=told.affects,
        notice_origin=told.downtime.origin,
    )


async def load_own_incident_context(
    session: AsyncSession,
    *,
    source_incident_id: UUID | None,
    currency: str,
    payment_method: str | None,
    payment_attempt_id: UUID | None,
    as_of: datetime,
) -> ActiveRecoveryIncidentContext | None:
    """Only what our own detector found, whatever Razorpay says about it."""
    rail = (
        await load_rail(session, payment_attempt_id=payment_attempt_id)
        if payment_attempt_id is not None
        else Rail()
    )
    relevant_match = incident_concerns(rail, method=payment_method)
    if source_incident_id is not None:
        relevant_match = or_(RevenueIncident.id == source_incident_id, relevant_match)

    result = await session.execute(
        select(RevenueIncident)
        .where(
            incident_counts_at(as_of),
            RevenueIncident.currency == currency,
            relevant_match,
        )
        .order_by(desc(_severity_rank()), desc(RevenueIncident.last_detected_at))
        .limit(1),
    )
    incident = result.scalar_one_or_none()
    if incident is None:
        return None

    return ActiveRecoveryIncidentContext(
        incident_id=incident.id,
        severity=IncidentSeverity(incident.severity),
        scope=incident.scope,
        dimension_value=incident.dimension_value,
        evidence_kind=EvidenceKind(incident.evidence_kind),
    )
