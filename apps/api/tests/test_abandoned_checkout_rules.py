"""Who left before the first try to pay? "Not known" is not "nobody" (AR-08, T-23)."""

from dataclasses import fields, replace
from datetime import UTC, datetime, timedelta

import pytest

from app.domain.abandoned.rules import (
    LONGEST_WAIT,
    SHORTEST_WAIT,
    AbandonedCheckout,
    CheckoutState,
    ReportedOrder,
    ReportedPurchase,
    count,
    judge,
)
from app.domain.purchase_endings.reports import Standing, StopReason

START = datetime(2026, 12, 28, 10, tzinfo=UTC)
AFTER = timedelta(hours=1)
LATER = START + timedelta(minutes=70)
ORDER = ReportedOrder("order_1", 49_900, "INR", START, True, START + timedelta(minutes=65))
PURCHASE = ReportedPurchase("acc_shop", "A-1", (ORDER,), tried=False, paid=False)


def state(purchase: ReportedPurchase = PURCHASE, now: datetime = LATER) -> CheckoutState:
    return judge(purchase, now=now, after=AFTER)


def with_order(**changes: object) -> ReportedPurchase:
    return replace(PURCHASE, orders=(replace(ORDER, **changes),))  # type: ignore[arg-type]


def test_nobody_tried_and_razorpay_said_so_after_the_time() -> None:
    assert state() is CheckoutState.ABANDONED
    assert state(now=START + timedelta(minutes=59)) is CheckoutState.NOT_YET


@pytest.mark.parametrize(
    "changes",
    [
        {"empty_at": None},
        # Asked before the time was over: the customer may have tried since.
        {"empty_at": START + timedelta(minutes=59)},
        {"confirmed": False},
    ],
)
def test_without_a_fresh_answer_it_is_not_sure(changes: dict[str, object]) -> None:
    assert state(with_order(**changes)) is CheckoutState.NOT_SURE


def test_a_try_a_payment_and_an_end_come_first() -> None:
    assert state(replace(PURCHASE, tried=True)) is CheckoutState.TRIED
    assert state(replace(PURCHASE, tried=True, paid=True)) is CheckoutState.PAID
    for found in (
        Standing(ended=StopReason.CANCELLED),
        Standing(amount_minor=1, currency="INR"),
        Standing(amount_unclear=True),
    ):
        assert state(replace(PURCHASE, standing=found)) is CheckoutState.ENDED


def test_a_new_order_starts_the_time_again_and_every_order_must_be_empty() -> None:
    newer = replace(
        ORDER,
        order_id="order_2",
        registered_at=START + timedelta(minutes=30),
        empty_at=START + timedelta(minutes=95),
    )
    both = replace(PURCHASE, orders=(ORDER, newer))
    assert state(both) is CheckoutState.NOT_YET
    late = START + timedelta(minutes=100)
    assert state(both, late) is CheckoutState.NOT_SURE, "the older one was asked too early"
    first = replace(ORDER, empty_at=late)
    assert state(replace(PURCHASE, orders=(first, newer)), late) is CheckoutState.ABANDONED


@pytest.mark.parametrize("after", [SHORTEST_WAIT / 2, LONGEST_WAIT * 2, timedelta(0)])
def test_the_time_can_be_set_within_bounds(after: timedelta) -> None:
    with pytest.raises(ValueError, match="waiting time"):
        judge(PURCHASE, now=LATER, after=after)
    assert judge(PURCHASE, now=LATER, after=SHORTEST_WAIT) is CheckoutState.ABANDONED


def test_the_counts_hold_every_purchase_once_and_only_abandoned_money() -> None:
    dollars = with_order(currency="USD", amount_minor=7)
    found = count([PURCHASE, dollars, replace(PURCHASE, paid=True)], now=LATER, after=AFTER)
    assert sum(found.states.values()) == 3 and set(found.states) == set(CheckoutState)
    assert found.abandoned_minor == {"INR": 49_900, "USD": 7}


def test_an_entry_has_no_room_for_a_contact_a_case_or_a_reminder() -> None:
    names = " ".join(field.name for field in fields(AbandonedCheckout))
    for word in ("contact", "phone", "email", "channel", "case", "remind", "message", "url"):
        assert word not in names
    with pytest.raises(ValueError, match="order"):
        replace(PURCHASE, orders=())
