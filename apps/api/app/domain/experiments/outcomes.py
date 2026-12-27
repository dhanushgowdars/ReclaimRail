"""What became of a purchase, seen after the same waiting time for everybody.

Every assigned purchase has one outcome: also one that nobody wrote to, that was stopped or
refused, or that the customer paid without us. The only source is what was paid and returned for
the whole purchase, on every known order. A recovery credit is not a source: it exists only for
payments on our own routes, so it would miss customers who paid by themselves (DEC-203).
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Final

from app.domain.experiments.assignment import Assignment, aware


@dataclass(frozen=True, slots=True)
class OutcomeRule:
    """Paid or not is decided after `window`, and read after a further `reports_in`."""

    window: timedelta = timedelta(days=7)
    reports_in: timedelta = timedelta(days=1)

    def __post_init__(self) -> None:
        if self.window <= timedelta(0) or self.reports_in < timedelta(0):
            raise ValueError("An outcome needs a waiting time")

    def ready_at(self, assignment: Assignment) -> datetime:
        return assignment.assigned_at + self.window + self.reports_in


DEFAULT_RULE: Final = OutcomeRule()


class Result(StrEnum):
    PAID = "paid"
    # Paid in time and fully given back. Not a success.
    RETURNED = "returned"
    NOT_PAID = "not_paid"
    # The provider's state is not known. Never counted as unpaid.
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class Capture:
    payment_id: str
    amount_minor: int
    captured_at: datetime


@dataclass(frozen=True, slots=True)
class Return:
    refund_id: str
    payment_id: str
    amount_minor: int
    returned_at: datetime


@dataclass(frozen=True, slots=True)
class PurchaseMoney:
    """Confirmed money of one purchase, all orders and all routes together."""

    purchase_id: str
    price_minor: int
    currency: str
    captures: tuple[Capture, ...] = ()
    returns: tuple[Return, ...] = ()
    # False while a payment is in progress, or an order could not be read.
    state_known: bool = True

    def __post_init__(self) -> None:
        amounts = [self.price_minor]
        amounts += [item.amount_minor for item in self.captures]
        amounts += [item.amount_minor for item in self.returns]
        if any(type(amount) is not int or amount <= 0 for amount in amounts):
            raise ValueError("Amounts are positive whole minor units")
        if len(self.currency) != 3 or not self.currency.isupper():
            raise ValueError("Money needs a currency")
        paid = {item.payment_id: item.amount_minor for item in self.captures}
        if len(paid) != len(self.captures) or len({r.refund_id for r in self.returns}) != len(
            self.returns
        ):
            raise ValueError("A payment or a return is listed twice")
        for item in self.returns:
            paid[item.payment_id] = paid.get(item.payment_id, 0) - item.amount_minor
        if any(left < 0 for left in paid.values()):
            raise ValueError("More was returned than was paid")
        for moment in (
            *(item.captured_at for item in self.captures),
            *(item.returned_at for item in self.returns),
        ):
            aware(moment, "A payment")


@dataclass(frozen=True, slots=True)
class Outcome:
    purchase_id: str
    result: Result
    # What the shop still has of this sale. At most the price.
    kept_minor: int
    price_minor: int
    currency: str
    read_at: datetime
    version: int = 1

    @property
    def success(self) -> bool:
        return self.result is Result.PAID


def _kept(money: PurchaseMoney, until: datetime, read_at: datetime) -> int | None:
    """What is left of the sale. None: nothing was paid in time.

    Money above the price belongs to a double payment. Giving that back takes nothing from the
    sale, whichever of the two payments is returned.
    """
    # At the same moment a payment comes before a return.
    moves = [(item.captured_at, 0, item.amount_minor) for item in money.captures]
    moves += [(item.returned_at, 1, -item.amount_minor) for item in money.returns]
    balance, kept = 0, None
    for at, is_return, amount in sorted(moves):
        if at > read_at:
            break
        balance += amount
        if is_return:
            kept = None if kept is None else min(kept, max(balance, 0))
        elif at <= until:
            kept = min(money.price_minor, balance)
    return kept


def outcome_of(
    assignment: Assignment,
    money: PurchaseMoney | None,
    *,
    read_at: datetime,
    rule: OutcomeRule = DEFAULT_RULE,
    price_minor: int | None = None,
    currency: str | None = None,
) -> Outcome | None:
    """None until the waiting time is over, also for a purchase that is paid already.

    Without any record of its money the outcome is unknown; `price_minor` and `currency` then come
    from the assignment. A payment before the assignment counts as paid: it falls into both groups
    alike, and nobody who was assigned is left out.
    """
    if aware(read_at, "Reading") < rule.ready_at(assignment):
        return None
    if money is None:
        if price_minor is None or currency is None:
            raise ValueError("Without records the price and the currency must be given")
        money = PurchaseMoney(assignment.purchase_id, price_minor, currency, state_known=False)
    if money.purchase_id != assignment.purchase_id:
        raise ValueError("The money belongs to another purchase")
    kept = _kept(money, assignment.assigned_at + rule.window, read_at)
    if kept:
        result = Result.PAID
    elif not money.state_known:
        result = Result.UNKNOWN
    else:
        result = Result.NOT_PAID if kept is None else Result.RETURNED
    return Outcome(
        purchase_id=money.purchase_id,
        result=result,
        kept_minor=kept or 0,
        price_minor=money.price_minor,
        currency=money.currency,
        read_at=read_at,
    )


def next_version(earlier: Outcome | None, now: Outcome) -> Outcome:
    """The outcome to store. A later return or report makes a new version, never a correction."""
    if earlier is None:
        return now
    if earlier.purchase_id != now.purchase_id or now.read_at < earlier.read_at:
        raise ValueError("Only a later look at the same purchase makes a new version")
    same = replace(now, read_at=earlier.read_at, version=earlier.version) == earlier
    return earlier if same else replace(now, version=earlier.version + 1)


@dataclass(frozen=True, slots=True)
class AssignedPurchase:
    """The price is the one known at the assignment, so it cannot depend on the group."""

    assignment: Assignment
    price_minor: int
    currency: str
    # None: the waiting time is not over.
    outcome: Outcome | None = None

    def __post_init__(self) -> None:
        if type(self.price_minor) is not int or self.price_minor <= 0:
            raise ValueError("Amounts are positive whole minor units")
        if self.outcome is not None and (
            self.outcome.purchase_id != self.assignment.purchase_id
            or self.outcome.currency != self.currency
        ):
            raise ValueError("The outcome belongs to another purchase or currency")


def finish(
    purchases: Iterable[AssignedPurchase],
    money: Mapping[str, PurchaseMoney],
    *,
    read_at: datetime,
    rule: OutcomeRule = DEFAULT_RULE,
) -> tuple[AssignedPurchase, ...]:
    """Every purchase that goes in comes out. A missing record is unknown, never left out."""
    done = []
    for item in purchases:
        outcome = outcome_of(
            item.assignment,
            money.get(item.assignment.purchase_id),
            read_at=read_at,
            rule=rule,
            price_minor=item.price_minor,
            currency=item.currency,
        )
        done.append(
            item if outcome is None else replace(item, outcome=next_version(item.outcome, outcome))
        )
    return tuple(done)
