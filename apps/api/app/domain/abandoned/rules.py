"""Says whether a customer left before the first try to pay.

"No payment is known" is not "nobody tried". So a checkout counts as abandoned only after Razorpay
confirmed every order of the purchase and was asked again **after** the waiting time was over.

Nothing here opens a case, asks for permission or writes to anybody. A person who never tried to pay
gave no sign that a message is welcome. Whether they may be reminded is a decision of the owner.
"""

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Final

from app.domain.purchase_endings.reports import NOTHING_REPORTED, Standing, why_not_to_ask

SHORTEST_WAIT: Final = timedelta(minutes=5)
LONGEST_WAIT: Final = timedelta(days=6)


@dataclass(frozen=True, slots=True)
class ReportedOrder:
    order_id: str
    amount_minor: int
    currency: str
    registered_at: datetime
    # Razorpay confirmed the order, and nothing about it waits for a person.
    confirmed: bool
    # The last time Razorpay answered and showed no payment. None: it never did.
    empty_at: datetime | None


@dataclass(frozen=True, slots=True)
class ReportedPurchase:
    account_id: str
    purchase_number: str
    orders: tuple[ReportedOrder, ...]
    # A try on any order of the purchase, also on one the shop did not report.
    tried: bool
    paid: bool
    standing: Standing = NOTHING_REPORTED

    def __post_init__(self) -> None:
        if not self.orders:
            raise ValueError("A reported purchase has at least one order")

    @property
    def newest(self) -> ReportedOrder:
        return max(self.orders, key=lambda order: (order.registered_at, order.order_id))


class CheckoutState(StrEnum):
    PAID = "paid"
    TRIED = "tried"
    # The shop cancelled it, it expired, or it costs something else now.
    ENDED = "ended"
    NOT_YET = "not_yet"
    # The time is over, but Razorpay has not confirmed that nobody tried.
    NOT_SURE = "not_sure"
    ABANDONED = "abandoned"


def check_wait(after: timedelta) -> timedelta:
    if not SHORTEST_WAIT <= after <= LONGEST_WAIT:
        raise ValueError("The waiting time must be between 5 minutes and 6 days")
    return after


def judge(purchase: ReportedPurchase, *, now: datetime, after: timedelta) -> CheckoutState:
    if purchase.paid:
        return CheckoutState.PAID
    if purchase.tried:
        return CheckoutState.TRIED
    newest = purchase.newest
    if why_not_to_ask(
        purchase.standing, amount_minor=newest.amount_minor, currency=newest.currency
    ):
        return CheckoutState.ENDED
    # A new order means that the customer came back. The time starts again.
    over = newest.registered_at + check_wait(after)
    if now < over:
        return CheckoutState.NOT_YET
    if all(
        order.confirmed and order.empty_at is not None and order.empty_at >= over
        for order in purchase.orders
    ):
        return CheckoutState.ABANDONED
    return CheckoutState.NOT_SURE


@dataclass(frozen=True, slots=True)
class AbandonedCheckout:
    """One purchase on the list. It has no contact, no permission and no next step."""

    account_id: str
    purchase_number: str
    order_id: str
    amount_minor: int
    currency: str
    order_registered_at: datetime
    waited: timedelta
    noticed_at: datetime
    # What happened later. None: nothing yet.
    later: CheckoutState | None = None
    later_at: datetime | None = None

    @property
    def key(self) -> tuple[str, str, str]:
        """A newer order of the same purchase that is abandoned too is another entry."""
        return self.account_id, self.purchase_number, self.order_id


@dataclass(frozen=True, slots=True)
class AbandonedCounts:
    """Shown apart. This is not money at risk of a recovery, and none of it was brought back."""

    states: Mapping[CheckoutState, int]
    abandoned_minor: Mapping[str, int]


def count(
    purchases: Iterable[ReportedPurchase], *, now: datetime, after: timedelta
) -> AbandonedCounts:
    states: Counter[CheckoutState] = Counter()
    money: Counter[str] = Counter()
    for purchase in purchases:
        state = judge(purchase, now=now, after=after)
        states[state] += 1
        if state is CheckoutState.ABANDONED:
            money[purchase.newest.currency] += purchase.newest.amount_minor
    return AbandonedCounts(
        states={state: states[state] for state in CheckoutState}, abandoned_minor=dict(money)
    )
