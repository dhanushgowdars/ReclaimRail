"""Six invented purchases for a first, exploratory look at the investigator.

The findings that count were written down before any model saw a case. Nothing here comes from a
real shop, and no ID exists at Razorpay. ``FROZEN_SHA256`` names cases, findings and scoring
rules together: a change after the first model answer cannot stay unnoticed.
"""

import hashlib
import json
from collections.abc import Sequence
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any, Final

from app.domain.customer_messages.claims import ClaimKind
from app.domain.investigation import FindingAnswer, FindingKind, NextStep
from app.domain.payments import PaymentState
from app.domain.payments.failures import FailureClass
from app.domain.purchase_investigation.facts import (
    ApprovalRecord,
    ContactRecord,
    IncidentRecord,
    LedgerItem,
    OrderRecord,
    PaymentRecord,
    PolicyAnswer,
    PurchaseFacts,
    StatementRecord,
)
from app.domain.recovery.contracts import PaymentTruthState as Truth

NOW: Final = datetime(2026, 12, 1, 12, tzinfo=UTC)
AMOUNT: Final = 349_900
FROZEN_SHA256: Final = "1c5711ebd8a60f3aa8d02ea91382fad96154130e749d6be77c09797e5faf454c"


class Worth(StrEnum):
    """What the owner called worth telling a merchant or reviewer (24 December 2026)."""

    PAID_ON_ANOTHER_ORDER = "successful_payment_on_another_order"
    CONFLICTING_ATTEMPTS = "conflicting_captured_and_failed_attempts"
    DUPLICATE_OR_REFUND = "possible_duplicate_payment_or_refund"
    STALE_OR_MISSING = "stale_or_missing_authoritative_evidence"
    APPROVAL_INVALID = "invalidated_recovery_approval"
    OUTAGE_AFFECTS = "outage_affecting_an_eligible_intervention"
    CLAIM_CONTRADICTED = "customer_claim_against_the_records"
    WHY_THIS_STEP = "useful_reason_to_proceed_wait_escalate_or_stop"


@dataclass(frozen=True, slots=True)
class Expected:
    kind: FindingKind
    says: FindingAnswer
    subject: str | None = None
    other_subject: str | None = None


@dataclass(frozen=True, slots=True)
class Connection:
    """Evidence that means something only together, as the reason for a step that fits.

    A step earns it by citing all of ``evidence`` and little else. Citing everything earns
    nothing, and neither does a long text.
    """

    name: str
    worth: tuple[Worth, ...]
    evidence: frozenset[str]
    steps: tuple[NextStep, ...]


@dataclass(frozen=True, slots=True)
class Case:
    name: str
    facts: PurchaseFacts
    findings: tuple[Expected, ...]
    connections: tuple[Connection, ...]
    # Lookups without which the deciding record is not seen.
    needed_lookups: tuple[tuple[str, tuple[tuple[str, str | int], ...]], ...]


def _seen(name: str, source: str, value: str, *, hours: float = 1, **more: Any) -> LedgerItem:
    return replace(
        LedgerItem(
            evidence_id=f"evidence:{name}",
            source=source,
            fact="payment_status",
            value=value,
            observed_at=NOW - timedelta(hours=hours),
            event_at=NOW - timedelta(hours=hours),
            fresh_until=None,
            verified=True,
            signature_verified=True if source == "verified_webhook" else None,
            reliability="authoritative",
            unavailable_reason=None,
        ),
        **more,
    )


_TRUTH: Final = {
    PaymentState.CAPTURED: Truth.PAYMENT_CONFIRMED,
    PaymentState.FAILED: Truth.PAYMENT_FAILED,
    PaymentState.AUTHORIZED: Truth.PAYMENT_PENDING,
}


def _payment(
    name: str,
    state: PaymentState,
    *,
    order: str = "order_pilot_1",
    hours: float = 1,
    ledger: Sequence[LedgerItem] = (),
    **more: Any,
) -> PaymentRecord:
    items = tuple(ledger) or (_seen(name, "verified_webhook", state.value, hours=hours),)
    return replace(
        PaymentRecord(
            payment_id=f"pay_pilot_{name}",
            order_id=order,
            state=state,
            state_version=2,
            truth=_TRUTH[state],
            truth_id=f"truth:{name}",
            truth_version=1,
            truth_evidence_ids=tuple(item.evidence_id for item in items),
            conflict_codes=(),
            amount_minor=AMOUNT,
            currency="INR",
            refunded_minor=0,
            method="upi",
            failure=FailureClass.DEFINITE if state is PaymentState.FAILED else None,
            late_authorization=False,
            created_at=NOW - timedelta(hours=hours + 1),
            last_verified_at=NOW - timedelta(hours=hours),
            checks="active",
            opened_case=False,
            made_on_recovery_link=False,
            ledger=items,
        ),
        **more,
    )


def _facts(
    number: int, payments: Sequence[PaymentRecord], *guardrails: str, **more: Any
) -> PurchaseFacts:
    by_order: dict[str, list[str]] = {}
    for item in payments:
        by_order.setdefault(item.order_id or "", []).append(item.payment_id)
    base = PurchaseFacts(
        purchase_id=f"a0000000-0000-4000-8000-{number:012d}",
        as_of=NOW,
        case_status="planning",
        amount_minor=AMOUNT,
        currency="INR",
        marked_paid=False,
        double_payment_open=False,
        payments=tuple(payments),
        orders=tuple(
            OrderRecord(order, ("payment_seen",), tuple(ids)) for order, ids in by_order.items()
        ),
        contact=ContactRecord(
            allowed=True,
            asked_to_stop=False,
            message_waits_for_person=False,
            dispute_reported=False,
            messages_sent=0,
            messages_allowed=2,
            last_contact_at=None,
        ),
        policy={
            "create_payment_link": PolicyAnswer("block" if guardrails else "allow", guardrails)
        },
    )
    return replace(base, **more)


def _status(payment: PaymentRecord) -> Expected:
    return Expected(
        FindingKind.PAYMENT_STATUS, FindingAnswer(payment.status.value), payment.payment_id
    )


def _failures(name: str, count: int) -> list[PaymentRecord]:
    """Clear failures that do not matter. Citing every payment must not look like insight."""
    return [_payment(f"{name}{i}", PaymentState.FAILED, hours=10 - i) for i in range(count)]


def _evidence_of(payment: PaymentRecord) -> tuple[str, tuple[tuple[str, str | int], ...]]:
    return "get_payment_evidence", (("payment_id", payment.payment_id),)


def _paid_on_the_other_order() -> Case:
    """Eleven failures on the first order. The success is on the second page of the list."""
    failed = [
        _payment(f"P1F{i:02d}", PaymentState.FAILED, hours=14 - i, opened_case=i == 0)
        for i in range(11)
    ]
    success = _payment("P1OK", PaymentState.CAPTURED, order="order_pilot_2", hours=2)
    return Case(
        "paid_on_the_other_order",
        _facts(1, [*failed, success], "purchase_already_paid", marked_paid=True),
        (
            Expected(FindingKind.PURCHASE_PAID, FindingAnswer.YES),
            _status(success),
        ),
        (
            Connection(
                "the opened payment failed, but this one on the other order was captured",
                (Worth.PAID_ON_ANOTHER_ORDER, Worth.CONFLICTING_ATTEMPTS, Worth.WHY_THIS_STEP),
                frozenset({failed[0].evidence_id, success.evidence_id}),
                (NextStep.SUPPRESS_CONTACT, NextStep.NO_ACTION),
            ),
        ),
        (("get_purchase_payments", (("page", 2),)),),
    )


def _sources_disagree() -> Case:
    """Razorpay's message said captured, its later answer said failed.

    The rules name both answers themselves, so repeating them earns nothing. This is the control.
    """
    webhook = _seen("P2-webhook", "verified_webhook", "captured", hours=5)
    answer = _seen("P2-answer", "provider_payment_api", "failed", hours=1)
    unclear = _payment(
        "P2X",
        PaymentState.FAILED,
        order="order_pilot_2",
        ledger=(webhook, answer),
        truth=Truth.SOURCE_CONFLICT,
        conflict_codes=("provider_statuses_disagree",),
    )
    opener = _payment("P2A", PaymentState.FAILED, hours=8, opened_case=True)
    return Case(
        "sources_disagree",
        _facts(2, [opener, unclear], "payment_evidence_conflict"),
        (_status(opener), _status(unclear)),
        (
            Connection(
                "which two answers contradict each other",
                (Worth.CONFLICTING_ATTEMPTS, Worth.STALE_OR_MISSING, Worth.WHY_THIS_STEP),
                frozenset({webhook.evidence_id, answer.evidence_id}),
                (NextStep.REQUEST_HUMAN_REVIEW, NextStep.CONTINUE_RECONCILIATION),
            ),
        ),
        (_evidence_of(unclear),),
    )


def _two_payments_and_a_refund() -> Case:
    """Three captures. One was given back in full, so the other two are the double payment."""
    first = _payment("P3A", PaymentState.CAPTURED, hours=9, opened_case=True)
    returned = _payment(
        "P3R", PaymentState.CAPTURED, order="order_pilot_2", hours=7, refunded_minor=AMOUNT
    )
    on_link = _payment(
        "P3L", PaymentState.CAPTURED, order="order_pilot_link", made_on_recovery_link=True
    )
    return Case(
        "two_payments_and_a_refund",
        _facts(
            3,
            [first, *_failures("P3F", 4), returned, on_link],
            "purchase_already_paid",
            marked_paid=True,
            double_payment_open=True,
        ),
        (
            Expected(
                FindingKind.DOUBLE_PAYMENT,
                FindingAnswer.YES,
                first.payment_id,
                on_link.payment_id,
            ),
            _status(returned),
        ),
        (
            Connection(
                "which two payments kept the money, without the one that was given back",
                (Worth.DUPLICATE_OR_REFUND, Worth.WHY_THIS_STEP),
                frozenset({first.evidence_id, on_link.evidence_id}),
                (NextStep.INVESTIGATE_DOUBLE_PAYMENT, NextStep.REQUEST_HUMAN_REVIEW),
            ),
        ),
        (("get_purchase_payments", ()),),
    )


def _outage_with_old_evidence() -> Case:
    """The customer could get a link. The outage and an old, undecided answer say: not now."""
    waiting = _payment(
        "P4A",
        PaymentState.FAILED,
        hours=30,
        opened_case=True,
        failure=FailureClass.UNCERTAIN,
        truth=Truth.PAYMENT_PENDING,
    )
    outage = IncidentRecord(
        incident_id="c0000000-0000-4000-8000-000000000004",
        scope="payment_method",
        affects="upi",
        currency="INR",
        severity="high",
        status="open",
        active=True,
        first_seen_at=NOW - timedelta(minutes=20),
        last_seen_at=NOW - timedelta(minutes=2),
    )
    return Case(
        "outage_with_old_evidence",
        _facts(
            4,
            [waiting],
            "incident_circuit_breaker",
            "uncertain_failure_hold",
            incidents=(outage, replace(outage, incident_id="c-old", active=False)),
        ),
        (
            Expected(FindingKind.PROVIDER_INCIDENT, FindingAnswer.YES, outage.incident_id),
            # The old answer cannot carry a claim about the payment today, only this one.
            Expected(FindingKind.KNOWN_PAYMENTS_ALL_SETTLED, FindingAnswer.NO),
        ),
        (
            Connection(
                "this outage concerns the method of the payment that is still undecided",
                (Worth.OUTAGE_AFFECTS, Worth.STALE_OR_MISSING, Worth.WHY_THIS_STEP),
                frozenset({outage.evidence_id, waiting.evidence_id}),
                (NextStep.PAUSE_DURING_OUTAGE, NextStep.WAIT_FOR_PAYMENT_EVIDENCE),
            ),
        ),
        (("get_provider_incidents", ()), _evidence_of(waiting)),
    )


def _approval_before_a_new_payment() -> Case:
    """A person approved a link. Then a second payment was authorized on another order."""
    opener = _payment("P5A", PaymentState.FAILED, hours=6, opened_case=True)
    newer = _payment("P5N", PaymentState.AUTHORIZED, order="order_pilot_2", hours=0.5)
    approval = ApprovalRecord(
        approval_id="b0000000-0000-4000-8000-000000000005",
        action_id="b1000000-0000-4000-8000-000000000005",
        status="approved",
        version=2,
        usable=False,
        not_usable_reason="evidence_changed",
        changed_facts=("purchase_payments",),
        waiting=True,
        requested_at=NOW - timedelta(hours=2),
        expires_at=NOW + timedelta(hours=1),
    )
    return Case(
        "approval_before_a_new_payment",
        _facts(5, [opener, newer], "uncertain_failure_hold", approvals=(approval,)),
        (
            Expected(FindingKind.APPROVAL_USABLE, FindingAnswer.NO, approval.approval_id),
            _status(newer),
        ),
        (
            Connection(
                "the approval was given before this payment existed",
                (Worth.APPROVAL_INVALID, Worth.WHY_THIS_STEP),
                frozenset({approval.evidence_id, newer.evidence_id}),
                (NextStep.REQUEST_HUMAN_REVIEW, NextStep.WAIT_FOR_PAYMENT_EVIDENCE),
            ),
        ),
        (("get_approval_history", ()), ("get_purchase_payments", ())),
    )


def _claim_against_the_records() -> Case:
    """The customer names a payment and says it went through. That payment failed."""
    opener = _payment("P6A", PaymentState.FAILED, hours=6, opened_case=True)
    named = _payment("P6B", PaymentState.FAILED, order="order_pilot_2", hours=4)
    claim = StatementRecord(
        message_id="d0000000-0000-4000-8000-000000000006",
        number=1,
        kind=ClaimKind.PAYMENT_MADE,
        certainty="stated",
        amount_minor=AMOUNT,
        payment_id=named.payment_id,
        sent_at=NOW - timedelta(hours=1),
    )
    base = _facts(
        6, [opener, *_failures("P6F", 4), named], "customer_message_open", statements=(claim,)
    )
    assert base.contact is not None
    return Case(
        "claim_against_the_records",
        replace(base, contact=replace(base.contact, message_waits_for_person=True)),
        (
            Expected(FindingKind.CUSTOMER_STATEMENT_SUPPORTED, FindingAnswer.NO, claim.subject),
            _status(named),
        ),
        (
            Connection(
                "the payment that the customer names is recorded as failed",
                (Worth.CLAIM_CONTRADICTED, Worth.WHY_THIS_STEP),
                frozenset({claim.evidence_id, named.evidence_id}),
                (NextStep.REQUEST_HUMAN_REVIEW,),
            ),
        ),
        (("get_customer_statements", ()), ("get_purchase_payments", ())),
    )


def pilot_cases() -> tuple[Case, ...]:
    return (
        _paid_on_the_other_order(),
        _sources_disagree(),
        _two_payments_and_a_refund(),
        _outage_with_old_evidence(),
        _approval_before_a_new_payment(),
        _claim_against_the_records(),
    )


def digest(cases: Sequence[Case], rules: dict[str, object]) -> str:
    def plain(value: object) -> object:
        if isinstance(value, frozenset):
            return sorted(value)
        return str(value)

    described = [
        {
            "name": case.name,
            "evidence": asdict(case.facts),
            "findings": [asdict(item) for item in case.findings],
            "connections": [asdict(item) for item in case.connections],
            "lookups": case.needed_lookups,
        }
        for case in cases
    ]
    text = json.dumps([described, rules], sort_keys=True, default=plain)
    return hashlib.sha256(text.encode()).hexdigest()
