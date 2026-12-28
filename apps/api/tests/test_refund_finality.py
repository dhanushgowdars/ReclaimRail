"""How much of a payment was really returned (contracts, section 45). No database."""

import random
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from itertools import permutations

import pytest

from app.domain.payments import (
    PaymentState,
    PaymentTransitionReason,
    RefundKind,
    RefundNotice,
    RefundPicture,
    ToldTotal,
    UnclearReason,
    decide_payment_transition,
    decide_settled_transition,
    read_refunds,
)

START = datetime(2026, 12, 1, tzinfo=UTC)
PRICE = 349_900
CREATED, PROCESSED, FAILED = RefundKind.CREATED, RefundKind.PROCESSED, RefundKind.FAILED


def at(minute: float) -> datetime:
    return START + timedelta(minutes=minute)


def said(
    kind: RefundKind, minute: float, amount: int = PRICE, refund: str = "rfnd_a", **changes
) -> RefundNotice:
    return replace(
        RefundNotice(refund, kind, amount, "INR", at(1), at(minute)),
        **changes,
    )


def total(minute: float, amount: int) -> ToldTotal:
    return ToldTotal(at(minute), amount, amount == PRICE)


def read(*words: RefundNotice | ToldTotal) -> RefundPicture:
    return read_refunds(
        amount_minor=PRICE,
        currency="INR",
        totals=[word for word in words if isinstance(word, ToldTotal)],
        notices=[word for word in words if isinstance(word, RefundNotice)],
    )


def money(picture: RefundPicture) -> tuple[int, int, int]:
    return picture.returned_minor, picture.started_minor, picture.unclear_minor


PART = 100_000


@pytest.mark.parametrize(
    ("words", "expected", "is_refunded"),
    [
        ((), (0, 0, 0), False),
        ((said(CREATED, 1),), (0, PRICE, 0), False),
        # Razorpay may put it into the total, and call the payment refunded, from the beginning.
        ((said(CREATED, 1), total(1, PRICE)), (0, PRICE, 0), False),
        ((said(PROCESSED, 2), total(2, PRICE)), (PRICE, 0, 0), True),
        ((said(CREATED, 1), said(PROCESSED, 2), total(2, PRICE)), (PRICE, 0, 0), True),
        # Returned in full, but nobody calls the payment refunded yet.
        ((said(PROCESSED, 2), total(2, 0)), (PRICE, 0, 0), False),
        ((said(FAILED, 3), total(3, 0)), (0, 0, 0), False),
        ((said(PROCESSED, 2), total(2, PRICE), said(FAILED, 3), total(3, 0)), (0, 0, 0), False),
        # The total is still the old one when the refund fails.
        ((said(PROCESSED, 2), total(2, PRICE), said(FAILED, 3)), (0, 0, 0), False),
        # Without a word about a single refund the total counts, as before.
        ((total(2, PRICE),), (PRICE, 0, 0), True),
        ((total(1, PART), total(2, 2 * PART)), (2 * PART, 0, 0), False),
        # Only a part, and several.
        ((said(PROCESSED, 2, PART), total(2, PART)), (PART, 0, 0), False),
        (
            (said(PROCESSED, 2, PART), said(CREATED, 3, PART, "rfnd_b"), total(3, 2 * PART)),
            (PART, PART, 0),
            False,
        ),
        (
            (said(PROCESSED, 2, PART), said(FAILED, 3, PART, "rfnd_b"), total(3, PART)),
            (PART, 0, 0),
            False,
        ),
        # The first failed and the second one, made later, succeeded.
        (
            (
                said(FAILED, 3),
                said(PROCESSED, 6, refund="rfnd_b", refund_created_at=at(5)),
                total(6, PRICE),
            ),
            (PRICE, 0, 0),
            True,
        ),
        # A refund from before ours was heard, and one that nobody told us about.
        ((total(0, PART), said(PROCESSED, 2, PART), total(2, 2 * PART)), (2 * PART, 0, 0), False),
        ((total(0, PART), said(FAILED, 2, PART), total(2, PART)), (PART, 0, 0), False),
        ((said(FAILED, 2, PART), total(5, 2 * PART)), (PART, 0, 0), False),
    ],
)
def test_only_what_was_processed_and_did_not_fail_is_returned(words, expected, is_refunded) -> None:
    picture = read(*words)
    assert (money(picture), picture.is_refunded) == (expected, is_refunded)
    assert picture.unclear_reason is None


@pytest.mark.parametrize(
    ("words", "unclear", "reason"),
    [
        # Processed after it had failed, or in the same second.
        ((said(FAILED, 2), said(PROCESSED, 3)), PRICE, UnclearReason.PROCESSED_AND_FAILED),
        ((said(FAILED, 2), said(PROCESSED, 2)), PRICE, UnclearReason.PROCESSED_AND_FAILED),
        ((said(PROCESSED, 2, PRICE + 1),), PRICE, UnclearReason.REFUND_DOES_NOT_FIT),
        ((said(PROCESSED, 2, currency="USD"),), PRICE, UnclearReason.REFUND_DOES_NOT_FIT),
        ((said(PROCESSED, 2, contradicts_itself=True),), PRICE, UnclearReason.REFUND_DOES_NOT_FIT),
        (
            (said(CREATED, 1, PART), said(PROCESSED, 2, 2 * PART)),
            2 * PART,
            UnclearReason.REFUND_DOES_NOT_FIT,
        ),
        (
            (said(PROCESSED, 2, 2 * PART), said(PROCESSED, 3, 2 * PART, "rfnd_b")),
            PRICE,
            UnclearReason.MORE_THAN_PAID,
        ),
        ((total(2, PRICE), total(3, 0)), PRICE, UnclearReason.TOTAL_LOWERED),
        ((said(PROCESSED, 2), total(2, PRICE), total(3, 0)), PRICE, UnclearReason.TOTAL_LOWERED),
        ((total(2, 2 * PART), total(3, PART)), PART, UnclearReason.TOTAL_LOWERED),
    ],
)
def test_words_that_contradict_each_other_are_neither_returned_nor_kept(
    words, unclear, reason
) -> None:
    picture = read(*words)
    assert (picture.unclear_minor, picture.unclear_reason) == (unclear, reason)
    assert picture.returned_minor <= PRICE - unclear
    assert not picture.is_refunded


def test_order_of_arrival_and_repeats_never_matter() -> None:
    story = (
        said(CREATED, 1),
        total(1, PRICE),
        said(PROCESSED, 2),
        total(2, PRICE),
        said(FAILED, 3),
        total(3, 0),
    )
    expected = read(*story)
    assert money(expected) == (0, 0, 0)
    assert {read(*order) for order in permutations(story)} == {expected}
    assert read(*story, *story[2:]) == expected


def test_whatever_is_told_no_money_is_counted_twice() -> None:
    draw = random.Random(20261228)  # noqa: S311 - only invented words
    for _ in range(5_000):
        words: list[RefundNotice | ToldTotal] = [
            said(
                draw.choice(list(RefundKind)),
                draw.randint(1, 6),
                draw.choice([PART, 2 * PART, PRICE]),
                draw.choice(["rfnd_a", "rfnd_b", "rfnd_c"]),
                contradicts_itself=draw.random() < 0.1,
            )
            for _ in range(draw.randint(0, 5))
        ] + [
            total(draw.randint(0, 6), draw.choice([0, PART, 2 * PART, PRICE]))
            for _ in range(draw.randint(0, 4))
        ]
        picture = read(*words)
        assert min(money(picture)) >= 0 and sum(money(picture)) <= PRICE, words
        assert (picture.unclear_minor > 0) == (picture.unclear_reason is not None), words
        assert not picture.is_refunded or picture.returned_minor == PRICE, words
        if not any(isinstance(word, ToldTotal) for word in words):
            processed = [w for w in words if isinstance(w, RefundNotice) and w.kind is PROCESSED]
            assert picture.returned_minor == 0 or processed, words
        draw.shuffle(words)
        assert read(*words, *words) == picture, words


@pytest.mark.parametrize("told", [PaymentState.CAPTURED, PaymentState.REFUNDED])
def test_a_failed_refund_is_the_only_way_back_to_captured(told: PaymentState) -> None:
    back = decide_settled_transition(PaymentState.REFUNDED, told, is_refunded=False)
    assert (back.applied, back.next_state, back.stop_recovery) == (
        True,
        PaymentState.CAPTURED,
        True,
    )
    assert back.reason is PaymentTransitionReason.REFUND_NOT_RETURNED

    # Nothing else moves it, and no refund makes a payment open for recovery again.
    for other in set(PaymentState) - {PaymentState.CAPTURED, PaymentState.REFUNDED}:
        decision = decide_settled_transition(PaymentState.REFUNDED, other, is_refunded=False)
        assert decision == decide_payment_transition(PaymentState.REFUNDED, other)
        assert decision.next_state is PaymentState.REFUNDED and decision.stop_recovery


@pytest.mark.parametrize("before", list(PaymentState))
@pytest.mark.parametrize("told", [PaymentState.CAPTURED, PaymentState.REFUNDED])
@pytest.mark.parametrize("is_refunded", [True, False])
def test_the_state_follows_the_refunds_and_recovery_stays_stopped(before, told, is_refunded):
    decision = decide_settled_transition(before, told, is_refunded=is_refunded)
    assert decision.next_state is (PaymentState.REFUNDED if is_refunded else PaymentState.CAPTURED)
    assert decision.stop_recovery
