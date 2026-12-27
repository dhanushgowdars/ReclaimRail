"""Recovered through ReclaimRail: payments that came through our address or our link.

A separate number from a separate source, for daily work. It cannot say whether the customer would
have paid without us, so it never appears as extra money and never decides an outcome (DEC-203).
"""

from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class RouteCredit:
    """The plain values of one stored recovery credit."""

    purchase_id: str
    route: str
    amount_minor: int
    currency: str


@dataclass(frozen=True, slots=True)
class PaidThroughUs:
    payments: int
    amount_minor: int
    currency: str
    payments_by_route: dict[str, int]


def paid_through_us(credits: Iterable[RouteCredit]) -> tuple[PaidThroughUs, ...]:
    """One line for each currency."""
    items = tuple(credits)
    if len({item.purchase_id for item in items}) != len(items):
        raise ValueError("A purchase has at most one credit")
    if any(type(item.amount_minor) is not int or item.amount_minor <= 0 for item in items):
        raise ValueError("Amounts are positive whole minor units")
    lines = []
    for currency in sorted({item.currency for item in items}):
        of = [item for item in items if item.currency == currency]
        routes = sorted({item.route for item in of})
        lines.append(
            PaidThroughUs(
                payments=len(of),
                amount_minor=sum(item.amount_minor for item in of),
                currency=currency,
                payments_by_route={
                    route: sum(item.route == route for item in of) for route in routes
                },
            )
        )
    return tuple(lines)
