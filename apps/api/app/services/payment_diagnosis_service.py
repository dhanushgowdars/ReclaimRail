"""Why the payments of one stored purchase failed. Read only.

It reads the payment events that we stored, because the attempt itself forgets its failure as soon
as a late success arrives. It asks nobody, writes nothing and decides nothing: no state of a
payment, no wait, no approval and no action comes from here.

One purchase, one shop. If a record of another shop is attached to it, nothing is returned.
"""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.payment import PaymentAttempt, PaymentStateTransition
from app.db.models.payment_truth import (
    PaymentEvidenceRecord,
    PaymentTruthReconciliationState,
    PaymentTruthSnapshotRecord,
)
from app.db.models.webhook import WebhookEvent
from app.domain.incidents.downtime import Match, PaymentRail, ProviderDowntime, match_payment
from app.domain.payments import PaymentState
from app.domain.payments.diagnosis import FinancialFacts
from app.domain.payments.sequence import (
    Attempt,
    OrderRead,
    OutageThen,
    PaymentSequence,
    ProviderRead,
    Report,
    SequenceDiagnosis,
    diagnose_sequence,
)
from app.domain.purchase_investigation.facts import ForeignEvidenceError
from app.domain.recovery.contracts import PaymentEvidenceSource
from app.integrations.razorpay.downtimes import rail_of_payment
from app.integrations.razorpay.error_catalog import diagnose_attempt
from app.integrations.sequence_diagnosis_task import ModelReading, SequenceReader
from app.services.order_registration_facts import load_registered_orders
from app.services.order_registration_service import ReviewReason
from app.services.purchase_evidence import (
    MAXIMUM_PAYMENTS,
    PurchaseTooLargeError,
    load_purchase_group,
)
from app.services.recovery_incident_context import SIMULATED_SOURCES
from app.services.recovery_limits import load_purchase_recovery_limits

# What Razorpay itself said, signed or as an answer to us.
_REPORT_SOURCES = {
    PaymentEvidenceSource.VERIFIED_WEBHOOK.value: "webhook",
    PaymentEvidenceSource.PROVIDER_PAYMENT_API.value: "provider_api",
    PaymentEvidenceSource.PROVIDER_ORDER_API.value: "provider_api",
}
_API_SOURCES = frozenset(
    source for source, name in _REPORT_SOURCES.items() if name == "provider_api"
)


@dataclass(frozen=True, slots=True)
class StoredSequence:
    """A purchase in the form that the rules read, and which records stand behind the labels."""

    sequence: PaymentSequence
    money: FinancialFacts | None
    # Our label to the stored record. Never part of a question to a model.
    records: Mapping[str, str] = field(repr=False)
    # At least one event was made up by our own tests. Such a diagnosis says nothing about Razorpay.
    simulated: bool = False


@dataclass(frozen=True, slots=True)
class PaymentDiagnosis:
    """The answer of the rules, and beside it what a model said. Only the first one counts."""

    diagnosis: SequenceDiagnosis
    records: Mapping[str, str] = field(repr=False)
    simulated: bool = False
    # None: nobody was to be asked.
    model: ModelReading | None = None


def _entity(payload: Mapping[str, object]) -> Mapping[str, object]:
    found: object = payload
    for name in ("payload", "payment", "entity"):
        found = found.get(name) if isinstance(found, dict) else None
    return found if isinstance(found, dict) else {}


def _text(entity: Mapping[str, object], name: str) -> str | None:
    value = entity.get(name)
    return value if isinstance(value, str) else None


def _simulated(payload: Mapping[str, object]) -> bool:
    source = payload.get("reclaimrail_evidence_source")
    return isinstance(source, str) and source.strip().casefold() in SIMULATED_SOURCES


def _rail(attempt: PaymentAttempt, events: Sequence[WebhookEvent]) -> PaymentRail:
    """The event that tells most. An answer of the API names no bank, so it is not enough."""
    rails = [
        rail_of_payment(
            _entity(event.payload),
            account_id=attempt.account_id,
            simulated=_simulated(event.payload),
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


def _name(downtime: ProviderDowntime) -> tuple[str | None, str, str]:
    return downtime.account_id, downtime.origin.value, downtime.downtime_id


async def _answered(
    session: AsyncSession, ids: Sequence[UUID], *, as_of: datetime
) -> dict[UUID, ProviderRead]:
    """Whether Razorpay was asked about each payment, and whether it answered."""
    reads = dict.fromkeys(ids, ProviderRead.NOT_ASKED)
    silent = {
        control.payment_attempt_id
        for control in await session.scalars(
            select(PaymentTruthReconciliationState).where(
                PaymentTruthReconciliationState.payment_attempt_id.in_(ids)
            )
        )
        if control.consecutive_failures > 0
        and control.last_attempt_at is not None
        and control.last_attempt_at <= as_of
    }
    answered = set()
    for item in await session.scalars(
        select(PaymentEvidenceRecord).where(
            PaymentEvidenceRecord.payment_attempt_id.in_(ids),
            or_(
                PaymentEvidenceRecord.source.in_(_API_SOURCES),
                # Written when Razorpay did not answer.
                PaymentEvidenceRecord.fact_name == "provider.available",
            ),
            PaymentEvidenceRecord.observed_at <= as_of,
            PaymentEvidenceRecord.verified,
        )
    ):
        if item.fact_name == "payment.status" and item.unavailable_reason is None:
            answered.add(item.payment_attempt_id)
        elif item.unavailable_reason is not None:
            silent.add(item.payment_attempt_id)
    return (
        reads
        | dict.fromkeys(silent, ProviderRead.NO_ANSWER)
        | dict.fromkeys(answered, ProviderRead.ANSWERED)
    )


async def load_payment_sequence(
    session: AsyncSession,
    *,
    purchase_id: UUID,
    as_of: datetime,
    downtimes: Sequence[ProviderDowntime] = (),
) -> StoredSequence:
    """Every known try and reported order of one purchase.

    ``as_of`` leaves out what we learned later. The state of a payment is always the current one.
    An order that nobody reported and that no payment names stays invisible, and the order of a
    recovery link is not shown as unread. ``downtimes`` are the stored notices for this shop.
    """
    if as_of.utcoffset() is None:
        raise ValueError("The moment of a diagnosis needs a time zone")
    purchases = await load_purchase_group(session, purchase_id)
    if not purchases:
        raise LookupError("There is no such purchase")
    root = next(item for item in purchases if item.joined_into_id is None)
    if any(item.account_id not in {None, root.account_id} for item in purchases):
        raise ForeignEvidenceError("Orders of two shops are joined in this purchase")
    attempts = tuple(
        await session.scalars(
            select(PaymentAttempt)
            .where(
                PaymentAttempt.purchase_id.in_([item.id for item in purchases]),
                PaymentAttempt.payment_created_at <= as_of,
            )
            .order_by(PaymentAttempt.payment_created_at, PaymentAttempt.provider_payment_id)
            .limit(MAXIMUM_PAYMENTS + 1)
            # A caller may have read them before somebody changed them.
            .execution_options(populate_existing=True)
        )
    )
    if len(attempts) > MAXIMUM_PAYMENTS:
        raise PurchaseTooLargeError("The purchase has more payments than can be diagnosed")
    if any(item.account_id not in {None, root.account_id} for item in attempts):
        raise ForeignEvidenceError("A payment of another shop is attached to this purchase")
    ids = [item.id for item in attempts]

    events: dict[UUID, list[tuple[PaymentStateTransition, WebhookEvent]]] = defaultdict(list)
    for transition, event in (
        await session.execute(
            select(PaymentStateTransition, WebhookEvent)
            .join(WebhookEvent, WebhookEvent.id == PaymentStateTransition.webhook_event_id)
            .where(
                PaymentStateTransition.payment_attempt_id.in_(ids),
                PaymentStateTransition.evidence_source.in_(_REPORT_SOURCES),
                PaymentStateTransition.processed_at <= as_of,
            )
            .order_by(PaymentStateTransition.event_created_at, PaymentStateTransition.id)
        )
    ).tuples():
        if event.account_id not in {None, root.account_id}:
            raise ForeignEvidenceError("An event of another shop is attached to this purchase")
        events[transition.payment_attempt_id].append((transition, event))

    reads = await _answered(session, ids, as_of=as_of)
    reports = await load_registered_orders(session, purchase_id=root.id)
    records: dict[str, str] = {}

    first_try: dict[str, datetime] = {}
    for item in attempts:
        if item.provider_order_id is not None:
            first_try.setdefault(item.provider_order_id, item.payment_created_at)
    # A shop may report an order later than the customer used it.
    made_at = {
        report.provider_order_id: min(
            report.registered_at, first_try.get(report.provider_order_id, report.registered_at)
        )
        for report in reports
        if report.registered_at <= as_of
        # Razorpay answered that this shop has no such order, so nobody can have tried on it.
        and report.review_reason != ReviewReason.ORDER_NOT_FOUND.value
    }
    closed_orders = {
        report.provider_order_id
        for report in reports
        if report.payments_checked_at is None and not report.open
    }
    read_orders = {
        report.provider_order_id
        for report in reports
        if report.payments_checked_at is not None and report.payments_checked_at <= as_of
    }
    read_orders |= {
        item.provider_order_id
        for item in attempts
        if item.provider_order_id is not None and reads[item.id] is ProviderRead.ANSWERED
    }
    orders, order_labels = [], {}
    known = first_try | made_at
    for number, order_id in enumerate(sorted(known, key=lambda name: (known[name], name)), start=1):
        label = order_labels[order_id] = f"order-{number}"
        records[label] = order_id
        orders.append(
            OrderRead(
                label, known[order_id], order_id in read_orders, closed=order_id in closed_orders
            )
        )

    tries, outages = [], []
    downtime_labels: dict[tuple[str | None, str, str], int] = {}
    if len({_name(item) for item in downtimes}) != len(downtimes):
        raise ValueError("Each stored downtime is given once")
    for number, item in enumerate(attempts, start=1):
        label = f"attempt-{number}"
        records[label] = item.provider_payment_id
        said: list[Report] = []
        for transition, event in events[item.id]:
            if transition.incoming_state != PaymentState.FAILED.value:
                continue
            name = f"{label}/report-{len(said) + 1}"
            records[name] = event.provider_event_id
            entity = _entity(event.payload)
            said.append(
                Report(
                    evidence_id=name,
                    source=_REPORT_SOURCES[transition.evidence_source],
                    reported_at=transition.event_created_at,
                    error_code=_text(entity, "error_code"),
                    error_reason=_text(entity, "error_reason"),
                    error_source=_text(entity, "error_source"),
                    error_step=_text(entity, "error_step"),
                )
            )
        tries.append(
            Attempt(
                label=label,
                made_at=item.payment_created_at,
                method=item.method,
                state=item.current_state,
                provider_read=reads[item.id],
                order=order_labels.get(item.provider_order_id or ""),
                reports=tuple(said),
            )
        )
        if not said:
            continue
        rail = _rail(item, [event for _, event in events[item.id]])
        for downtime in downtimes:
            match, _ = match_payment(downtime, rail)
            if match is Match.NONE or not downtime.covers(item.payment_created_at):
                continue
            place = downtime_labels.setdefault(_name(downtime), len(downtime_labels) + 1)
            name = f"{label}/downtime-{place}"
            records[name] = downtime.evidence_id
            outages.append(
                OutageThen(
                    evidence_id=name,
                    attempt=label,
                    severity=downtime.severity_at(item.payment_created_at).value,
                    same_instrument=match is Match.SAME_INSTRUMENT,
                )
            )
    sequence = PaymentSequence(tuple(tries), tuple(orders), tuple(outages))
    newest = sequence.newest_failed
    money = None
    if newest is not None:
        row = next(item for item in attempts if item.provider_payment_id == records[newest.label])
        money = await _money(session, row, account_id=root.account_id, as_of=as_of)
    simulated = any(_simulated(event.payload) for rows in events.values() for _, event in rows)
    return StoredSequence(sequence, money, records, simulated)


async def _money(
    session: AsyncSession, attempt: PaymentAttempt, *, account_id: str | None, as_of: datetime
) -> FinancialFacts:
    """Copied from the payment truth. A diagnosis only carries it along."""
    version = await session.scalar(
        select(PaymentTruthSnapshotRecord.version)
        .where(
            PaymentTruthSnapshotRecord.payment_attempt_id == attempt.id,
            PaymentTruthSnapshotRecord.resolved_at <= as_of,
        )
        .order_by(PaymentTruthSnapshotRecord.version.desc())
        .limit(1)
    )
    failure_class = None
    if attempt.current_state == PaymentState.FAILED.value:
        limits = await load_purchase_recovery_limits(
            session, purchase_id=attempt.purchase_id, account_id=account_id
        )
        failure_class = limits.failure_policy.classify(
            error_code=attempt.error_code,
            error_reason=attempt.error_reason,
            error_source=attempt.error_source,
            method=attempt.method,
        )
    return FinancialFacts(PaymentState(attempt.current_state), version, failure_class)


def diagnose_stored(stored: StoredSequence) -> PaymentDiagnosis:
    """The rules and Razorpay's documented reasons. No network and no model."""
    return PaymentDiagnosis(
        diagnose_sequence(stored.sequence, diagnose_attempt, money=stored.money),
        stored.records,
        stored.simulated,
    )


async def diagnose_with_reader(
    stored: StoredSequence, reader: SequenceReader | None
) -> PaymentDiagnosis:
    """The same answer, and beside it what a model says where the rules leave something open.

    It needs no session on purpose: a slow model must never hold a transaction open.
    """
    found = diagnose_stored(stored)
    if reader is None:
        return found
    reading = await reader.read(stored.sequence, found.diagnosis, diagnose_attempt)
    return replace(found, model=reading)


async def diagnose_purchase_payments(
    session: AsyncSession,
    *,
    purchase_id: UUID,
    as_of: datetime,
    downtimes: Sequence[ProviderDowntime] = (),
) -> PaymentDiagnosis:
    """Load and diagnose in one step, without a model."""
    return diagnose_stored(
        await load_payment_sequence(
            session, purchase_id=purchase_id, as_of=as_of, downtimes=downtimes
        )
    )
