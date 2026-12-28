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


def answer(minute: float, amount: int) -> ToldTotal:
    """From the API. The minute at which the round of questions began."""
    return replace(total(minute, amount), is_an_answer=True)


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
        ((total(2, PRICE), total(3, 0)), PRICE, UnclearReason.TOTAL_TOO_LOW),
        ((said(PROCESSED, 2), total(2, PRICE), total(3, 0)), PRICE, UnclearReason.TOTAL_TOO_LOW),
        ((total(2, 2 * PART), total(3, PART)), PART, UnclearReason.TOTAL_TOO_LOW),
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


HALF = PRICE // 2
B = {"refund": "rfnd_b", "refund_created_at": at(20)}


@pytest.mark.parametrize(
    ("words", "expected"),
    [
        # The answer already contains the refund that was made while we were asking.
        (
            (answer(0.9, HALF), said(PROCESSED, 1.1, HALF), total(1.1, HALF)),
            (HALF, 0, 0),
        ),
        ((answer(0.9, HALF), said(FAILED, 3, HALF), total(3, 0)), (0, 0, 0)),
        # Two refunds, and the first one really was another one.
        ((answer(0.9, HALF), said(PROCESSED, 1.1, HALF), total(1.1, 2 * HALF)), (2 * HALF, 0, 0)),
        # The first refund failed. That does not explain why the second one is gone.
        (
            (
                *(said(PROCESSED, 6), total(6, PRICE), said(FAILED, 7), total(7, 0)),
                *(said(PROCESSED, 20, **B), total(20, PRICE), answer(60, 0)),
            ),
            (0, 0, PRICE),
        ),
        # The same, and the total never showed that the first one had failed.
        (
            (
                *(said(PROCESSED, 6), total(6, PRICE), said(FAILED, 7), total(7, PRICE)),
                *(said(PROCESSED, 20, **B), total(20, PRICE), answer(60, 0)),
            ),
            (0, 0, PRICE),
        ),
        # Processed, and a later total does not contain it.
        ((said(PROCESSED, 2), total(2, 0), answer(60, 0)), (0, 0, PRICE)),
        ((said(PROCESSED, 2), total(2, 0), answer(60, 0), answer(90, PRICE)), (PRICE, 0, 0)),
        # The first one failed, and the money went back by one that nobody told us about.
        (
            (
                *(said(PROCESSED, 6), total(6, PRICE), said(FAILED, 7), total(7, 0)),
                total(50, PRICE),
            ),
            (PRICE, 0, 0),
        ),
        # An answer that is a moment old, just after the failure and just after the return.
        (
            (
                *(said(PROCESSED, 6), total(6, PRICE), said(FAILED, 20), total(20, 0)),
                *(answer(20.1, PRICE), answer(22, 0)),
            ),
            (0, 0, 0),
        ),
        (
            (said(PROCESSED, 6), total(6, PRICE), answer(6.1, 0), answer(8, PRICE)),
            (PRICE, 0, 0),
        ),
        # What is in a signed event may be read a moment after its time.
        (
            (
                total(0.95, HALF),
                *(said(PROCESSED, 6, HALF), total(6, HALF), answer(60, HALF)),
            ),
            (HALF, 0, 0),
        ),
        # Two doubts are added: one refund contradicts itself, the other left the total.
        (
            (
                *(said(FAILED, 2, HALF), said(PROCESSED, 3, HALF), total(3, HALF)),
                *(said(PROCESSED, 6, HALF, **B), total(6, 2 * HALF), answer(60, 0)),
            ),
            (0, 0, 2 * HALF),
        ),
        # Two halves from before refunds were read, and one of them fails now.
        (
            (total(6, HALF), total(7, 2 * HALF), said(FAILED, 90, HALF), total(90, HALF)),
            (HALF, 0, 0),
        ),
    ],
)
def test_the_total_is_followed_through_time(words, expected) -> None:
    assert money(read(*words)) == expected


@pytest.mark.parametrize("told", [PRICE, 0])
@pytest.mark.parametrize("second", [0.0, 0.4, 0.99, 1.0, 1.4])
def test_our_look_in_the_second_of_a_refund_does_not_deny_it(second: float, told: int) -> None:
    """Razorpay names whole seconds, so "at 6:00" is any moment until 6:01. Our own look has
    fractions. In that second nobody can say which of the two was first (T-128)."""
    look = replace(answer(6, 0), at=at(6) + timedelta(seconds=second))
    words = said(PROCESSED, 6), total(6, told), look
    unclear = second >= 1
    assert money(read(*words)) == ((0, 0, PRICE) if unclear else (PRICE, 0, 0))
    # A look that is certainly later still counts, whatever was asked in that second.
    assert money(read(*words, answer(7, 0))) == (0, 0, PRICE)
    assert money(read(*words, answer(7, PRICE))) == (PRICE, 0, 0)


def test_two_looks_of_our_own_in_one_second_keep_their_order() -> None:
    """Both times are ours. The first one saw the refund, so the second one saw it gone."""
    seen, gone = (replace(answer(6, 0), at=at(6) + timedelta(seconds=s)) for s in (0.2, 0.4))
    seen = replace(seen, total_minor=PRICE)
    assert money(read(said(PROCESSED, 6), total(6, PRICE), seen, gone)) == (0, 0, PRICE)


def test_our_look_in_the_second_of_a_failure_brings_nothing_back() -> None:
    before = said(PROCESSED, 6), total(6, PRICE), said(FAILED, 20), total(20, 0)
    for second in (0.0, 0.4, 0.99):
        look = replace(answer(20, PRICE), at=at(20) + timedelta(seconds=second))
        assert money(read(*before, look)) == (0, 0, 0)
        assert money(read(*before, look, answer(26, 0))) == (0, 0, 0)


@pytest.mark.parametrize("unit", ["minutes", "seconds"])
def test_when_everything_was_told_the_truth_comes_out_however_razorpay_counts(unit: str) -> None:
    """Invented refunds. Razorpay raises the total when a refund is made or when it is processed,
    and lowers it after a failure or never. Which one is not documented.
    In the stories of seconds the refunds come so fast that only the last look is a sure one."""
    slow = unit == "minutes"
    apart, scale = (90, 1.0) if slow else (5, 1 / 60)
    draw = random.Random(45)  # noqa: S311 - only invented words
    for _ in range(4_000):
        raised_when_made, lowered = draw.random() < 0.5, draw.random() < 0.5
        steps: list[tuple[float, str, RefundKind, int]] = []
        left, clock = PRICE, 0.0
        returned = started = 0
        for number in range(draw.randint(1, 4)):
            amount = draw.choice([HALF, PART, PRICE])
            if amount > left:
                continue
            clock += draw.randint(1, apart)
            ends = draw.choice([(), (PROCESSED,), (FAILED,), (PROCESSED, FAILED)])
            minute = clock
            for kind in (CREATED, *ends):
                steps.append((minute, f"rfnd_{number}", kind, amount))
                minute += draw.randint(1, 60 if slow else apart)
            if not ends:
                started += amount
            if ends[-1:] == (PROCESSED,):
                returned += amount
            # A total that is never lowered takes the place of what could be returned again.
            left -= amount if not ends or ends[-1] is PROCESSED or not lowered else 0
            clock = minute if ends[-1:] == (FAILED,) else clock
        steps.sort(key=lambda step: step[0])
        steps = [(minute * scale, *rest) for minute, *rest in steps]
        made = {name: minute for minute, name, kind, _ in steps if kind is CREATED}
        inside: dict[str, int] = {}
        words: list[RefundNotice | ToldTotal] = []
        for minute, name, kind, amount in steps:
            if slow and draw.random() < 0.3:
                words.append(answer(minute - 0.5, sum(inside.values())))
            told_before = sum(inside.values())
            if kind is PROCESSED or (kind is CREATED and raised_when_made):
                inside[name] = amount
            elif kind is FAILED and lowered:
                inside.pop(name, None)
            words.append(said(kind, minute, amount, name, refund_created_at=at(made[name])))
            words.append(total(minute, sum(inside.values())))
            if slow and draw.random() < 0.3:
                # The round began a moment earlier than Razorpay's answer.
                words.append(answer(minute - 0.1, sum(inside.values())))
            if slow and draw.random() < 0.3:
                # Our clock is ahead, or the API still shows what was true a moment ago.
                words.append(answer(minute + 0.1, told_before))
            if slow and draw.random() < 0.3:
                # In the second that the event names. The look was a moment before the refund.
                words.append(answer(minute + draw.random() / 60, told_before))
        words.append(answer(clock * scale + 200, sum(inside.values())))
        draw.shuffle(words)
        assert money(read(*words)) == (returned, started, 0), (raised_when_made, lowered, words)


def second(number: float) -> float:
    return number / 60


@pytest.mark.parametrize("made", [4, 12])
def test_a_quick_second_refund_does_not_take_the_place_of_the_failed_first(made: int) -> None:
    """Razorpay raises the total when a refund is made and never lowers it. The first total
    belongs to the refund of that moment, not to one that was made some seconds later."""
    words = (
        said(CREATED, 0, PART, "rfnd_a", refund_created_at=at(0)),
        total(0, PART),
        said(FAILED, second(1), PART, "rfnd_a", refund_created_at=at(0)),
        total(second(1), PART),
        said(CREATED, second(made), PART, "rfnd_b", refund_created_at=at(second(made))),
        total(second(made), 2 * PART),
    )
    assert money(read(*words)) == (0, PART, 0)
    done = said(PROCESSED, second(34), PART, "rfnd_b", refund_created_at=at(second(made)))
    assert money(read(*words, done, total(second(34), 2 * PART))) == (PART, 0, 0)


def test_whatever_is_missing_never_more_is_returned_than_the_newest_total_says() -> None:
    draw = random.Random(46)  # noqa: S311 - only invented words
    for _ in range(5_000):
        words = [
            said(
                draw.choice(list(RefundKind)),
                draw.randint(1, 60),
                draw.choice([PART, HALF, PRICE]),
                draw.choice(["rfnd_a", "rfnd_b", "rfnd_c"]),
            )
            for _ in range(draw.randint(0, 6))
        ]
        totals = [
            draw.choice([total, answer])(draw.randint(0, 60), draw.choice([0, PART, HALF, PRICE]))
            for _ in range(draw.randint(0, 5))
        ]
        newest = answer(61, draw.choice([0, PART, HALF, PRICE]))
        picture = read(*words, *totals, newest)
        assert picture.returned_minor <= newest.total_minor, (words, totals, newest)
