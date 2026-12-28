"""What to do with a payment of a purchase that the shop has ended or changed.

The payment is stored and proven as any other: nothing here changes a payment, a purchase or a
credit, and a payment is never turned away. It only says that a person has to look, because the
shop will not deliver and the customer has paid.
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from app.domain.payments import PaymentState
from app.domain.purchase_endings.reports import Standing, StopReason, why_not_to_ask

# Money that arrived, or that is held for the shop.
HAS_MONEY: Final = frozenset({PaymentState.AUTHORIZED, PaymentState.CAPTURED})


@dataclass(frozen=True, slots=True)
class PaymentSeen:
    """One payment as our own records show it."""

    payment_id: str
    state: PaymentState
    amount_minor: int
    refunded_minor: int
    currency: str


class LatePaymentReason(StrEnum):
    PAID_AND_CANCELLED = "paid_and_cancelled"
    PAID_AND_EXPIRED = "paid_and_expired"
    PAID_ANOTHER_AMOUNT = "paid_another_amount"
    PAID_WHILE_AMOUNT_UNCLEAR = "paid_while_amount_unclear"


_REASONS: Final = {
    StopReason.CANCELLED: LatePaymentReason.PAID_AND_CANCELLED,
    StopReason.EXPIRED: LatePaymentReason.PAID_AND_EXPIRED,
    StopReason.AMOUNT_CHANGED: LatePaymentReason.PAID_ANOTHER_AMOUNT,
    StopReason.AMOUNT_UNCLEAR: LatePaymentReason.PAID_WHILE_AMOUNT_UNCLEAR,
}


def why_a_person_looks(payment: PaymentSeen, found: Standing) -> LatePaymentReason | None:
    """It does not matter which came first, the payment or the report: both need the same look."""
    if payment.state not in HAS_MONEY or payment.refunded_minor >= payment.amount_minor:
        return None
    stop = why_not_to_ask(found, amount_minor=payment.amount_minor, currency=payment.currency)
    return _REASONS[stop] if stop is not None else None
