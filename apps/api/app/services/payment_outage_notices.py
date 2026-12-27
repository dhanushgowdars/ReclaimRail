"""Razorpay's notices about the way that one payment took (AR-09).

The question here is about now: is there an outage of exactly this bank, network or app, as far as
Razorpay says? A notice that nobody confirmed for a while no longer counts, so silence never holds
a customer for ever, and no notice never means that nothing is wrong.

Read only. Whether a notice may hold a recovery back stands in `recovery_incident_context.py`.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.payment import PaymentAttempt, PaymentStateTransition
from app.db.models.purchase import Purchase
from app.db.models.webhook import WebhookEvent
from app.domain.incidents import IncidentSeverity
from app.domain.incidents.downtime import (
    DowntimeState,
    Match,
    PaymentRail,
    ProviderDowntime,
    match_payment,
)
from app.domain.recovery import DEFAULT_RECOVERY_POLICY
from app.integrations.razorpay.downtimes import rail_of_payment
from app.services.provider_downtime_store import load_downtime_records
from app.services.recovery_incident_context import SIMULATED_SOURCES

_RANK: Final = {severity: rank for rank, severity in enumerate(IncidentSeverity)}


@dataclass(frozen=True, slots=True)
class PaymentNotice:
    """An outage that goes on now and may concern this way to pay."""

    record_id: UUID
    downtime: ProviderDowntime
    # Not sure: the method fits, but the payment does not tell its bank, network or app.
    match: Match
    missing: tuple[str, ...]

    @property
    def severity(self) -> IncidentSeverity:
        return IncidentSeverity(self.downtime.severity.value)

    @property
    def scope(self) -> str:
        """In the words of our own incidents, as exact as these words allow."""
        return "bank" if self.downtime.instrument.bank_code else "payment_method"

    @property
    def affects(self) -> str:
        bank = self.downtime.instrument.bank_code
        return f"{self.downtime.method}:{bank}" if bank else self.downtime.method

    @property
    def stops_recovery(self) -> bool:
        """The same limit as for an incident of our own. What is not sure stops nothing."""
        return (
            self.match is Match.SAME_INSTRUMENT
            and self.severity in DEFAULT_RECOVERY_POLICY.circuit_breaker_severities
        )


def payment_entity(payload: Mapping[str, object]) -> Mapping[str, object]:
    found: object = payload
    for name in ("payload", "payment", "entity"):
        found = found.get(name) if isinstance(found, dict) else None
    return found if isinstance(found, dict) else {}


def made_up(payload: Mapping[str, object]) -> bool:
    source = payload.get("reclaimrail_evidence_source")
    return isinstance(source, str) and source.strip().casefold() in SIMULATED_SOURCES


def payment_rail(attempt: PaymentAttempt, events: Sequence[WebhookEvent]) -> PaymentRail:
    """The event that tells most. An answer of the API names no bank, so it is not enough."""
    rails = [
        rail_of_payment(
            payment_entity(event.payload),
            account_id=attempt.account_id,
            simulated=made_up(event.payload),
        )
        for event in events
    ]
    if not rails:
        return PaymentRail(method=attempt.method, account_id=attempt.account_id)
    best = max(rails, key=lambda rail: len(rail.instrument.named))
    return PaymentRail(
        method=best.method or attempt.method,
        instrument=best.instrument,
        account_id=attempt.account_id,
        simulated=any(rail.simulated for rail in rails),
    )


async def load_payment_notices(
    session: AsyncSession, *, payment_attempt_id: UUID, as_of: datetime
) -> tuple[PaymentNotice, ...]:
    """What counts for this payment at this moment, the most serious first."""
    attempt = await session.get(PaymentAttempt, payment_attempt_id)
    if attempt is None:
        return ()
    account_id = attempt.account_id
    if account_id is None and attempt.purchase_id is not None:
        account_id = await session.scalar(
            select(Purchase.account_id).where(Purchase.id == attempt.purchase_id)
        )
    if account_id is None:
        # A notice belongs to one shop, and this payment does not say which.
        return ()
    going_on = [
        (record_id, downtime)
        for record_id, downtime in await load_downtime_records(
            session, since=as_of, until=as_of, account_id=account_id
        )
        if downtime.state_at(as_of) is DowntimeState.ACTIVE
    ]
    if not going_on:
        return ()
    events = await session.scalars(
        select(WebhookEvent)
        .join(PaymentStateTransition, PaymentStateTransition.webhook_event_id == WebhookEvent.id)
        .where(
            PaymentStateTransition.payment_attempt_id == attempt.id,
            PaymentStateTransition.processed_at <= as_of,
        )
        .order_by(PaymentStateTransition.event_created_at, PaymentStateTransition.id)
    )
    rail = payment_rail(attempt, events.all())
    found = []
    for record_id, downtime in going_on:
        match, missing = match_payment(downtime, rail)
        if match is not Match.NONE:
            found.append(PaymentNotice(record_id, downtime, match, missing))
    return tuple(
        sorted(found, key=lambda item: (item.stops_recovery, _RANK[item.severity]), reverse=True)
    )


def strongest_notice(notices: Sequence[PaymentNotice]) -> PaymentNotice | None:
    """The one that may count for a decision: only for exactly this way to pay."""
    return next((item for item in notices if item.match is Match.SAME_INSTRUMENT), None)
