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
    CTE,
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
from app.db.models.purchase import Purchase, PurchasePaidSource
from app.db.models.recovery import RecoveryAction, RecoveryCase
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


# A payment on a link that we made for a purchase with a run of the Payment Lab. No answer says it.
_ON_OUR_LINK: Final = "on_our_link"


def _payments_on_our_links() -> Subquery:
    """Payments on our own links, for purchases that have a run of the Payment Lab.

    Everybody can write the ID of an action into a note, so the action must be of this purchase.
    """
    lab, link = aliased(PaymentAttempt), aliased(PaymentAttempt)
    return (
        select(link.id.label("payment_id"))
        .select_from(PaymentLabRun)
        .join(lab, lab.provider_order_id == PaymentLabRun.provider_order_id)
        .join(Purchase, Purchase.id == lab.purchase_id)
        .join(RecoveryCase, RecoveryCase.purchase_id == Purchase.id)
        .join(RecoveryAction, RecoveryAction.recovery_case_id == RecoveryCase.id)
        .join(link, link.purchase_id == Purchase.id)
        .where(
            or_(
                RecoveryAction.id == link.recovery_action_id,
                RecoveryAction.provider_order_id == link.provider_order_id,
                # Razorpay named this payment when we read the link.
                and_(
                    Purchase.paid_source == PurchasePaidSource.RECOVERY_LINK.value,
                    Purchase.paid_provider_payment_id == link.provider_payment_id,
                ),
            )
        )
        .distinct()
        .subquery("our_links")
    )


def _origin_of_event(our_links: Subquery) -> ColumnElement[str]:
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
        (our_links.c.payment_id.is_not(None), _ON_OUR_LINK),
        else_=EvidenceOrigin.PROVIDER_EVENTS.value,
    )


def _origins(subjects: Select[Any]) -> tuple[CTE, Subquery]:
    """Each subject, and every origin among the payments of its purchase."""
    # Read several times and computed once: a subject can be a whole total of the ledger.
    asked = subjects.cte("asked")
    own, joined, under = aliased(Purchase), aliased(Purchase), aliased(Purchase)
    # A join that is agreed counts, also while its payments are not moved yet.
    whole = (
        select(asked.c.key, func.coalesce(own.joined_into_id, own.id).label("purchase_id"))
        .join(own, own.id == asked.c.purchase_id)
        .cte("whole")
    )
    payments = union(
        select(whole.c.key, PaymentAttempt.id.label("payment_id")).join(
            PaymentAttempt, PaymentAttempt.purchase_id == whole.c.purchase_id
        ),
        select(whole.c.key, PaymentAttempt.id)
        .join(joined, joined.joined_into_id == whole.c.purchase_id)
        .join(PaymentAttempt, PaymentAttempt.purchase_id == joined.id),
        # A purchase that is being joined can have orders that are being joined into it.
        select(whole.c.key, PaymentAttempt.id)
        .join(joined, joined.joined_into_id == whole.c.purchase_id)
        .join(under, under.joined_into_id == joined.id)
        .join(PaymentAttempt, PaymentAttempt.purchase_id == under.id),
        select(asked.c.key, asked.c.payment_id).where(asked.c.payment_id.is_not(None)),
    ).subquery("payments")
    our_links = _payments_on_our_links()
    found = (
        select(
            payments.c.key,
            func.array_agg(distinct(_origin_of_event(our_links))).label("origins"),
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
        .outerjoin(our_links, our_links.c.payment_id == PaymentAttempt.id)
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
    found = set(stored or ())
    origins = {EvidenceOrigin(item) for item in found - {_ON_OUR_LINK}}
    # We made the link with the key of the run, so it is Test Mode as well. Any other order of the
    # shop says nothing about its mode.
    if _ON_OUR_LINK in found and EvidenceOrigin.RAZORPAY_TEST not in origins:
        origins.add(EvidenceOrigin.PROVIDER_EVENTS)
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
