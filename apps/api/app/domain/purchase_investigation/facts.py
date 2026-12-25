"""Everything we have stored about one purchase, in the form an investigation reads it.

The records come from our own database only. They hold IDs, states, amounts and times, never a
name, a contact, a customer's words, a link address or a credential. Text that a provider or a
shop can write freely is left out too, so it cannot carry instructions.
"""

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from functools import cached_property
from typing import Final

from app.domain.customer_messages.claims import PAID_KINDS, ClaimKind
from app.domain.payments import PaymentState
from app.domain.payments.failures import FailureClass
from app.domain.recovery.contracts import PaymentTruthState

# Nobody can prove that a shop reported every order.
ORDER_VISIBILITY: Final = "known_orders_only"
# Razorpay is asked at least every three hours while an answer can still change something.
EVIDENCE_FRESH_FOR: Final = timedelta(hours=24)


class ForeignEvidenceError(RuntimeError):
    """Records of another shop are attached to this purchase. Nothing may be concluded."""


class PaymentStatus(StrEnum):
    CAPTURED = "captured"
    REFUNDED = "refunded"
    AUTHORIZED = "authorized"
    FAILED = "failed"
    PENDING = "pending"
    CONFLICTING = "conflicting"
    UNDECIDED = "undecided"


@dataclass(frozen=True, slots=True)
class LedgerItem:
    """One stored observation about one payment."""

    evidence_id: str
    source: str
    fact: str
    value: str
    observed_at: datetime
    event_at: datetime | None
    fresh_until: datetime | None
    verified: bool
    signature_verified: bool | None
    reliability: str
    unavailable_reason: str | None


@dataclass(frozen=True)
class PaymentRecord:
    payment_id: str
    order_id: str | None
    state: PaymentState
    state_version: int
    truth: PaymentTruthState | None
    truth_id: str | None
    truth_version: int | None
    truth_evidence_ids: tuple[str, ...]
    conflict_codes: tuple[str, ...]
    amount_minor: int
    currency: str
    refunded_minor: int
    method: str | None
    failure: FailureClass | None
    late_authorization: bool
    created_at: datetime
    last_verified_at: datetime | None
    # active, retrying, finished, undecided, controlled_synthetic, or None before the first check.
    checks: str | None
    opened_case: bool
    made_on_recovery_link: bool
    ledger: tuple[LedgerItem, ...]

    @property
    def evidence_id(self) -> str:
        return f"payment:{self.payment_id}:v{self.state_version}"

    @cached_property
    def status(self) -> PaymentStatus:
        """What the stored evidence shows about this one payment.

        ``recovery_confirmed`` says that the customer paid some other way, so it says nothing
        about this payment and its own state counts.
        """
        truth, state = self.truth, self.state
        if truth is None or not any(item.verified for item in self.ledger):
            return PaymentStatus.UNDECIDED
        if truth is PaymentTruthState.SOURCE_CONFLICT:
            return PaymentStatus.CONFLICTING
        if truth in {
            PaymentTruthState.OUTCOME_UNKNOWN,
            PaymentTruthState.MANUAL_INVESTIGATION_REQUIRED,
        }:
            return PaymentStatus.UNDECIDED
        if state in {PaymentState.CAPTURED, PaymentState.REFUNDED}:
            if truth in {PaymentTruthState.PAYMENT_FAILED, PaymentTruthState.PAYMENT_PENDING}:
                return PaymentStatus.CONFLICTING
            whole = self.refunded_minor >= self.amount_minor or state is PaymentState.REFUNDED
            return PaymentStatus.REFUNDED if whole else PaymentStatus.CAPTURED
        if truth is PaymentTruthState.PAYMENT_CONFIRMED:
            return PaymentStatus.CAPTURED
        if state is PaymentState.AUTHORIZED:
            return (
                PaymentStatus.CONFLICTING
                if truth is PaymentTruthState.PAYMENT_FAILED
                else PaymentStatus.AUTHORIZED
            )
        if truth is PaymentTruthState.PAYMENT_PENDING:
            return PaymentStatus.PENDING
        return PaymentStatus.FAILED if state is PaymentState.FAILED else PaymentStatus.UNDECIDED

    @property
    def settled(self) -> bool:
        """No later answer is expected. A bank can still confirm an uncertain failure late."""
        if self.status in {PaymentStatus.CAPTURED, PaymentStatus.REFUNDED}:
            return True
        return self.status is PaymentStatus.FAILED and (
            self.failure is FailureClass.DEFINITE or self.checks == "finished"
        )

    def stale_at(self, moment: datetime) -> bool:
        if self.status in {PaymentStatus.CAPTURED, PaymentStatus.REFUNDED}:
            return False
        if self.last_verified_at is None:
            return True
        return self.checks != "finished" and self.last_verified_at < moment - EVIDENCE_FRESH_FOR

    @property
    def provider_silent(self) -> bool:
        """Razorpay did not answer the last questions about this payment."""
        latest = max(
            (item for item in self.ledger if item.source.startswith("provider_")),
            key=lambda item: item.observed_at,
            default=None,
        )
        return self.checks == "retrying" or (
            latest is not None and latest.unavailable_reason is not None
        )


@dataclass(frozen=True, slots=True)
class OrderRecord:
    order_id: str
    # How we know about it: registered, payment_seen, recovery_link.
    known_from: tuple[str, ...]
    payment_ids: tuple[str, ...]
    # The rest is set only when the shop registered it.
    registration: str | None = None
    history_length: int = 0
    open: bool = False
    needs_person: bool = False
    review_reason: str | None = None
    check_problem: str | None = None
    amount_minor: int | None = None
    currency: str | None = None
    registered_at: datetime | None = None
    verified_at: datetime | None = None
    payments_checked_at: datetime | None = None

    @property
    def evidence_id(self) -> str:
        if self.registration is None:
            return f"order:{self.order_id}:{len(self.payment_ids)}-payments"
        return f"order:{self.order_id}:v{self.history_length}"


@dataclass(frozen=True, slots=True)
class ActionRecord:
    action_id: str
    case_id: str
    type: str
    status: str
    policy_outcome: str
    guardrails: tuple[str, ...]
    link_id: str | None
    link_status: str | None
    link_order_id: str | None
    amount_minor: int | None
    currency: str | None
    # Its message may have reached the customer, even if we never learned that it did.
    may_have_reached_customer: bool
    created_at: datetime
    completed_at: datetime | None

    @property
    def evidence_id(self) -> str:
        return f"action:{self.action_id}:{self.status}"


@dataclass(frozen=True, slots=True)
class ApprovalRecord:
    approval_id: str
    action_id: str
    status: str
    version: int
    usable: bool
    not_usable_reason: str | None
    # Names of the facts that changed since the person decided.
    changed_facts: tuple[str, ...]
    waiting: bool
    requested_at: datetime
    expires_at: datetime

    @property
    def evidence_id(self) -> str:
        return f"approval:{self.approval_id}:v{self.version}"


@dataclass(frozen=True, slots=True)
class StatementRecord:
    """What the customer said, as a kind of claim. Their words stay out."""

    message_id: str
    number: int
    kind: ClaimKind
    certainty: str
    amount_minor: int | None
    payment_id: str | None
    sent_at: datetime

    @property
    def subject(self) -> str:
        return f"{self.message_id}#{self.number}"

    @property
    def evidence_id(self) -> str:
        return f"message:{self.subject}"


@dataclass(frozen=True, slots=True)
class ContactRecord:
    allowed: bool
    asked_to_stop: bool
    message_waits_for_person: bool
    dispute_reported: bool
    messages_sent: int
    messages_allowed: int
    last_contact_at: datetime | None

    @property
    def possible(self) -> bool:
        return (
            self.allowed
            and not self.asked_to_stop
            and not self.message_waits_for_person
            and not self.dispute_reported
            and self.messages_sent < self.messages_allowed
        )


@dataclass(frozen=True, slots=True)
class IncidentRecord:
    """An outage as our detector sees it. Totals are left out: they cover every shop."""

    incident_id: str
    scope: str
    affects: str
    currency: str
    severity: str
    status: str
    active: bool
    first_seen_at: datetime
    last_seen_at: datetime

    @property
    def evidence_id(self) -> str:
        return f"incident:{self.incident_id}"

    @property
    def source(self) -> str | None:
        """Where it comes from. None: this record cannot say."""
        return None


@dataclass(frozen=True, slots=True)
class SourcedIncidentRecord(IncidentRecord):
    """The record of the product. The frozen pilot cases use the one above, byte for byte."""

    # Only "provider_events" says something about Razorpay.
    evidence_kind: str = "unverified"

    @property
    def source(self) -> str | None:
        return self.evidence_kind


@dataclass(frozen=True, slots=True)
class PolicyAnswer:
    outcome: str
    guardrails: tuple[str, ...]


@dataclass(frozen=True)
class PurchaseFacts:
    purchase_id: str | None
    as_of: datetime
    case_status: str
    amount_minor: int
    currency: str
    # The purchase record says paid. The payments themselves are checked apart from it.
    marked_paid: bool
    double_payment_open: bool
    # Another order was found to belong to this purchase and is not merged in yet.
    join_pending: bool = False
    # The case was opened because of an outage.
    opened_by_incident: bool = False
    payments: tuple[PaymentRecord, ...] = ()
    orders: tuple[OrderRecord, ...] = ()
    actions: tuple[ActionRecord, ...] = ()
    approvals: tuple[ApprovalRecord, ...] = ()
    statements: tuple[StatementRecord, ...] = ()
    contact: ContactRecord | None = None
    incidents: tuple[IncidentRecord, ...] = ()
    # What the existing rules answer to each recovery action right now.
    policy: Mapping[str, PolicyAnswer] | None = None

    @cached_property
    def version(self) -> str:
        """Changes when anything that a conclusion could rest on changes. Time alone does not."""
        contact = self.contact
        described = json.dumps(
            {
                "purchase": [
                    self.purchase_id,
                    self.marked_paid,
                    self.double_payment_open,
                    self.join_pending,
                ],
                "case": self.case_status,
                "payments": [
                    [p.evidence_id, p.truth_id, p.status.value, p.refunded_minor, p.order_id]
                    for p in self.payments
                ],
                "orders": [
                    [o.evidence_id, o.registration, o.open, o.check_problem, *o.payment_ids]
                    for o in self.orders
                ],
                "actions": [a.evidence_id for a in self.actions],
                "approvals": [[a.evidence_id, a.status, a.usable] for a in self.approvals],
                "statements": [s.evidence_id for s in self.statements],
                "contact": [
                    contact.allowed,
                    contact.asked_to_stop,
                    contact.message_waits_for_person,
                    contact.dispute_reported,
                    contact.messages_sent,
                ]
                if contact is not None
                else None,
                "incidents": [
                    [i.evidence_id, i.status, i.severity] for i in self.incidents if i.active
                ],
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(described.encode()).hexdigest()

    def payment(self, payment_id: str | None) -> PaymentRecord | None:
        return next((p for p in self.payments if p.payment_id == payment_id), None)

    def order(self, order_id: str | None) -> OrderRecord | None:
        return next((o for o in self.orders if o.order_id == order_id), None)

    @property
    def money_kept(self) -> tuple[PaymentRecord, ...]:
        """Payments that succeeded and were not returned in full."""
        return tuple(p for p in self.payments if p.status is PaymentStatus.CAPTURED)

    @property
    def open_payments(self) -> tuple[PaymentRecord, ...]:
        return tuple(p for p in self.payments if not p.settled)

    @property
    def open_orders(self) -> tuple[OrderRecord, ...]:
        return tuple(o for o in self.orders if o.open)

    @property
    def active_incidents(self) -> tuple[IncidentRecord, ...]:
        return tuple(i for i in self.incidents if i.active)

    def supports(self, statement: StatementRecord) -> bool:
        """Whether our payment evidence backs what the customer said. Not backed is not false."""
        if statement.kind not in PAID_KINDS:
            return False
        if statement.kind is ClaimKind.PAID_ANOTHER_WAY and statement.payment_id is None:
            return False
        return any(
            statement.payment_id in {None, payment.payment_id}
            and statement.amount_minor in {None, payment.amount_minor}
            for payment in self.money_kept
        )

    def view_id(self, view: str) -> str:
        """Names one complete look at our records, so that "there is none" can be cited too."""
        return f"view:{view}:{self.version[:16]}"
