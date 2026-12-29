"""Old answers of the API, and totals that were read a moment after their time. No database.

Three defects of the refund rule, each with its true amount: several old answers in a row (T-122),
a total that already has the next refund (T-134), and the two invented stories that the second
calculation found (T-136). Nothing here is evidence about Razorpay.
"""

import random
from collections import Counter

import pytest

from app.domain.payments import RefundKind, RefundNotice, ToldTotal
from app.reconciliation.money import returned_money
from tests.test_reconciliation_money import PAID, asked_the_product, invented
from tests.test_refund_finality import (
    CREATED,
    FAILED,
    HALF,
    PART,
    PRICE,
    PROCESSED,
    answer,
    at,
    money,
    read,
    said,
    second,
    total,
)

# --- Several old answers in a row (T-122). ------------------------------------------------------

FIRST = {"refund": "rfnd_a", "refund_created_at": at(6)}
SECOND = {"refund": "rfnd_b", "refund_created_at": at(8)}
# Razorpay raises the total when a refund is made and never lowers it. Half of the money went back.
ONE_HALF_FAILED_AND_ONE_WENT_BACK = (
    said(CREATED, 6, HALF, **FIRST),
    total(6, HALF),
    said(FAILED, 7, HALF, **FIRST),
    total(7, HALF),
    said(CREATED, 8, HALF, **SECOND),
    total(8, PRICE),
    said(PROCESSED, 9, HALF, **SECOND),
    total(9, PRICE),
)
LATER_ANSWERS = answer(30, PRICE), answer(600, PRICE)


@pytest.mark.parametrize(
    "looks",
    [
        (),
        ((8.1, 0),),
        ((8.1, HALF),),
        ((8.1, 0), (8.2, HALF)),
        ((8.1, HALF), (8.2, 0)),
        ((8.1, 0), (8.2, HALF), (8.3, 0), (8.4, HALF)),
        ((9.1, 0), (9.2, HALF)),
        # The next answer comes only after the five minutes, and it is the right one.
        ((12.8, 0), (12.9, HALF), (13.5, PRICE)),
        # The API was behind again after it had caught up. The five minutes count from then on.
        ((10, 0), (11, HALF), (12, PRICE), (15, HALF), (17, PRICE)),
        ((10, HALF), (12, PRICE), (16, 0), (17, HALF)),
    ],
)
def test_old_answers_in_a_row_bring_no_failed_refund_back(looks) -> None:
    words = (*ONE_HALF_FAILED_AND_ONE_WENT_BACK, *(answer(*look) for look in looks))
    assert money(read(*words, *LATER_ANSWERS)) == (HALF, 0, 0)


def test_low_answers_that_stay_low_are_not_called_old() -> None:
    """Only a total that comes back up shows that they were old. Doubt stays doubt."""
    words = said(PROCESSED, 6), total(6, PRICE), answer(6.1, HALF), answer(6.2, 0)
    assert money(read(*words)) == (0, 0, PRICE)
    assert money(read(*words, answer(30, 0))) == (0, 0, PRICE)
    assert money(read(*words, answer(30, HALF))) == (HALF, 0, HALF)
    assert money(read(*words, answer(30, PRICE))) == (PRICE, 0, 0)


@pytest.mark.parametrize("read_up_to", [0, 3])
@pytest.mark.parametrize("apart", [5, 60, 300, 5400])
def test_old_answers_never_change_what_the_signed_events_say(apart: int, read_up_to: int) -> None:
    """Invented refunds, all four ways to count, and up to four old answers behind each event. The
    totals in signed events may be read up to three seconds after their time (seconds)."""
    draw = random.Random(apart + read_up_to)  # noqa: S311 - only invented words
    found: Counter[str] = Counter()
    for _ in range(2_000):
        words, looks, truth = _story_with_old_answers(draw, apart=apart, read_up_to=read_up_to)
        alone, with_them = money(read(*words)), money(read(*words, *looks))
        assert with_them == alone, (words, looks)
        found["right" if with_them == truth else "wrong"] += 1
    assert found["wrong"] == 0, found


def _story_with_old_answers(
    draw: random.Random, *, apart: int, read_up_to: float
) -> tuple[list[RefundNotice | ToldTotal], list[ToldTotal], tuple[int, int, int]]:
    raised_when_made, lowered = draw.random() < 0.5, draw.random() < 0.5
    steps: list[tuple[int, str, RefundKind, int, int]] = []
    left, clock, returned, started = PRICE, 0, 0, 0
    for number in range(draw.randint(1, 4)):
        amount = draw.choice([HALF, PART, PRICE])
        if amount > left:
            continue
        clock += draw.randint(1, apart)
        made = now = clock
        ends = draw.choice([(), (PROCESSED,), (FAILED,), (PROCESSED, FAILED)])
        for kind in (CREATED, *ends):
            steps.append((now, f"rfnd_{number}", kind, amount, made))
            now += draw.randint(1, apart)
        started += amount if not ends else 0
        returned += amount if ends[-1:] == (PROCESSED,) else 0
        left -= amount if not ends or ends[-1] is PROCESSED or not lowered else 0
        clock = now if ends[-1:] == (FAILED,) else clock
    steps.sort(key=lambda step: step[0])
    inside: dict[str, int] = {}
    history: list[tuple[float, int]] = [(float("-inf"), 0)]
    for moment, name, kind, amount, _ in steps:
        if kind is (CREATED if raised_when_made else PROCESSED):
            inside[name] = amount
        elif kind is FAILED and lowered:
            inside.pop(name, None)
        history.append((moment, sum(inside.values())))

    def shown(moment: float) -> int:
        return [amount for since, amount in history if since <= moment][-1]

    words: list[RefundNotice | ToldTotal] = []
    looks = []
    for moment, name, kind, amount, made in steps:
        words.append(said(kind, second(moment), amount, name, refund_created_at=at(second(made))))
        words.append(total(second(moment), shown(moment + draw.uniform(0, read_up_to))))
        asked = moment + draw.uniform(0, 5)
        for _ in range(draw.randint(0, 4)):
            looks.append(answer(second(asked), shown(asked - draw.uniform(0, 240))))
            asked += draw.uniform(0.1, 40)
    words.append(answer(second(steps[-1][0]) + 200, history[-1][1]))
    return words, looks, (returned, started, 0)


# --- A total that was read a moment after its time (T-134, T-136). ------------------------------


def _refund(name: str, amount: int, **steps: float) -> list[RefundNotice]:
    return [
        said(
            RefundKind(kind),
            second(moment),
            amount,
            name,
            refund_created_at=at(second(steps["created"])),
        )
        for kind, moment in steps.items()
    ]


def test_a_total_that_already_has_the_next_refund_makes_no_unnamed_one() -> None:
    """The first refund fails and stays in the total. The event of second 12 was read two seconds
    late and has the refund of second 14 in it, so the total seems to fall in second 13."""
    words = (
        *_refund("rfnd_a", PART, created=1, failed=4),
        *_refund("rfnd_b", HALF, created=12, processed=13),
        *_refund("rfnd_c", 50_000, created=14, processed=18),
        *(total(second(moment), PART) for moment in (1, 4)),
        *(
            total(second(moment), amount)
            for moment, amount in (
                (12, PART + HALF + 50_000),
                (13, PART + HALF),
                (14, PART + HALF + 50_000),
                (18, PART + HALF + 50_000),
            )
        ),
    )
    assert money(read(*words)) == (HALF + 50_000, 0, 0)


def test_a_refund_that_failed_leaves_the_total_even_if_its_rise_came_a_moment_early() -> None:
    """Raised when a refund is processed, lowered when it fails. The rise was read one second early,
    with the event of another refund that was only made."""
    words = (
        *_refund("rfnd_a", PART, created=2),
        *_refund("rfnd_b", HALF, created=3, processed=4, failed=9),
        *(total(second(moment), HALF) for moment in (2, 3, 4)),
        total(second(9), 0),
    )
    assert money(read(*words)) == (0, PART, 0)


def test_a_failure_explains_one_drop_and_only_of_its_own_moment() -> None:
    fell_once = (
        *_refund("rfnd_a", PART, created=60, processed=61),
        *_refund("rfnd_b", PART, created=600, processed=601, failed=900),
        *(total(second(moment), amount) for moment, amount in ((60, 0), (61, PART))),
        *(total(second(moment), amount) for moment, amount in ((601, 2 * PART), (900, PART))),
    )
    assert money(read(*fell_once)) == (PART, 0, 0)
    # It falls again, and nothing failed: the first refund is not in it any more.
    assert money(read(*fell_once, answer(60, 0))) == (0, 0, PART)


@pytest.mark.parametrize(
    ("seed", "true_returned", "before"),
    [
        # A refund of 300 fails and stays in the total. An answer tells of the next 300 one second
        # before its event. Exactly 300 went back.
        pytest.param(5_955, 300, (600, 0), id="seed 5955: 300 went back, 600 were counted"),
        # A refund of 200 was processed and failed, 200 and 500 are only made. Nothing went back.
        pytest.param(27_482, 0, (0, 200), id="seed 27482: nothing went back, 200 were unclear"),
    ],
)
def test_the_two_invented_stories_that_differed(
    seed: int, true_returned: int, before: tuple[int, int]
) -> None:
    story = invented(random.Random(seed), lost=0)  # noqa: S311 - only invented words
    assert story is not None
    words, truth = story
    assert truth == true_returned
    assert asked_the_product(words) == (true_returned, 0) != before
    beside = returned_money(words, paid=PAID, currency="INR")
    assert beside.low == beside.high == true_returned


@pytest.mark.parametrize("looks", [(), ((8.1, 0), (8.2, HALF))])
def test_a_signed_total_that_is_out_of_date_is_still_believed(looks) -> None:
    """The limit that stays (T-134). The event says 9:00 and names the total from before 8:00. The
    same words fit another story too: the failed half left the total at 9:00, and somebody gave
    back another half without telling us. Then all of it went back. Nothing in the words decides,
    and section 45 counts what no refund explains as returned. Old answers change nothing here."""
    words = [
        total(9, HALF) if word == total(9, PRICE) else word
        for word in ONE_HALF_FAILED_AND_ONE_WENT_BACK
    ]
    result = money(read(*words, *(answer(*look) for look in looks), *LATER_ANSWERS))
    assert result == (PRICE, 0, 0), "decided? Then the limit can be taken out of the contract"
