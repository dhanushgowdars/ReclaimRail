"""What stored payments say about money: certain, late, returned or not known (DEC-202)."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from random import Random

import pytest

from app.domain.experiments.assignment import ControlSettings, Group, assign
from app.domain.experiments.estimate import estimate
from app.domain.experiments.outcomes import AssignedPurchase, Outcome, Result, outcome_of
from app.domain.payments import PaymentState
from app.services.commercial_measurement_service import SAYS
from app.services.purchase_outcome_reader import SeenEvent, SeenPayment, _refunded, money_of

START = datetime(2026, 11, 1, 10, tzinfo=UTC)
PRICE = 80_000


def day(number: float) -> datetime:
    return START + timedelta(days=number)


DRAWN = assign(ControlSettings("shop"), purchase_id="p", secret="only-for-tests-" * 3, now=START)


def signed(at: float, refunded: int = 0) -> SeenEvent:
    return SeenEvent(day(at), True, day(at + 0.01), refunded)


def asked(began: float, seen: float, refunded: int = 0) -> SeenEvent:
    """An answer of Razorpay's API. It has the time at which the payment began."""
    return SeenEvent(day(began), False, day(seen), refunded)


def paid(*events: SeenEvent, began: float = 1, **changes) -> SeenPayment:
    base = SeenPayment("pay", PRICE, "INR", PaymentState.CAPTURED, day(began), events=events)
    return replace(base, **changes)


def read(*payments: SeenPayment, at: float = 8, **changes) -> Outcome:
    money = money_of(
        DRAWN, price_minor=PRICE, currency="INR", payments=payments, read_at=day(at), **changes
    )
    return outcome_of(DRAWN, money, read_at=day(at))


FAILED = paid(state=PaymentState.FAILED)


@pytest.mark.parametrize(
    ("payments", "result"),
    [
        ((), Result.NOT_PAID),
        ((FAILED,), Result.NOT_PAID),
        ((replace(FAILED, undecided=True),), Result.UNKNOWN),
        ((paid(state=PaymentState.AUTHORIZED),), Result.UNKNOWN),
        ((paid(state=PaymentState.CREATED),), Result.UNKNOWN),
        ((paid(state=PaymentState.UNKNOWN),), Result.UNKNOWN),
        ((paid(signed(1), currency="USD"),), Result.UNKNOWN),
        ((paid(signed(1)),), Result.PAID),
        # Paid for certain is paid, whatever else is still open.
        ((paid(signed(1)), replace(FAILED, payment_id="b", undecided=True)), Result.PAID),
        ((paid(signed(7.5), began=7.4),), Result.NOT_PAID),
        ((paid(),), Result.UNKNOWN),
    ],
)
def test_only_what_is_certain_is_called_paid_or_unpaid(payments, result) -> None:
    assert read(*payments).result is result


@pytest.mark.parametrize(
    ("began", "seen", "result"),
    [
        (1, 2, Result.PAID),
        (6.5, 7.5, Result.UNKNOWN),
        (7.2, 7.5, Result.NOT_PAID),
    ],
)
def test_an_answer_of_the_api_names_two_times_between_which_it_happened(
    began: float, seen: float, result: Result
) -> None:
    assert read(paid(asked(began, seen), began=began)).result is result


def test_a_signed_event_says_more_than_an_answer_of_the_api() -> None:
    assert read(paid(asked(6.5, 7.5), signed(6.9), began=6.5)).result is Result.PAID


def test_open_reports_and_missing_payments_are_not_called_unpaid() -> None:
    assert read(orders_open=True).result is Result.UNKNOWN
    assert read(payment_missing=True).result is Result.UNKNOWN
    assert read(paid(signed(1)), payment_missing=True).result is Result.PAID
    # Another payment that came late or went back does not answer for the missing one.
    assert read(paid(signed(7.5)), payment_missing=True).result is Result.UNKNOWN
    back = paid(signed(1), signed(2, PRICE), refunded_minor=PRICE)
    assert read(back, payment_missing=True).result is Result.UNKNOWN


@pytest.mark.parametrize("state", ["authorized", "failed", "captured"])
def test_what_began_after_the_window_changes_nothing(state: str) -> None:
    late = paid(began=7.5, state=PaymentState(state), undecided=True)
    assert read(late, at=10).result is Result.NOT_PAID


@pytest.mark.parametrize(
    ("payment", "kept", "result"),
    [
        (paid(signed(1), signed(3, 30_000), refunded_minor=30_000), 50_000, Result.PAID),
        # The total is told, not each return. Told twice it is still one.
        (
            paid(signed(1), signed(3, 30_000), signed(4, 30_000), refunded_minor=30_000),
            50_000,
            Result.PAID,
        ),
        (
            paid(signed(1), signed(5, PRICE), signed(3, 30_000), refunded_minor=PRICE),
            0,
            Result.RETURNED,
        ),
        # Known from the payment alone, and only from the return itself.
        (paid(signed(1), refunded_minor=PRICE, state=PaymentState.REFUNDED), 0, Result.RETURNED),
        (
            paid(asked(1, 2, PRICE), refunded_minor=PRICE, state=PaymentState.REFUNDED),
            0,
            Result.RETURNED,
        ),
        (paid(signed(1), signed(3, 2 * PRICE), refunded_minor=2 * PRICE), 0, Result.RETURNED),
    ],
)
def test_returns_are_counted_once_and_never_beyond_the_payment(payment, kept, result) -> None:
    found = read(payment)
    assert (found.kept_minor, found.result) == (kept, result)


def test_one_of_two_payments_given_back_leaves_the_sale() -> None:
    twice = paid(signed(2), signed(3, PRICE), payment_id="b", refunded_minor=PRICE)
    assert read(paid(signed(1)), twice).kept_minor == PRICE


@pytest.mark.parametrize(
    ("entity", "total"),
    [
        ({"amount": 5, "status": "captured", "amount_refunded": 2}, 2),
        ({"amount": 5, "status": "refunded"}, 5),
        ({"amount": 5, "status": "captured", "amount_refunded": None}, 0),
        ({"amount": 5, "status": "captured", "amount_refunded": True}, 0),
        ({}, 0),
    ],
)
def test_the_total_given_back_is_read_from_the_event(entity, total) -> None:
    assert _refunded(entity) == total


def test_no_finding_is_worded_as_no_effect() -> None:
    assert "no proof of no effect" in SAYS[next(f for f in SAYS if f.name == "NOT_KNOWN")]
    assert sum("no effect" in words.lower() for words in SAYS.values()) == 1


MANY_SMALL = ((1_000, 0.95), (30_000, 0.05))  # Rs 10 and Rs 300, inside one band
THREE = ((60_000, 0.70), (400_000, 0.25), (5_000_000, 0.05))  # one in each band


def played(prices, alone, after, *, control: int, contacted: int, luck: Random):
    """Invented purchases with exactly these sizes of the groups, all of one shop."""
    items = []
    for size, group, chance in (
        (control, Group.CONTROL, alone),
        (contacted, Group.CONTACTED, after),
    ):
        for number in range(size):
            price = luck.choices([p for p, _ in prices], [w for _, w in prices])[0]
            name = f"{group}-{number}"
            draw = 0 if group is Group.CONTROL else 999_999
            drawn = replace(DRAWN, purchase_id=name, group=group, control_ppm=100_000, draw=draw)
            kept = price if luck.random() < chance else 0
            result = Result.PAID if kept else Result.NOT_PAID
            outcome = Outcome(name, result, kept, price, "INR", day(8), 1)
            items.append(AssignedPurchase(drawn, price, "INR", outcome))
    return items


@pytest.mark.parametrize(
    ("prices", "alone", "after"),
    [(MANY_SMALL, 0.1, 0.1), (MANY_SMALL, 0.1, 0.15), (THREE, 0.1, 0.1), (THREE, 0.1, 0.15)],
)
def test_the_range_for_money_contains_the_truth_as_often_as_it_says(prices, alone, after) -> None:
    """A second check of the method, with prices that the declared study of C1 did not have.

    One in twenty purchases is many times as large, and only 100 customers are left alone. The
    limit of 93% is that of the declared study.
    """
    luck, times = Random(f"money range, C2, {prices}, {after}"), 400
    truth = (after - alone) * sum(price * weight for price, weight in prices)
    ours = usual = 0
    for _ in range(times):
        items = played(prices, alone, after, control=100, contacted=900, luck=luck)
        found = estimate(items).money_per_purchase_minor
        assert found is not None
        ours += found.whole.low <= truth <= found.whole.high
        groups = [
            [item.outcome.kept_minor for item in items if item.assignment.group is group]
            for group in (Group.CONTACTED, Group.CONTROL)
        ]
        means = [sum(group) / len(group) for group in groups]
        spread = sum(
            sum((value - mean) ** 2 for value in group) / len(group) ** 2
            for group, mean in zip(groups, means, strict=True)
        )
        # What usual resampling comes to: only the spread that a small group happens to show.
        usual += abs(means[0] - means[1] - truth) <= 1.96 * spread**0.5
    print(f"covered: ours {ours / times:.3f}, usual {usual / times:.3f}")
    assert ours / times >= 0.93
    assert usual / times < 0.90


def test_a_return_that_failed_is_no_return_and_an_unclear_one_is_no_answer() -> None:
    told = (signed(1), signed(3, PRICE), replace(signed(4), about_a_refund=True))
    assert read(paid(*told)).kept_minor == PRICE
    assert read(paid(*told)).result is Result.PAID
    # Of two returns only the one that stands.
    assert read(paid(signed(1), signed(3, PRICE), refunded_minor=30_000)).kept_minor == 50_000
    assert read(paid(*told, refund_unclear=True)).result is Result.UNKNOWN


def test_the_time_of_a_failed_refund_is_not_the_time_of_the_payment() -> None:
    # Only a word about the payment itself says when it was made.
    only_the_refund = paid(replace(signed(3), about_a_refund=True), asked(1, 2))
    assert read(only_the_refund) == read(paid(asked(1, 2)))
