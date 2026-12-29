"""The result as plain data that a person can read and anybody can calculate again."""

from typing import Any, Final

from app.reconciliation.compare import Code, Difference, Finding, PurchaseCheck, Unknown
from app.reconciliation.money import Doubt

LIMIT: Final = (
    "Both calculations read the same stored raw events. An event that never reached us is missing "
    "in both."
)

MEANING: Final[dict[Code, str]] = {
    Difference.PAYMENT_NOT_COUNTED: "A payment succeeded, and our records do not count it.",
    Difference.PAYMENT_WITHOUT_SUCCESS: "Our records count a payment that never succeeded.",
    Difference.PAYMENT_AMOUNT: "The amount of a payment is stored wrongly.",
    Difference.PAYMENT_IN_ANOTHER_PURCHASE: "A payment is counted for the wrong purchase.",
    Difference.RETURNED_AMOUNT: "The amount that was given back is stored wrongly.",
    Difference.STARTED_AMOUNT: "The amount that is on its way back is stored wrongly.",
    Difference.UNCLEAR_AMOUNT: "Our records are sure where the events are not, or the reverse.",
    Difference.PURCHASE_NOT_PAID: "The purchase is stored as paid, and no payment succeeded.",
    Difference.PURCHASE_IS_PAID: "The purchase is stored as unpaid, and a payment succeeded.",
    Difference.DOUBLE_PAYMENT_NOT_MARKED: "Two payments succeeded, and nobody was warned.",
    Difference.NO_DOUBLE_PAYMENT: "A second payment is reported that never succeeded.",
    Difference.CREDIT_WITHOUT_PAYMENT: "Recovered money is claimed without a payment.",
    Difference.CREDIT_NOT_THROUGH_US: "A payment is claimed as recovered that did not come to us.",
    Difference.CREDIT_AMOUNT: "The recovered amount is not the amount that was paid.",
    Difference.CREDIT_REVERSED: "Money went back, and the recovered amount does not show it right.",
    Difference.CREDITED_TWICE: "One payment is claimed as recovered more than once.",
    Difference.CREDIT_MISSING: "A payment came through us, and it is not in the ledger.",
    Difference.CREDIT_BASIS: "The credit names the wrong way in which the customer paid.",
    Difference.PREVENTED_WITHOUT_PAYMENT: "A prevented double payment is claimed without cause.",
    Difference.PREVENTED_AMOUNT: "The amount of a prevented double payment is wrong.",
    Difference.RESULT_TO_SHOP: "The shop was told something that the events contradict.",
    Unknown.NO_EVENTS: "We hold no event about this purchase.",
    Unknown.PAYMENT_NOT_IN_EVENTS: "Our records name a payment of which we hold no event.",
    Unknown.LINK_PAYMENT_NOT_IN_EVENTS: "We hold no event about the payment on our link.",
    Unknown.ROUTE_NOT_IN_EVENTS: "The events do not say that the payment was made on our link.",
    Unknown.EVENTS_DISAGREE: "The events contradict each other about this payment.",
    Unknown.EVENT_UNREADABLE: "An event about this purchase cannot be read.",
    Unknown.EVENT_REJECTED: "The event was refused when it came. A person has to look.",
    Unknown.STILL_WORKING: "The work on this purchase is not finished yet.",
    Unknown.JOIN_PENDING: "Two orders of one purchase are being put together.",
    Unknown.RESULT_IS_OLDER: "Something happened after the last message to the shop.",
    Unknown.CHECK_FAILED: "The check itself failed for this purchase.",
    Doubt.REFUND_AGAINST_ITSELF: "Razorpay's events about a refund contradict each other.",
    Doubt.TOTAL_WENT_DOWN: "Razorpay's total of refunds went down, and no refund failed.",
    Doubt.MORE_THAN_PAID: "More was given back than was paid, says Razorpay.",
    Doubt.FAILED_STILL_IN_TOTAL: "A refund failed, and Razorpay's total may still contain it.",
    Doubt.NEWEST_ANSWER_MAY_BE_OLD: "Razorpay's newest answer may show an earlier moment.",
    Doubt.MAYBE_ONE_REFUND: "Two notes of Razorpay may be about one refund or about two.",
    Doubt.NEWEST_TOTAL_IS_LOWER: "Razorpay's newest total is lower than what is known.",
}


def _finding(item: Finding) -> dict[str, Any]:
    return {
        "verdict": item.verdict.value,
        "code": item.code.value,
        "meaning": MEANING[item.code],
        "about": item.about,
        "calculated": item.calculated,
        "stored": item.stored,
        "event_ids": list(item.events),
    }


def as_report(check: PurchaseCheck) -> dict[str, Any]:
    """No name, phone number, e-mail address or payload. Amounts are in the smallest unit."""
    return {
        "purchase_id": str(check.purchase_id),
        "purchase_reference": check.reference,
        "account_id": check.account_id,
        "verdict": check.verdict.value,
        "calculated_from_events": {
            "currency": check.currency,
            "paid_minor": check.paid_minor,
            "returned_minor": check.returned_minor,
            "credited_minor": check.credited_minor,
            "kept_payments": check.kept_payments,
            "payments": [
                {
                    "payment_id": payment.payment_id,
                    "order_id": payment.order_id,
                    "amount_minor": payment.amount_minor,
                    "paid": payment.paid,
                    "returned_minor": payment.returned_minor,
                    "returned_at_most_minor": payment.returned_at_most_minor,
                    "through_us": payment.through_us,
                    "event_ids": list(payment.events),
                }
                for payment in check.payments
            ],
        },
        "findings": [_finding(item) for item in check.findings],
        "evidence_sha256": check.evidence_sha256,
    }
