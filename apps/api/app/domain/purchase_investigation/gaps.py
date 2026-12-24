"""What is missing, old or contradictory about a purchase, found by rules before any model runs.

An investigation has to deal with every gap: read the stored evidence that bears on it, or say
that it stays open. Some gaps cannot be closed by reading, because the answer is not in our
records yet. Those must be said. A gap never disappears because a model is confident.
"""

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from app.domain.customer_messages.claims import PAID_KINDS
from app.domain.purchase_investigation.facts import (
    OrderRecord,
    PaymentRecord,
    PaymentStatus,
    PurchaseFacts,
)

# So many are shown to a model, the most important first. All of them are stored.
SHOWN_GAPS: Final = 12

ORDERS, PAYMENTS, EVIDENCE = "get_purchase_orders", "get_purchase_payments", "get_payment_evidence"
STATEMENTS, INCIDENTS = "get_customer_statements", "get_provider_incidents"
APPROVALS = "get_approval_history"


class GapKind(StrEnum):
    """In order of importance."""

    POSSIBLE_DOUBLE_PAYMENT = "possible_double_payment"
    CONFLICTING_EVIDENCE = "conflicting_evidence"
    OPEN_PAYMENT_BESIDE_SUCCESS = "open_payment_beside_success"
    CAPTURE_UNCERTAIN = "capture_uncertain"
    LATE_AUTHORIZATION = "late_authorization"
    PAYMENT_UNDECIDED = "payment_undecided"
    ORDER_NOT_VERIFIED = "order_not_verified"
    ORDER_PAYMENTS_NOT_CHECKED = "order_payments_not_checked"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    PROVIDER_INCIDENT = "provider_incident"
    EVIDENCE_MISSING = "evidence_missing"
    EVIDENCE_STALE = "evidence_stale"
    CUSTOMER_CLAIM_UNSUPPORTED = "customer_claim_unsupported"
    APPROVAL_OUTDATED = "approval_outdated"


# The answer is not in our records, so reading them cannot close the gap.
MUST_BE_SAID: Final = frozenset(
    {
        GapKind.CAPTURE_UNCERTAIN,
        GapKind.PAYMENT_UNDECIDED,
        GapKind.ORDER_NOT_VERIFIED,
        GapKind.ORDER_PAYMENTS_NOT_CHECKED,
        GapKind.PROVIDER_UNAVAILABLE,
        GapKind.EVIDENCE_MISSING,
        GapKind.EVIDENCE_STALE,
    },
)

QUESTIONS: Final = {
    GapKind.POSSIBLE_DOUBLE_PAYMENT: "Did more than one payment take the customer's money?",
    GapKind.CONFLICTING_EVIDENCE: "Which sources disagree about this payment, and how?",
    GapKind.OPEN_PAYMENT_BESIDE_SUCCESS: "One payment succeeded. What about this other one?",
    GapKind.CAPTURE_UNCERTAIN: "The payment is authorized. Was it ever captured?",
    GapKind.LATE_AUTHORIZATION: "This payment succeeded after it had failed. Is it kept?",
    GapKind.PAYMENT_UNDECIDED: "Can this payment still succeed?",
    GapKind.ORDER_NOT_VERIFIED: "The shop reported this order. Is it really theirs?",
    GapKind.ORDER_PAYMENTS_NOT_CHECKED: "Were there payments on this order?",
    GapKind.PROVIDER_UNAVAILABLE: "The payment provider did not answer. What is missing?",
    GapKind.PROVIDER_INCIDENT: "Does this outage affect the purchase?",
    GapKind.EVIDENCE_MISSING: "There is no verified evidence about this payment.",
    GapKind.EVIDENCE_STALE: "The last verified answer about this payment is old.",
    GapKind.CUSTOMER_CLAIM_UNSUPPORTED: "The customer says they paid. What do records show?",
    GapKind.APPROVAL_OUTDATED: "What changed since a person approved this?",
}


@dataclass(frozen=True, slots=True)
class Lookup:
    tool: str
    arguments: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True, slots=True)
class EvidenceGap:
    kind: GapKind
    subject: str
    look_up: tuple[Lookup, ...]
    # The stored evidence that bears on the gap. All of it has to be read.
    wanted: frozenset[str]

    @property
    def key(self) -> str:
        return f"{self.kind.value}:{self.subject}"

    @property
    def question(self) -> str:
        return QUESTIONS[self.kind]

    @property
    def must_be_said(self) -> bool:
        return self.kind in MUST_BE_SAID

    def was_read(self, shown: Collection[str]) -> bool:
        return bool(self.wanted) and self.wanted <= set(shown)

    def for_model(self) -> dict[str, object]:
        return {
            "gap": self.key,
            "question": self.question,
            "look_up": [{"tool": item.tool, **dict(item.arguments)} for item in self.look_up],
            "must_be_reported_unresolved": self.must_be_said,
        }


def _of_payment(kind: GapKind, payment: PaymentRecord) -> EvidenceGap:
    return EvidenceGap(
        kind,
        payment.payment_id,
        (Lookup(EVIDENCE, (("payment_id", payment.payment_id),)),),
        frozenset({payment.evidence_id, *payment.truth_evidence_ids}),
    )


def _payment_gaps(facts: PurchaseFacts, payment: PaymentRecord) -> Iterable[EvidenceGap]:
    status = payment.status
    if not any(item.verified for item in payment.ledger):
        yield _of_payment(GapKind.EVIDENCE_MISSING, payment)
    elif status is PaymentStatus.CONFLICTING:
        yield _of_payment(GapKind.CONFLICTING_EVIDENCE, payment)
    elif status is PaymentStatus.AUTHORIZED:
        yield _of_payment(GapKind.CAPTURE_UNCERTAIN, payment)
    elif not payment.settled:
        yield _of_payment(GapKind.PAYMENT_UNDECIDED, payment)
    if payment.late_authorization:
        yield _of_payment(GapKind.LATE_AUTHORIZATION, payment)
    if not payment.settled and any(other is not payment for other in facts.money_kept):
        yield _of_payment(GapKind.OPEN_PAYMENT_BESIDE_SUCCESS, payment)
    if payment.provider_silent:
        yield _of_payment(GapKind.PROVIDER_UNAVAILABLE, payment)
    if payment.last_verified_at is not None and payment.stale_at(facts.as_of):
        yield _of_payment(GapKind.EVIDENCE_STALE, payment)


def _order_gaps(order: OrderRecord) -> Iterable[EvidenceGap]:
    def gap(kind: GapKind) -> EvidenceGap:
        return EvidenceGap(kind, order.order_id, (Lookup(ORDERS),), frozenset({order.evidence_id}))

    if order.registration is None:
        return
    if order.registration != "verified" or order.needs_person:
        yield gap(GapKind.ORDER_NOT_VERIFIED)
    elif order.open:
        yield gap(GapKind.ORDER_PAYMENTS_NOT_CHECKED)
    if order.check_problem is not None:
        yield gap(GapKind.PROVIDER_UNAVAILABLE)


def find_gaps(facts: PurchaseFacts) -> tuple[EvidenceGap, ...]:
    """Every gap of the purchase, the most important first. The same facts give the same gaps."""
    found: list[EvidenceGap] = []
    if facts.double_payment_open or len(facts.money_kept) > 1:
        found.append(
            EvidenceGap(
                GapKind.POSSIBLE_DOUBLE_PAYMENT,
                "purchase",
                (Lookup(PAYMENTS),),
                frozenset(payment.evidence_id for payment in facts.payments),
            ),
        )
    for payment in facts.payments:
        found.extend(_payment_gaps(facts, payment))
    for order in facts.orders:
        found.extend(_order_gaps(order))
    found.extend(
        EvidenceGap(
            GapKind.PROVIDER_INCIDENT,
            incident.incident_id,
            (Lookup(INCIDENTS),),
            frozenset({incident.evidence_id}),
        )
        for incident in facts.active_incidents
    )
    found.extend(
        EvidenceGap(
            GapKind.CUSTOMER_CLAIM_UNSUPPORTED,
            statement.subject,
            (Lookup(STATEMENTS), Lookup(PAYMENTS)),
            frozenset(
                {statement.evidence_id, *(payment.evidence_id for payment in facts.payments)},
            ),
        )
        for statement in facts.statements
        if statement.kind in PAID_KINDS and not facts.supports(statement)
    )
    found.extend(
        EvidenceGap(
            GapKind.APPROVAL_OUTDATED,
            approval.approval_id,
            (Lookup(APPROVALS),),
            frozenset({approval.evidence_id}),
        )
        for approval in facts.approvals
        if approval.waiting and not approval.usable and approval.not_usable_reason is not None
    )
    importance = list(GapKind)
    return tuple(sorted(found, key=lambda gap: (importance.index(gap.kind), gap.subject)))
