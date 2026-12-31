"""Where the payments behind a case, a receipt or a total come from. Only stored facts are read.

The key that is configured today says nothing about yesterday's payments, so it is not asked. A
payment that Razorpay reported outside a run of the Payment Lab stays "Test Mode or live".
"""

from collections import Counter
from collections.abc import Collection, Iterable
from enum import StrEnum
from typing import Any, Final
from uuid import UUID

from sqlalchemy import (
    ColumnElement,
    Select,
    Subquery,
    and_,
    case,
    distinct,
    func,
    or_,
    select,
    union,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.db.models.payment import PaymentAttempt, PaymentStateTransition
from app.db.models.payment_lab import PaymentLabRun, PaymentLabRunProvenance
from app.db.models.purchase import Purchase
from app.db.models.recovery import RecoveryCase
from app.db.models.webhook import WebhookEvent
from app.domain.incidents.lifecycle import EvidenceKind
from app.domain.payments.reliability import PROVIDER_API_EVIDENCE_LABEL
from app.domain.recovery import PaymentEvidenceSource
from app.services.recovery_incident_context import simulated_event


class EvidenceOrigin(StrEnum):
    """The words of receipts (Payment Lab) and of outages, and two for what they leave open."""

    # Razorpay reported it, and the order was made by a Test Mode run of the Payment Lab.
    RAZORPAY_TEST = PaymentLabRunProvenance.RAZORPAY_TEST.value
    VERIFIED_REPLAY = PaymentLabRunProvenance.VERIFIED_REPLAY.value
    # Razorpay reported it. Nothing stored says whether in Test Mode or live.
    PROVIDER_EVENTS = EvidenceKind.PROVIDER_EVENTS.value
    # Made up by our own tests.
    SIMULATED_EVENTS = EvidenceKind.SIMULATED_EVENTS.value
    MIXED = "mixed"
    UNKNOWN = "unknown"


_MARKER: Final = WebhookEvent.payload["reclaimrail_evidence_source"].astext
_REPORTED_BY_RAZORPAY: Final = (
    PaymentEvidenceSource.VERIFIED_WEBHOOK.value,
    PaymentEvidenceSource.PROVIDER_PAYMENT_API.value,
)


def _origin_of_event() -> ColumnElement[str]:
    reported = and_(
        PaymentStateTransition.evidence_source.in_(_REPORTED_BY_RAZORPAY),
        or_(
            # A signed event has no mark. A mark that we do not know is no signature.
            ~WebhookEvent.payload.has_key("reclaimrail_evidence_source"),
            func.coalesce(_MARKER == PROVIDER_API_EVIDENCE_LABEL, False),
        ),
    )
    lab = PaymentLabRun.provenance
    return case(
        (simulated_event(), EvidenceOrigin.SIMULATED_EVENTS.value),
        (lab == EvidenceOrigin.VERIFIED_REPLAY.value, EvidenceOrigin.VERIFIED_REPLAY.value),
        (~reported, EvidenceOrigin.UNKNOWN.value),
        (lab == EvidenceOrigin.RAZORPAY_TEST.value, EvidenceOrigin.RAZORPAY_TEST.value),
        else_=EvidenceOrigin.PROVIDER_EVENTS.value,
    )


def _origins(subjects: Select[Any]) -> tuple[Subquery, Subquery]:
    """Each subject, and every origin among the payments of its purchase."""
    asked = subjects.subquery("asked")
    joined = aliased(Purchase)
    payments = union(
        select(asked.c.key, PaymentAttempt.id.label("payment_id")).join(
            PaymentAttempt, PaymentAttempt.purchase_id == asked.c.purchase_id
        ),
        # Orders that belong to the purchase and are not moved into it yet.
        select(asked.c.key, PaymentAttempt.id)
        .join(joined, joined.joined_into_id == asked.c.purchase_id)
        .join(PaymentAttempt, PaymentAttempt.purchase_id == joined.id),
        select(asked.c.key, asked.c.payment_id).where(asked.c.payment_id.is_not(None)),
    ).subquery("payments")
    found = (
        select(
            payments.c.key,
            func.array_agg(distinct(_origin_of_event())).label("origins"),
        )
        .join(PaymentAttempt, PaymentAttempt.id == payments.c.payment_id)
        .join(
            PaymentStateTransition,
            PaymentStateTransition.payment_attempt_id == PaymentAttempt.id,
        )
        .join(WebhookEvent, WebhookEvent.id == PaymentStateTransition.webhook_event_id)
        .outerjoin(
            PaymentLabRun, PaymentLabRun.provider_order_id == PaymentAttempt.provider_order_id
        )
        .group_by(payments.c.key)
        .subquery("found")
    )
    return asked, found


def together(origins: Iterable[EvidenceOrigin]) -> EvidenceOrigin | None:
    """One word for several. None: there was nothing to describe."""
    found = set(origins)
    if len(found) > 1:
        return EvidenceOrigin.MIXED
    return next(iter(found), None)


def _of_purchase(stored: Collection[str] | None) -> EvidenceOrigin:
    origins = {EvidenceOrigin(item) for item in stored or ()}
    if EvidenceOrigin.RAZORPAY_TEST in origins:
        # One purchase is paid with one key. If one of its orders is Test Mode, so is our link.
        origins.discard(EvidenceOrigin.PROVIDER_EVENTS)
    return together(origins) or EvidenceOrigin.UNKNOWN


def subjects_of_cases(case_ids: Collection[UUID]) -> Select[Any]:
    return select(
        RecoveryCase.id.label("key"),
        RecoveryCase.purchase_id.label("purchase_id"),
        RecoveryCase.payment_attempt_id.label("payment_id"),
    ).where(RecoveryCase.id.in_(case_ids))


async def load_origins(session: AsyncSession, subjects: Select[Any]) -> dict[UUID, EvidenceOrigin]:
    """The origin of each subject, in one query. ``subjects``: key, purchase_id, payment_id."""
    asked, found = _origins(subjects)
    rows = await session.execute(
        select(asked.c.key, found.c.origins).outerjoin(found, found.c.key == asked.c.key)
    )
    return {key: _of_purchase(origins) for key, origins in rows.tuples()}


async def count_origins(session: AsyncSession, subjects: Select[Any]) -> Counter[EvidenceOrigin]:
    """How many subjects there are of each origin."""
    asked, found = _origins(subjects)
    rows = await session.execute(
        select(found.c.origins, func.count())
        .select_from(asked)
        .outerjoin(found, found.c.key == asked.c.key)
        .group_by(found.c.origins)
    )
    counted: Counter[EvidenceOrigin] = Counter()
    for origins, count in rows.tuples():
        counted[_of_purchase(origins)] += count
    return counted
