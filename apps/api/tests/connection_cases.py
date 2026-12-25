"""New invented purchases for the connections and the corrected investigator.

They are not the six cases of the pilot. No real shop, no real payment, no model has seen them.
"""

from dataclasses import replace
from datetime import timedelta
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from app.domain.customer_messages.claims import ClaimKind
from app.domain.payments import PaymentState
from app.domain.payments.failures import FailureClass
from app.domain.purchase_investigation.facts import (
    ApprovalRecord,
    OrderRecord,
    PaymentRecord,
    PurchaseFacts,
    SourcedIncidentRecord,
    StatementRecord,
)
from app.domain.recovery.contracts import PaymentTruthState as Truth
from app.evaluation.investigations.cases import AMOUNT, NOW, _facts, _payment, _seen

FAILED, CAPTURED, AUTHORIZED = PaymentState.FAILED, PaymentState.CAPTURED, PaymentState.AUTHORIZED
payment, facts, seen = _payment, _facts, _seen


def number(name: str) -> str:
    return str(uuid5(NAMESPACE_URL, name))


def uncertain(name: str, **more: Any) -> PaymentRecord:
    return payment(
        name,
        FAILED,
        **{"failure": FailureClass.UNCERTAIN, "truth": Truth.PAYMENT_PENDING, **more},
    )


def outage(affects: str = "upi", **more: Any) -> SourcedIncidentRecord:
    return replace(
        SourcedIncidentRecord(
            incident_id=number(f"outage-{affects}"),
            scope="payment_method",
            affects=affects,
            currency="INR",
            severity="high",
            status="open",
            active=True,
            first_seen_at=NOW - timedelta(minutes=30),
            last_seen_at=NOW - timedelta(minutes=1),
            evidence_kind="provider_events",
        ),
        **more,
    )


def approval(*, hours_ago: float = 3, **more: Any) -> ApprovalRecord:
    return replace(
        ApprovalRecord(
            approval_id=number("approval"),
            action_id=number("approved-action"),
            status="approved",
            version=2,
            usable=False,
            not_usable_reason="facts_changed",
            changed_facts=(),
            waiting=True,
            requested_at=NOW - timedelta(hours=hours_ago),
            expires_at=NOW + timedelta(hours=20),
        ),
        **more,
    )


def claim(payment_id: str | None = None, **more: Any) -> StatementRecord:
    return replace(
        StatementRecord(
            message_id=number("message"),
            number=1,
            kind=ClaimKind.PAYMENT_MADE,
            certainty="stated",
            amount_minor=None,
            payment_id=payment_id,
            sent_at=NOW - timedelta(minutes=20),
        ),
        **more,
    )


def registered(order_id: str, status: str = "pending", **more: Any) -> OrderRecord:
    return replace(
        OrderRecord(
            order_id,
            ("registered",),
            (),
            registration=status,
            history_length=1,
            open=True,
            amount_minor=AMOUNT,
            currency="INR",
        ),
        **more,
    )


def with_order(purchase: PurchaseFacts, order: OrderRecord) -> PurchaseFacts:
    return replace(purchase, orders=(*purchase.orders, order))


def paid_elsewhere() -> PurchaseFacts:
    return facts(
        11,
        [
            payment("N1A", FAILED, opened_case=True, hours=5),
            payment("N1B", CAPTURED, order="order_new_2", hours=2, method="card"),
        ],
        "purchase_already_paid",
        marked_paid=True,
    )


def kept_twice_with_a_refund() -> PurchaseFacts:
    return facts(
        12,
        [
            payment("N2A", FAILED, opened_case=True, hours=9),
            payment("N2B", CAPTURED, order="order_new_2", hours=7),
            payment("N2C", CAPTURED, order="order_new_3", hours=5, refunded_minor=AMOUNT),
            payment("N2D", CAPTURED, order="order_new_4", hours=3, refunded_minor=10_000),
        ],
        "purchase_already_paid",
        marked_paid=True,
        double_payment_open=True,
    )


def outage_on_an_open_payment() -> PurchaseFacts:
    return facts(
        13,
        [
            uncertain("N3A", opened_case=True, hours=40),
            payment("N3B", FAILED, order="order_new_2", method="card", hours=2),
        ],
        "incident_circuit_breaker",
        "uncertain_failure_hold",
        incidents=(outage(), outage("wallet")),
    )


def approval_before_a_payment() -> PurchaseFacts:
    return facts(
        14,
        [
            payment("N4A", FAILED, opened_case=True, hours=6),
            payment("N4B", AUTHORIZED, order="order_new_2", hours=0.5),
        ],
        "uncertain_failure_hold",
        approvals=(approval(),),
    )


def claim_about_a_failed_payment() -> PurchaseFacts:
    named = payment("N5B", FAILED, order="order_new_2", hours=4)
    return facts(
        15,
        [payment("N5A", FAILED, opened_case=True, hours=6), named],
        "customer_message_open",
        statements=(claim(named.payment_id, amount_minor=AMOUNT),),
    )


def claim_and_an_unchecked_order() -> PurchaseFacts:
    return with_order(
        facts(
            16,
            [payment("N6A", FAILED, opened_case=True, hours=6)],
            "customer_message_open",
            "order_registration_open",
            statements=(claim(certainty="unsure"),),
        ),
        registered("order_new_9"),
    )


def disagreeing_sources() -> PurchaseFacts:
    said = (
        seen("N7-notice", "verified_webhook", "captured", hours=6),
        seen("N7-old", "provider_payment_api", "captured", hours=5),
        seen("N7-new", "provider_payment_api", "failed", hours=1),
        seen("N7-guess", "merchant_database", "pending", hours=1, verified=False),
    )
    return facts(
        17,
        [
            payment(
                "N7A",
                FAILED,
                opened_case=True,
                ledger=said,
                truth=Truth.SOURCE_CONFLICT,
                conflict_codes=("provider_statuses_disagree",),
            )
        ],
        "payment_evidence_conflict",
    )


NEW_CASES = {
    case.__name__: case
    for case in (
        paid_elsewhere,
        kept_twice_with_a_refund,
        outage_on_an_open_payment,
        approval_before_a_payment,
        claim_about_a_failed_payment,
        claim_and_an_unchecked_order,
        disagreeing_sources,
    )
}
