"""The second calculation of returned money, on words alone. No database, no Razorpay.

``test_the_truth_*`` plays invented refunds whose truth is known. Whether Razorpay raises its total
when a refund is made or when it is processed, and whether it lowers it after a failure, is not
documented. So all four are played. The product is asked beside it, on the same words.
"""

import random
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest

from app.domain.payments import RefundKind, RefundNotice, ToldTotal, read_refunds
from app.reconciliation.events import (
    LinkWord,
    PaymentWord,
    RawEvent,
    RefundWord,
    Unreadable,
    read_event,
)
from app.reconciliation.money import Doubt, Returned, returned_money

PAID = 1_000
START = datetime(2026, 8, 26, 15, tzinfo=UTC)


def moment(seconds: float) -> datetime:
    return START + timedelta(seconds=seconds)


def told(
    seconds: float,
    total: int | None,
    *,
    asked: bool = False,
    refund: tuple[str, str, int] | None = None,
    made: float | None = None,
) -> PaymentWord:
    """One word about the payment. ``refund``: its number, what happened to it, and its amount."""
    event = RawEvent(uuid4(), f"evt_{uuid4().hex}", "payment.captured", {}, "processed", START)
    return PaymentWord(
        event=event,
        payment_id="pay_1",
        order_id="order_1",
        account_id="acc_1",
        amount=PAID,
        currency="INR",
        status="refunded" if total == PAID else "captured",
        started_at=START,
        at=moment(seconds),
        asked=asked,
        total=total,
        refund=None
        if refund is None
        else RefundWord(
            refund_id=refund[0],
            kind=refund[1],
            amount=refund[2],
            currency="INR",
            made_at=moment(seconds if made is None else made),
            happened_at=moment(seconds),
            against_itself=False,
        ),
        action_id=None,
    )


def result(*words: PaymentWord) -> Returned:
    answers = {
        returned_money(order, paid=PAID, currency="INR")
        for order in (list(words), list(reversed(words)), sorted(words, key=lambda w: w.event.id))
    }
    assert len(answers) == 1, "the order in which the words came must not matter"
    return answers.pop()


# --- Each case by itself. -----------------------------------------------------------------------


def test_partial_refunds_add_up_and_a_repeated_event_counts_once() -> None:
    first = told(10, 300, refund=("r1", "processed", 300))
    assert result(told(1, 0), first) == Returned(300, 300, 0)
    assert result(told(1, 0), first, first) == Returned(300, 300, 0)
    second = told(90, 500, refund=("r2", "processed", 200))
    assert result(told(1, 0), first, second) == Returned(500, 500, 0)


@pytest.mark.parametrize("raised_early", [0, 300])
def test_a_refund_that_is_only_made_gives_nothing_back(raised_early: int) -> None:
    assert result(told(10, raised_early, refund=("r1", "created", 300))) == Returned(0, 0, 300)


@pytest.mark.parametrize("form", ["named", "only the total"])
def test_a_failed_refund_gives_nothing_back(form: str) -> None:
    given = told(10, PAID, refund=("r1", "processed", PAID) if form == "named" else None)
    failed = told(90, 0, refund=("r1", "failed", PAID), made=9)
    assert result(given, failed) == Returned(0, 0, 0)


def test_a_failed_refund_that_stays_in_the_total_is_not_called_certain() -> None:
    given = told(10, PAID, refund=("r1", "processed", PAID))
    failed = told(90, PAID, refund=("r1", "failed", PAID), made=10)
    assert result(given, failed) == Returned(0, 0, 0, (Doubt.FAILED_STILL_IN_TOTAL,))


def test_without_a_named_refund_the_total_tells() -> None:
    assert result(told(1, 0), told(10, 400)) == Returned(400, 400, 0)
    assert result(told(1, None)) == Returned(0, 0, 0)


def test_a_refund_is_in_a_total_as_a_whole_or_not_at_all() -> None:
    """300 cannot be a part of a refund of 500, so somebody else got them."""
    made = told(10, 300, refund=("r1", "created", 500))
    assert result(made) == Returned(300, 300, 500)


@pytest.mark.parametrize(
    ("words", "doubt"),
    [
        ([told(10, 400), told(90, 0)], Doubt.TOTAL_WENT_DOWN),
        (
            [
                told(10, 0, refund=("r1", "failed", 400)),
                told(90, 400, refund=("r1", "processed", 400)),
            ],
            Doubt.REFUND_AGAINST_ITSELF,
        ),
        (
            [
                told(10, 600, refund=("r1", "processed", 600)),
                told(90, PAID, refund=("r2", "processed", 600)),
            ],
            Doubt.MORE_THAN_PAID,
        ),
    ],
)
def test_words_that_exclude_each_other_are_never_certain(
    words: list[PaymentWord], doubt: Doubt
) -> None:
    found = result(*words)
    assert found.is_contradictory and doubt in found.doubts
    assert found.low < found.high


def test_an_answer_that_may_be_old_denies_nothing() -> None:
    refund = told(100, 400, refund=("r1", "processed", 400))
    found = result(refund, told(160, 0, asked=True))
    assert Doubt.NEWEST_ANSWER_MAY_BE_OLD in found.doubts
    assert (found.low, found.high) == (0, 400)
    assert result(refund, told(160, 0, asked=True), told(900, 400, asked=True)) == Returned(
        400, 400, 0
    )


def test_after_a_failed_refund_our_own_look_with_the_same_total_raises_no_doubt() -> None:
    """T-173: the signed word about the failure names 0 already. Nothing depends on our answer."""
    given = told(100, PAID, refund=("r1", "processed", PAID))
    failed = told(160, 0, refund=("r1", "failed", PAID), made=99)
    look = told(200, 0, asked=True)
    assert result(given, failed, look) == result(given, failed) == Returned(0, 0, 0)
    assert result(given, failed, look, told(230, 0, asked=True)) == Returned(0, 0, 0)
    # Another refund stays returned.
    first = told(10, 300, refund=("r1", "processed", 300))
    second = told(100, 800, refund=("r2", "processed", 500))
    failed = told(160, 300, refund=("r2", "failed", 500), made=99)
    assert result(first, second, failed, told(200, 300, asked=True)) == Returned(300, 300, 0)


@pytest.mark.parametrize(
    ("words", "low", "high"),
    [
        pytest.param([told(100, PAID)], 0, PAID, id="no word about a failure at all"),
        pytest.param(
            [
                told(100, PAID, refund=("r1", "processed", PAID)),
                told(160, PAID, refund=("r1", "failed", PAID), made=99),
            ],
            0,
            0,
            id="failed, but the signed total still holds it",
        ),
        pytest.param(
            [
                told(10, 300, refund=("r1", "processed", 300)),
                told(100, 800, refund=("r2", "processed", 500)),
                told(160, 300, refund=("r2", "failed", 500), made=99),
            ],
            0,
            300,
            id="our answer is lower than the signed word",
        ),
    ],
)
def test_our_own_look_stays_doubtful_when_no_signed_word_confirms_it(
    words: list[PaymentWord], low: int, high: int
) -> None:
    """Missing evidence is not a failed refund, and our own answer does not make it one."""
    for looks in ([200], [200, 230]):
        found = result(*words, *(told(second, 0, asked=True) for second in looks))
        assert Doubt.NEWEST_ANSWER_MAY_BE_OLD in found.doubts
        assert (found.low, found.high) == (low, high)


def test_a_confirmed_answer_stays_doubtful_if_something_else_depends_on_it() -> None:
    """The signed word names the same total, but one refund has no total. Only with our answer the
    three fit together, so the doubt has to stay."""
    words = [
        told(90, PAID, refund=("r1", "processed", 500)),
        told(90, PAID, refund=("r3", "processed", 500)),
        told(100, 500, refund=("r3", "failed", 500), made=90),
        told(160, 500, refund=("r1", "failed", 500), made=90),
        told(300, None, refund=("r2", "processed", 500)),
    ]
    alone, found = result(*words), result(*words, told(350, 500, asked=True))
    assert (alone.low, alone.high) == (found.low, found.high) == (500, 500)
    assert alone.doubts and Doubt.NEWEST_ANSWER_MAY_BE_OLD in found.doubts


def test_several_answers_in_a_row_that_may_be_old_are_judged_together() -> None:
    """If both were old, only the signed word is left, and it says that nothing was returned."""
    failed = told(0, PAID, refund=("r1", "failed", PAID))
    found = result(failed, told(199, 800, asked=True), told(300, 800, asked=True))
    assert (found.low, found.high) == (0, 800)
    assert Doubt.NEWEST_ANSWER_MAY_BE_OLD in found.doubts


def test_a_signed_fall_without_a_failed_refund_stays_a_contradiction() -> None:
    """The signed word confirms our answer, but nobody told why the total fell."""
    words = [told(100, PAID, refund=("r1", "processed", PAID)), told(160, 0)]
    for found in (result(*words), result(*words, told(200, 0, asked=True))):
        assert found.is_contradictory and Doubt.TOTAL_WENT_DOWN in found.doubts
        assert found.low < found.high


# --- Invented refunds whose truth is known. -----------------------------------------------------


def invented(rng: random.Random, *, lost: float) -> tuple[list[PaymentWord], int] | None:
    """Up to three refunds, their events, some answers of the API, and what was really returned."""
    raised_when_made, lowered_on_failure = rng.random() < 0.5, rng.random() < 0.5
    refunds: list[dict[str, Any]] = []
    for number in range(rng.choice([1, 1, 2, 2, 3])):
        made = rng.randrange(5_000)
        ended = made + rng.choice([1, 5, 60, 600, 3_000])
        story = rng.choice(["given", "given", "failed", "given and failed", "open"])
        refunds.append(
            {
                "id": f"r{number}",
                "amount": rng.choice([PAID, 500, 300, 200]),
                "created": made,
                "processed": ended if story.startswith("given") else None,
                "failed": {
                    "failed": ended,
                    "given and failed": ended + rng.choice([60, 900, 4_000]),
                }.get(story),
            }
        )

    def total(second: float) -> int:
        inside = 0
        for refund in refunds:
            since = refund["created"] if raised_when_made else refund["processed"]
            failed = refund["failed"] is not None and refund["failed"] <= second
            if since is None or since > second or (failed and lowered_on_failure):
                continue
            inside += refund["amount"]
        return inside

    times = sorted(
        {refund[kind] for refund in refunds for kind in ("created", "processed", "failed")} - {None}
    )
    out = [
        sum(
            refund["amount"]
            for refund in refunds
            if refund["created"] <= second and not (refund["failed"] or 10**9) <= second
        )
        for second in times
    ]
    if max(out) > PAID or max(total(second) for second in times) > PAID:
        return None  # Razorpay allows no refund of more than was paid.
    words = [
        told(
            refund[kind],
            total(refund[kind] + rng.choice([0, 0, 3])),
            refund=(refund["id"], kind, refund["amount"]),
            made=refund["created"],
        )
        for refund in refunds
        for kind in ("created", "processed", "failed")
        if refund[kind] is not None and rng.random() >= lost
    ]
    for _ in range(rng.choice([0, 1, 3])):
        second = rng.randrange(9_000)
        words.append(told(second + 0.5, total(second + rng.choice([0, 1, 30])), asked=True))
    rng.shuffle(words)
    given = sum(
        refund["amount"] for refund in refunds if refund["processed"] and not refund["failed"]
    )
    return words, given


def asked_the_product(words: Sequence[PaymentWord]) -> tuple[int, int]:
    """Returned and unclear, as the product reads the same words."""
    picture = read_refunds(
        amount_minor=PAID,
        currency="INR",
        totals=[
            ToldTotal(word.at, word.total, word.status == "refunded", word.asked)
            for word in words
            if word.total is not None
        ],
        notices=[
            RefundNotice(
                word.refund.refund_id,
                RefundKind(word.refund.kind),
                word.refund.amount,
                word.refund.currency,
                word.refund.made_at,
                word.refund.happened_at,
            )
            for word in words
            if word.refund is not None
        ],
    )
    return picture.returned_minor, picture.unclear_minor


@pytest.mark.parametrize("part", range(4))
def test_the_truth_is_never_outside_the_answer(part: int) -> None:
    certain = played = 0
    for seed in range(part, 12_000, 4):
        story = invented(random.Random(seed), lost=0)
        if story is None:
            continue
        words, truth = story
        found = returned_money(words, paid=PAID, currency="INR")
        played += 1
        certain += not found.doubts
        assert found.low <= truth <= found.high, seed
        returned, unclear = asked_the_product(words)
        assert found.low <= returned <= found.high, seed
        assert found.doubts or unclear == 0, seed
    # A calculation that is never certain would be right in every story too.
    assert played > 1_500 and certain / played > 0.7


def test_our_own_look_never_makes_an_answer_certain_by_itself() -> None:
    """Where an answer that may be old raises no doubt, the signed words alone say the same."""
    settled = doubtful = 0
    for seed in range(12_000):
        rng = random.Random(seed)
        story = invented(rng, lost=rng.choice([0, 0.3]))
        if story is None or not story[0]:
            continue
        signed = [word for word in story[0] if not word.asked]
        highest = max((word.total or 0 for word in signed), default=0)
        last = max(signed, key=lambda word: word.at, default=told(0, 0))
        after = (last.at - START).total_seconds()
        looks = [
            told(
                after + rng.choice([2, 60, 250]) + number,
                rng.choice([last.total, last.total, 0, 300]),
                asked=True,
            )
            for number in range(rng.choice([1, 2, 3]))
        ]
        found = returned_money([*signed, *looks], paid=PAID, currency="INR")
        newest = max(looks, key=lambda word: word.at)
        if found.doubts or newest.total is None or newest.total >= highest:
            doubtful += bool(found.doubts)
            continue
        recent = [
            word
            for word in signed
            if newest.at - word.at <= timedelta(minutes=5) and (word.total or 0) > newest.total
        ]
        if recent:
            settled += 1
            assert found == returned_money(signed, paid=PAID, currency="INR"), seed
            assert max(signed, key=lambda word: word.at).total == newest.total, seed
    assert settled > 100 and doubtful > 1_000


def test_a_return_that_the_product_overlooks() -> None:
    """The first event that names a total also names another, larger refund. The product takes the
    300 for a part of those 500. When that refund fails, nothing is returned any more (T-135)."""
    words = [
        told(60, 300, refund=("r2", "created", 500)),
        told(90, 300, refund=("r2", "failed", 500), made=60),
    ]
    assert result(*words) == Returned(300, 300, 0)
    assert asked_the_product(words) == (0, 0), "corrected? Then T-135 can be closed"


def test_with_lost_events_no_answer_leaves_the_payment() -> None:
    for seed in range(3_000):
        story = invented(random.Random(seed), lost=0.3)
        if story is not None:
            found = returned_money(story[0], paid=PAID, currency="INR")
            assert 0 <= found.low <= found.high <= PAID
            assert 0 <= found.started <= PAID - found.low


# --- The words themselves. ----------------------------------------------------------------------


def raw(kind: str, payload: dict[str, Any], **changes: Any) -> RawEvent:
    body = {"event": kind, "account_id": "acc_1", "created_at": 1_800_000_000, "payload": payload}
    return RawEvent(uuid4(), "evt_1", kind, body | changes, "processed", START)


PAYMENT = {
    "id": "pay_1",
    "order_id": "order_1",
    "amount": 500,
    "currency": "inr",
    "status": "captured",
    "created_at": 1_799_999_000,
}


def test_an_event_is_read_as_it_stands() -> None:
    action = UUID("00000000-0000-0000-0000-000000000007")
    notes = {"recovery_action_id": str(action), "email": "a@example.com"}
    word = read_event(raw("payment.captured", {"payment": {"entity": PAYMENT | {"notes": notes}}}))
    assert isinstance(word, PaymentWord)
    assert (word.amount, word.currency, word.total, word.action_id) == (500, "INR", None, action)
    assert word.at == datetime.fromtimestamp(1_800_000_000, UTC)
    assert "example.com" not in repr((word.payment_id, word.order_id, word.action_id))


def test_an_answer_of_the_api_has_the_time_at_which_we_heard_it() -> None:
    word = read_event(
        raw(
            "payment.captured",
            {"payment": {"entity": PAYMENT}},
            reclaimrail_evidence_source="razorpay_api_verification",
        )
    )
    assert isinstance(word, PaymentWord)
    assert (word.asked, word.at) == (True, START)


def test_a_paid_link_names_its_payment() -> None:
    link = {
        "id": "plink_1",
        "status": "paid",
        "amount": 500,
        "amount_paid": 500,
        "currency": "INR",
    }
    word = read_event(
        raw("payment_link.paid", {"payment_link": {"entity": link}, "payment": {"entity": PAYMENT}})
    )
    assert isinstance(word, LinkWord)
    assert (word.link_id, word.payment_ids) == ("plink_1", ("pay_1",))


@pytest.mark.parametrize(
    ("kind", "changes"),
    [
        ("payment.captured", {"status": "failed"}),
        ("payment.captured", {"amount": "500"}),
        ("payment.captured", {"amount": -1}),
        ("payment.captured", {"amount": True}),
        ("payment.captured", {"currency": None}),
        ("payment.captured", {"amount_refunded": 501}),
        ("payment.captured", {"created_at": 10**18}),
        ("refund.failed", {}),
    ],
)
def test_what_cannot_be_read_is_told_and_never_guessed(kind: str, changes: dict[str, Any]) -> None:
    word = read_event(raw(kind, {"payment": {"entity": PAYMENT | changes}}))
    assert isinstance(word, Unreadable)
    assert word.payment_id == "pay_1"


def test_other_events_say_nothing_about_money() -> None:
    assert read_event(raw("payment.downtime.started", {})) is None
    assert read_event(raw("order.paid", {})) is None


def test_no_form_of_a_payload_breaks_the_reading() -> None:
    """One event that cannot be read must never hide the purchases of a whole page."""
    rng = random.Random(7)
    strange = [None, True, -1, 0, 2**70, 1.5, "", "x", "500", [], [1], {}, {"entity": None}]
    kinds = ["payment.captured", "payment.failed", "refund.processed", "payment_link.paid"]
    entities = {
        "payment": PAYMENT | {"amount_refunded": 100, "notes": {"recovery_action_id": "no uuid"}},
        "refund": {
            "id": "r1",
            "payment_id": "pay_1",
            "amount": 100,
            "currency": "INR",
            "status": "processed",
            "created_at": 1_799_999_500,
        },
        "payment_link": {"id": "plink_1", "status": "paid", "amount": 500, "amount_paid": 500},
    }
    unreadable = 0
    for _ in range(5_000):
        payload: dict[str, Any] = {
            name: {"entity": dict(entity)} for name, entity in entities.items()
        }
        changes: dict[str, Any] = {}
        for _ in range(rng.choice([1, 1, 2, 4])):
            name = rng.choice(list(entities))
            place = rng.randrange(8)
            if place == 0:
                payload[name] = rng.choice(strange)
            elif place == 1:
                changes[rng.choice(["payload", "created_at", "account_id"])] = rng.choice(strange)
            elif isinstance(payload[name], dict) and isinstance(payload[name].get("entity"), dict):
                payload[name]["entity"][rng.choice(list(entities[name]))] = rng.choice(strange)
        event = raw(rng.choice(kinds), payload)
        event = replace(event, payload={**event.payload, **changes})
        unreadable += isinstance(read_event(event), Unreadable)
    assert unreadable > 500
