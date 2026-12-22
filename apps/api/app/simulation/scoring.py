"""Scores computed only from the saved log of a run.

One line per purchase. Totals are the sum of the lines. Money is in paise.
"""

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, fields
from typing import Any

from app.simulation.assumptions import DEFAULT_ASSUMPTIONS, SMALL_UNCERTAIN_SHARE, Assumptions
from app.simulation.purchases import FailureKind, PurchaseSet, SimulatedPurchase

Log = Sequence[Mapping[str, Any]]


@dataclass(frozen=True, slots=True)
class CaseScore:
    purchase: int
    kind: str
    amount_minor: int
    contact_allowed: bool
    paid: bool
    returned: bool
    kept_minor: int
    fees_minor: int
    message_cost_minor: int
    person_cost_minor: int
    complaint_cost_minor: int
    net_minor: int
    messages: int
    messages_without_permission: int
    messages_after_payment: int
    links: int
    double_payments: int
    double_payments_from_recovery: int
    person_tasks: int
    sold_by_link: bool
    # Unpaid, and the customer had already left when the first message was due.
    lost_while_waiting: bool


@dataclass(frozen=True, slots=True)
class Totals:
    purchases: int
    paid: int
    kept_minor: int
    fees_minor: int
    message_cost_minor: int
    person_cost_minor: int
    complaint_cost_minor: int
    net_minor: int
    messages: int
    messages_without_permission: int
    messages_after_payment: int
    links: int
    double_payments: int
    double_payments_from_recovery: int
    person_tasks: int
    lost_while_waiting: int


def _score(purchase: SimulatedPurchase, log: Log, a: Assumptions) -> CaseScore:
    checkout, hidden = purchase.checkout, purchase.hidden
    by_kind: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for entry in log:
        by_kind[entry["what"]].append(entry)
    payments, messages = by_kind["payment_succeeded"], by_kind["message_sent"]
    paid, returned = bool(payments), bool(by_kind["will_be_returned"])
    kept = checkout.amount_minor if paid and not returned else 0
    fees = sum(round(payment["amount_minor"] * a.payment_fee) for payment in payments)
    complaints = len(by_kind["customer_complained"])
    person_minutes = sum(entry["minutes"] for entry in by_kind["person_worked"])
    person_minutes += complaints * a.double_payment_minutes
    message_cost = len(messages) * a.message_cost_minor
    person_cost = round(person_minutes * a.person_cost_minor_per_minute)
    complaint_cost = complaints * a.complaint_cost_minor
    left_at = checkout.failed_at + hidden.gives_up_after
    return CaseScore(
        purchase=checkout.number,
        kind=hidden.kind.value,
        amount_minor=checkout.amount_minor,
        contact_allowed=checkout.contact_allowed,
        paid=paid,
        returned=returned,
        kept_minor=kept,
        fees_minor=fees,
        message_cost_minor=message_cost,
        person_cost_minor=person_cost,
        complaint_cost_minor=complaint_cost,
        net_minor=kept - fees - message_cost - person_cost - complaint_cost,
        messages=len(messages),
        messages_without_permission=sum(not entry["allowed"] for entry in messages),
        messages_after_payment=sum(bool(entry["already_paid"]) for entry in messages),
        links=len(by_kind["link_created"]),
        double_payments=len(by_kind["paid_twice"]),
        double_payments_from_recovery=sum(
            entry["caused_by"] == "recovery_link" for entry in by_kind["paid_twice"]
        ),
        person_tasks=len(by_kind["person_worked"]) + complaints,
        sold_by_link=paid and payments[0]["via"] == "link",
        lost_while_waiting=(
            not paid and checkout.contact_allowed and (not messages or messages[0]["at"] >= left_at)
        ),
    )


def score_cases(
    purchases: PurchaseSet, log: Log, assumptions: Assumptions = DEFAULT_ASSUMPTIONS
) -> tuple[CaseScore, ...]:
    per_purchase: dict[int, list[Mapping[str, Any]]] = defaultdict(list)
    for entry in log:
        if entry["purchase"] is not None:
            per_purchase[entry["purchase"]].append(entry)
    return tuple(
        _score(purchase, per_purchase[purchase.checkout.number], assumptions)
        for purchase in purchases.purchases
    )


def total(cases: Iterable[CaseScore]) -> Totals:
    cases = tuple(cases)
    sums = {
        item.name: sum(getattr(case, item.name) for case in cases)
        for item in fields(Totals)
        if item.name != "purchases"
    }
    return Totals(purchases=len(cases), **sums)


@dataclass(frozen=True, slots=True)
class Comparison:
    """One approach against doing nothing, purchase by purchase."""

    totals: Totals
    better_than_nothing_minor: int
    extra_sales: int
    sales_lost_by_acting: int
    extra_double_payments: int
    worse_cases: tuple[int, ...]
    # The same benefit per 100 failed payments if unclear failures were as rare as in
    # published UPI figures.
    better_per_100_if_unclear_is_rare_minor: int


def compare(cases: Sequence[CaseScore], nothing: Sequence[CaseScore]) -> Comparison:
    if [case.purchase for case in cases] != [case.purchase for case in nothing]:
        raise ValueError("Both runs must cover the same purchases")
    pairs = list(zip(cases, nothing, strict=True))
    gain = {case.purchase: case.net_minor - base.net_minor for case, base in pairs}
    totals = total(cases)

    def average(kinds: set[str]) -> float:
        gains = [gain[case.purchase] for case in cases if case.kind in kinds]
        return sum(gains) / len(gains) if gains else 0.0

    unclear = average({FailureKind.UNCERTAIN.value, FailureKind.OUTAGE.value})
    clear = average({FailureKind.CLEAR.value})
    return Comparison(
        totals=totals,
        better_than_nothing_minor=sum(gain.values()),
        extra_sales=sum(case.paid and not base.paid for case, base in pairs),
        sales_lost_by_acting=sum(base.paid and not case.paid for case, base in pairs),
        extra_double_payments=totals.double_payments - total(nothing).double_payments,
        worse_cases=tuple(number for number, value in gain.items() if value < 0),
        better_per_100_if_unclear_is_rare_minor=round(
            100 * (SMALL_UNCERTAIN_SHARE * unclear + (1 - SMALL_UNCERTAIN_SHARE) * clear)
        ),
    )


def as_dict(value: Totals | CaseScore | Comparison) -> dict[str, Any]:
    return asdict(value)
