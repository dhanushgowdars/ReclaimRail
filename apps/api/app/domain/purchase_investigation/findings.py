"""Compares every conclusion of an investigator with the stored evidence.

A finding counts only if the facts say the same, and if it cites evidence that the investigator
was really shown, that is about the right payment, current, verified and not only the
customer's word. Everything else is refused with the reasons. A refusal never says whether an
unknown ID exists somewhere else.
"""

from collections.abc import Collection
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from app.domain.investigation import FindingAnswer, FindingKind, InvestigationFinding
from app.domain.purchase_investigation.facts import (
    PaymentRecord,
    PaymentStatus,
    PurchaseFacts,
)
from app.domain.purchase_investigation.gaps import APPROVALS, INCIDENTS, ORDERS, STATEMENTS


class Refusal(StrEnum):
    NO_EVIDENCE = "no_evidence_cited"
    UNKNOWN_EVIDENCE = "evidence_unknown_for_this_purchase"
    NOT_READ = "evidence_not_read_in_this_investigation"
    OLD_VERSION = "evidence_version_is_outdated"
    NOT_VERIFIED = "evidence_is_not_verified"
    EXPIRED = "evidence_has_expired"
    OTHER_SUBJECT = "evidence_is_about_something_else"
    CUSTOMER_WORD = "customer_word_is_not_payment_evidence"
    UNKNOWN_SUBJECT = "subject_unknown_for_this_purchase"
    CONTRADICTED = "stored_evidence_says_otherwise"
    NOT_CAPTURED = "authorized_is_not_captured"
    MAY_STILL_SUCCEED = "failed_payment_may_still_succeed"
    STALE = "last_verified_answer_is_too_old"
    OTHER_PAYMENTS_OPEN = "other_payments_are_not_settled"
    ORDERS_OPEN = "reported_orders_are_not_checked"
    ORDERS_NOT_VISIBLE = "unreported_orders_cannot_be_ruled_out"
    ONE_SUCCESS_ONLY = "fewer_than_two_payments_kept_money"
    NO_SUCH_INCIDENT = "no_active_incident_on_record"
    AMOUNT = "amount_differs"
    CURRENCY = "currency_differs"


@dataclass(frozen=True, slots=True)
class ReviewedFinding:
    finding: InvestigationFinding
    refusals: tuple[Refusal, ...]

    @property
    def accepted(self) -> bool:
        return not self.refusals


@dataclass(frozen=True, slots=True)
class _Source:
    subject: str
    problem: Refusal | None = None


def _sources(facts: PurchaseFacts) -> dict[str, _Source]:
    """Every evidence ID of this purchase that can carry a finding, and what it is about."""
    known: dict[str, _Source] = {}
    for payment in facts.payments:
        known[payment.evidence_id] = _Source(payment.payment_id)
        if payment.truth_id is not None:
            known[payment.truth_id] = _Source(payment.payment_id)
        for item in payment.ledger:
            problem = None
            if not item.verified:
                problem = Refusal.NOT_VERIFIED
            elif item.fresh_until is not None and item.fresh_until < facts.as_of:
                problem = Refusal.EXPIRED
            known[item.evidence_id] = _Source(payment.payment_id, problem)
    for order in facts.orders:
        known[order.evidence_id] = _Source(order.order_id)
    for approval in facts.approvals:
        known[approval.evidence_id] = _Source(approval.approval_id)
    for statement in facts.statements:
        known[statement.evidence_id] = _Source(statement.subject)
    for incident in facts.incidents:
        known[incident.evidence_id] = _Source(incident.incident_id)
    for view in (ORDERS, STATEMENTS, INCIDENTS, APPROVALS):
        known[facts.view_id(view)] = _Source(view)
    return known


# An ID ends with its version. Without it, two IDs name the same thing.
def _without_version(evidence_id: str) -> str:
    return evidence_id.rpartition(":")[0]


VERSIONED: Final = ("payment:", "order:", "approval:")


def _citation_problems(
    finding: InvestigationFinding,
    facts: PurchaseFacts,
    *,
    shown: Collection[str],
    about: frozenset[str],
    each_subject: bool,
) -> list[Refusal]:
    """``about`` names what the evidence has to describe: one subject, or one of several."""
    if not finding.evidence_ids:
        return [Refusal.NO_EVIDENCE]
    known = _sources(facts)
    problems: list[Refusal] = []
    weak: list[Refusal] = []
    covered: set[str] = set()
    versions = {_without_version(item) for item in known if item.startswith(VERSIONED)}
    statements = {statement.subject for statement in facts.statements}
    for cited in finding.evidence_ids:
        source = known.get(cited)
        if source is None:
            outdated = cited.startswith(VERSIONED) and _without_version(cited) in versions
            if outdated:
                problems.append(Refusal.OLD_VERSION)
            elif cited not in shown:
                problems.append(Refusal.UNKNOWN_EVIDENCE)
        elif cited not in shown:
            problems.append(Refusal.NOT_READ)
        elif source.problem is not None:
            weak.append(source.problem)
        elif source.subject in about:
            covered.add(source.subject)
        elif source.subject in statements:
            weak.append(Refusal.CUSTOMER_WORD)
    # More evidence than needed is fine, also weak evidence. But the subject must be covered.
    if not problems and (covered != about if each_subject else not covered):
        problems += weak or [Refusal.OTHER_SUBJECT]
    return problems


def _payment_problems(
    finding: InvestigationFinding, payment: PaymentRecord, facts: PurchaseFacts
) -> list[Refusal]:
    says, status = finding.says, payment.status
    problems = []
    if says.value != status.value:
        problems.append(Refusal.CONTRADICTED)
        if says is FindingAnswer.CAPTURED and status is PaymentStatus.AUTHORIZED:
            problems.append(Refusal.NOT_CAPTURED)
    elif payment.stale_at(facts.as_of):
        problems.append(Refusal.STALE)
    return problems


def _money_problems(finding: InvestigationFinding, payments: list[PaymentRecord]) -> list[Refusal]:
    problems = []
    if finding.amount_minor is not None:
        amounts = {payment.amount_minor for payment in payments}
        if finding.says is FindingAnswer.REFUNDED:
            amounts = {payment.refunded_minor for payment in payments}
        if finding.amount_minor not in amounts:
            problems.append(Refusal.AMOUNT)
    if finding.currency is not None and any(
        finding.currency != payment.currency for payment in payments
    ):
        problems.append(Refusal.CURRENCY)
    return problems


def _not_settled(facts: PurchaseFacts, *, failures_only: bool) -> list[Refusal]:
    """Why nothing can be said about all known payments at once."""
    problems = []
    if any(payment.stale_at(facts.as_of) for payment in facts.payments):
        problems.append(Refusal.STALE)
    unsettled = [payment for payment in facts.payments if not payment.settled]
    if any(payment.status is PaymentStatus.FAILED for payment in unsettled):
        problems.append(Refusal.MAY_STILL_SUCCEED)
    if any(payment.status is not PaymentStatus.FAILED for payment in unsettled):
        problems.append(Refusal.OTHER_PAYMENTS_OPEN)
    if facts.open_orders:
        problems.append(Refusal.ORDERS_OPEN)
    succeeded = any(payment.status is not PaymentStatus.FAILED for payment in facts.payments)
    if failures_only and (succeeded or facts.marked_paid):
        problems.append(Refusal.CONTRADICTED)
    return problems


def review_finding(
    finding: InvestigationFinding, facts: PurchaseFacts, *, shown: Collection[str]
) -> ReviewedFinding:
    kind, yes = finding.kind, finding.says is FindingAnswer.YES
    problems: list[Refusal] = []
    about: frozenset[str] = frozenset()
    each_subject = True
    payment = facts.payment(finding.subject)
    everyone = frozenset(item.payment_id for item in facts.payments)

    if kind in {FindingKind.PAYMENT_STATUS, FindingKind.LATE_AUTHORIZATION}:
        if payment is None:
            return ReviewedFinding(finding, (Refusal.UNKNOWN_SUBJECT,))
        about = frozenset({payment.payment_id})
        if kind is FindingKind.PAYMENT_STATUS:
            problems += _payment_problems(finding, payment, facts)
        elif yes is not payment.late_authorization:
            problems.append(Refusal.CONTRADICTED)
        problems += _money_problems(finding, [payment])

    elif kind is FindingKind.PURCHASE_PAID:
        kept = facts.money_kept
        about, each_subject = frozenset(item.payment_id for item in kept), False
        if not yes:
            # Only "no known payment succeeded" can be shown, and that is another finding.
            problems.append(Refusal.CONTRADICTED if kept else Refusal.ORDERS_NOT_VISIBLE)
            about = everyone
        elif not kept:
            problems.append(Refusal.CONTRADICTED)
            if any(item.status is PaymentStatus.AUTHORIZED for item in facts.payments):
                problems.append(Refusal.NOT_CAPTURED)
        else:
            problems += _money_problems(finding, list(kept))

    elif kind is FindingKind.KNOWN_PAYMENTS_ALL_FAILED:
        about = everyone
        blockers = _not_settled(facts, failures_only=True)
        if yes:
            problems += blockers or ([] if facts.payments else [Refusal.NO_EVIDENCE])
        else:
            each_subject = False
            if Refusal.CONTRADICTED not in blockers:
                problems.append(Refusal.CONTRADICTED)

    elif kind is FindingKind.KNOWN_PAYMENTS_ALL_SETTLED:
        about, blockers = everyone, _not_settled(facts, failures_only=False)
        if yes:
            problems += blockers
            if facts.double_payment_open or len(facts.money_kept) > 1:
                problems.append(Refusal.CONTRADICTED)
        elif not blockers:
            problems.append(Refusal.CONTRADICTED)
        else:
            each_subject = False

    elif kind is FindingKind.DOUBLE_PAYMENT:
        kept_ids = {item.payment_id for item in facts.money_kept}
        named = {item for item in (finding.subject, finding.other_subject) if item is not None}
        if not yes:
            problems.append(
                Refusal.CONTRADICTED if len(kept_ids) > 1 else Refusal.ORDERS_NOT_VISIBLE
            )
        elif len(named) != 2 or not named <= everyone:
            return ReviewedFinding(finding, (Refusal.UNKNOWN_SUBJECT,))
        elif not named <= kept_ids:
            problems.append(Refusal.ONE_SUCCESS_ONLY)
        about = frozenset(named) or everyone
        problems += _money_problems(
            finding, [item for item in facts.payments if item.payment_id in named]
        )

    elif kind is FindingKind.ORDER_VERIFIED:
        order = facts.order(finding.subject)
        if order is None:
            return ReviewedFinding(finding, (Refusal.UNKNOWN_SUBJECT,))
        about = frozenset({order.order_id})
        if yes is not (order.registration == "verified" and not order.needs_person):
            problems.append(Refusal.CONTRADICTED)
        if finding.amount_minor is not None and finding.amount_minor != order.amount_minor:
            problems.append(Refusal.AMOUNT)
        if finding.currency is not None and finding.currency != order.currency:
            problems.append(Refusal.CURRENCY)

    elif kind is FindingKind.PROVIDER_INCIDENT:
        active = {item.incident_id for item in facts.active_incidents}
        if yes:
            if finding.subject not in active:
                return ReviewedFinding(finding, (Refusal.NO_SUCH_INCIDENT,))
            about = frozenset({finding.subject or ""})
        else:
            about = frozenset({INCIDENTS})
            if active:
                problems.append(Refusal.CONTRADICTED)

    elif kind is FindingKind.CUSTOMER_STATEMENT_SUPPORTED:
        statement = next((s for s in facts.statements if s.subject == finding.subject), None)
        if statement is None:
            return ReviewedFinding(finding, (Refusal.UNKNOWN_SUBJECT,))
        about = frozenset({statement.subject})
        if yes is not facts.supports(statement):
            problems.append(Refusal.CONTRADICTED)
        elif yes and not any(
            cited in {payment.evidence_id, payment.truth_id}
            or cited in {item.evidence_id for item in payment.ledger}
            for payment in facts.money_kept
            for cited in finding.evidence_ids
        ):
            # The customer's word cannot support itself.
            problems.append(Refusal.CUSTOMER_WORD)

    elif kind is FindingKind.APPROVAL_USABLE:
        approval = next((a for a in facts.approvals if a.approval_id == finding.subject), None)
        if approval is None:
            return ReviewedFinding(finding, (Refusal.UNKNOWN_SUBJECT,))
        about = frozenset({approval.approval_id})
        if yes is not approval.usable:
            problems.append(Refusal.CONTRADICTED)

    else:
        about = frozenset({STATEMENTS})
        if facts.contact is None or yes is not facts.contact.possible:
            problems.append(Refusal.CONTRADICTED)

    if about or finding.evidence_ids:
        problems += _citation_problems(
            finding, facts, shown=shown, about=about, each_subject=each_subject
        )
    return ReviewedFinding(finding, tuple(dict.fromkeys(problems)))


def describe(finding: InvestigationFinding) -> str:
    """One plain sentence, written by us from the checked form."""
    subject, says = finding.subject, finding.says
    no = "" if says is FindingAnswer.YES else "not "
    return {
        FindingKind.PAYMENT_STATUS: f"Payment {subject} is {says.value}.",
        FindingKind.LATE_AUTHORIZATION: f"Payment {subject} did {no}succeed late.",
        FindingKind.PURCHASE_PAID: "A payment for this purchase succeeded.",
        FindingKind.KNOWN_PAYMENTS_ALL_FAILED: (
            "Every known payment failed."
            if no == ""
            else "At least one known payment did not fail."
        ),
        FindingKind.KNOWN_PAYMENTS_ALL_SETTLED: (
            "Every known payment is settled."
            if no == ""
            else "At least one known payment or order is not settled."
        ),
        FindingKind.DOUBLE_PAYMENT: (
            f"Payments {subject} and {finding.other_subject} both kept the customer's money."
        ),
        FindingKind.ORDER_VERIFIED: f"Order {subject} is {no}verified.",
        FindingKind.PROVIDER_INCIDENT: (
            f"Outage {subject} is active." if no == "" else "No active outage is on record."
        ),
        FindingKind.CUSTOMER_STATEMENT_SUPPORTED: (
            f"Payment records do {no}back the customer's statement {subject}."
        ),
        FindingKind.APPROVAL_USABLE: f"Approval {subject} can {no}be used.",
        FindingKind.CONTACT_ALLOWED: f"The customer may {no}be contacted.",
    }[finding.kind]
