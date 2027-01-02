"""The parts of P3 and P5 that need no table: the past way, the rows, the sample, one record."""

from dataclasses import replace
from datetime import date, datetime
from typing import Any
from uuid import UUID

import pytest

from app.domain.customer_messages.baseline import read_by_rules
from app.domain.customer_messages.claims import Caution, ClaimKind, ReviewReason
from app.domain.purchase_investigation.claim_links import Doubt, Fits, Money, Why
from app.domain.purchase_investigation.facts import PurchaseFacts
from app.domain.purchase_investigation.link_records import LinkRow, link_rows, said_by
from app.domain.purchase_investigation.message_step import Step, in_sample
from app.domain.purchase_investigation.past_way import WAYS, past_way
from app.evaluation.messages.shadow_records import (
    NOT_TIED,
    FirstDecision,
    ModelAnswer,
    StoredMessage,
    opinion_from,
    shadow_record,
)
from app.evaluation.messages.shadow_report import Asked, Evidence, shadow_report
from tests.connection_cases import CAPTURED, FAILED, NOW, facts, payment

CALM = Caution(stop_contact=False, check_payment=False, review=())


# --- The way of a past payment. -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "way"),
    [
        ("Paid by GPay yesterday", "upi"),
        ("My card was declined", "card"),
        ("credit card se payment ho gaya", "card"),
        ("यूपीआई से पैसे कट गए", "upi"),
        ("Net banking se paise kat gaye", "netbanking"),
        ("Money was taken from my wallet", "wallet"),
        # A wish names no past payment.
        ("Payment failed. I want to pay by UPI", None),
        ("UPI se karna hai", None),
        ("Paid by card. Next time I want to pay by UPI", "card"),
        # A way that was not used.
        ("I did not use my card", None),
        ("I didn't pay by UPI, I paid by card", "card"),
        ("UPI se nahi, card se kiya", "card"),
        # Two ways: nobody guesses.
        ("UPI failed, then card", None),
        ("Paid", None),
        ("", None),
        # No way is named by a part of another word.
        ("I discarded it", None),
        ("Cupid sent me", None),
    ],
)
def test_a_past_way_is_named_or_none(text: str, way: str | None) -> None:
    assert past_way(text, 0, len(text)) == way


def test_the_way_beside_a_claim_comes_before_one_further_away() -> None:
    text = "UPI failed. Then I paid by card"
    start = text.index("I paid")
    assert past_way(text, start, len(text)) == "card"
    assert past_way(text, 0, len("UPI failed")) == "upi"


def test_every_way_is_a_word_that_razorpay_uses() -> None:
    assert {"upi", "card", "netbanking", "wallet"} == WAYS


# --- The rows. ----------------------------------------------------------------------------------


def two_payments() -> PurchaseFacts:
    return facts(
        31,
        [
            payment("A", FAILED, opened_case=True, hours=5, method="upi"),
            payment("B", CAPTURED, order="order_new_2", hours=2, method="card"),
        ],
        "purchase_already_paid",
        marked_paid=True,
    )


def tie(purchase: PurchaseFacts, text: str, caution: Caution = CALM) -> tuple[LinkRow, ...]:
    said = said_by(read_by_rules(text).claims, text=text, message_id="m-1", sent_at=NOW)
    return link_rows(purchase, said, caution)


def test_a_claim_is_tied_to_the_payment_it_describes() -> None:
    purchase = two_payments()
    (row,) = tie(purchase, "I paid by card")
    assert (row.claim_number, row.claim_kind, row.said_way) == (1, ClaimKind.PAYMENT_MADE, "card")
    assert (row.fits, row.money) == (Fits.ONE, Money.KEPT)
    assert row.payment_ids == (purchase.payments[1].payment_id,)
    assert (row.step, row.facts_as_of) == (Step.NOTHING, purchase.as_of)


def test_a_reading_without_a_claim_still_leaves_a_row() -> None:
    (row,) = tie(two_payments(), "Thank you")
    assert (row.claim_number, row.claim_kind, row.why) == (0, None, Why.ABOUT_NO_PAYMENT)
    assert row.step is Step.NOTHING


def test_a_stop_stays_a_stop_whatever_the_payments_say() -> None:
    stop = Caution(stop_contact=True, check_payment=False, review=())
    assert {row.step for row in tie(two_payments(), "Stop messaging me. I paid by card", stop)} == {
        Step.STOP
    }


def test_a_row_holds_no_word_of_the_customer() -> None:
    text = "I paid by card, tell Meera at the Jaipur shop"
    for row in tie(two_payments(), text, replace(CALM, review=(ReviewReason.NOT_UNDERSTOOD,))):
        assert "Meera" not in repr(row) and "Jaipur" not in repr(row) and "tell" not in repr(row)


GOOD: dict[str, Any] = {
    "claim_number": 1,
    "claim_kind": ClaimKind.PAYMENT_MADE,
    "said_way": None,
    "fits": Fits.ONE,
    "why": Why.DETAILS_FIT,
    "doubts": (Doubt.OTHER_ORDERS_MAY_EXIST,),
    "payment_ids": ("pay_1",),
    "money": Money.KEPT,
    "step": Step.NOTHING,
    "facts_as_of": NOW,
}


@pytest.mark.parametrize(
    "wrong",
    [
        {"payment_ids": ()},
        {"payment_ids": ("pay_1", "pay_2")},
        {"fits": Fits.SEVERAL, "money": None},
        {"fits": Fits.SEVERAL, "money": None, "payment_ids": ("pay_1", "pay_1")},
        {"fits": Fits.NONE, "money": None},
        {"money": None},
        {"claim_number": 0},
        {"claim_number": -1},
        {"claim_kind": None},
        {"said_way": "cash"},
        {"facts_as_of": datetime(2027, 1, 1)},
    ],
)
def test_a_row_that_the_table_would_refuse_fails_before_it(wrong: dict[str, Any]) -> None:
    LinkRow(**GOOD)
    with pytest.raises(ValueError):
        LinkRow(**GOOD | wrong)


# --- The sample. --------------------------------------------------------------------------------


def test_the_sample_is_one_in_ten_and_never_changes() -> None:
    drawn = [number for number in range(10_000) if in_sample(UUID(int=number))]
    assert 900 < len(drawn) < 1_100
    # Fixed: another rule would be another name (``SAMPLE_RULE``).
    assert drawn[:5] == [3, 6, 27, 28, 29]


# --- One record of the report. ------------------------------------------------------------------

MESSAGE = StoredMessage(
    message_id="m-1",
    purchase_id="p-1",
    received_on=date(2027, 1, 1),
    language="en",
    asked=Asked.MARKED,
    decision=FirstDecision("one", "pay_1", Step.NOTHING, saw_the_model_first=False),
)
ANSWER = ModelAnswer("single_call/invented:4096", None, 900, 1_000)


def row(**more: Any) -> LinkRow:
    return LinkRow(**GOOD | more)


def test_a_record_takes_both_readings_and_the_first_decision() -> None:
    none = {"fits": Fits.NONE, "money": None, "payment_ids": (), "why": Why.DETAILS_FIT_NOTHING}
    record = shadow_record(
        MESSAGE,
        evidence=Evidence.REHEARSAL,
        rules=[row(**none, step=Step.PERSON)],
        model=[row()],
        answer=ANSWER,
    )
    assert record.model is not None and record.person is not None
    assert (record.rules.payment, record.rules.step) == (None, Step.PERSON)
    assert (record.model.payment, record.model.step) == ("pay_1", Step.NOTHING)
    assert record.person.payment == "pay_1" and not record.person.saw_the_model_first
    assert shadow_report([record])["kind_of_evidence"] == "rehearsal"


@pytest.mark.parametrize(
    ("failure", "said"), [("timeout", "timeout"), (None, NOT_TIED)], ids=["failed", "not tied"]
)
def test_no_rows_of_the_model_are_no_usable_answer(failure: str | None, said: str) -> None:
    record = shadow_record(
        MESSAGE,
        evidence=Evidence.REHEARSAL,
        rules=[row()],
        model=[],
        answer=replace(ANSWER, failure=failure),
    )
    assert (record.model, record.failure) == (None, said)


def test_two_claims_about_two_payments_name_no_single_one() -> None:
    two = [row(), row(claim_number=2, payment_ids=("pay_2",))]
    assert opinion_from(two).payment is None
    assert opinion_from([row(), row(claim_number=2)]).payment == "pay_1"


@pytest.mark.parametrize(
    "rows",
    [
        [],
        [row(claim_number=2)],
        [row(), row()],
        [row(), row(claim_number=2, step=Step.STOP)],
        [row(), row(claim_number=2, links_version="other")],
    ],
    ids=["none", "one is missing", "twice", "two steps", "two versions"],
)
def test_rows_that_are_not_one_whole_reading_are_refused(rows: list[LinkRow]) -> None:
    with pytest.raises(ValueError):
        opinion_from(rows)


def test_data_that_does_not_belong_together_is_refused() -> None:
    def build(message: StoredMessage = MESSAGE, **more: Any) -> None:
        given = {"rules": [row()], "model": [row()], "answer": ANSWER} | more
        shadow_record(message, evidence=Evidence.REHEARSAL, **given)

    build()
    with pytest.raises(ValueError, match="same rules"):
        build(model=[row(links_version="other")])
    with pytest.raises(ValueError, match="failed"):
        build(answer=replace(ANSWER, failure="timeout"))
    with pytest.raises(ValueError, match="exactly one"):
        build(replace(MESSAGE, decision=FirstDecision("none", "pay_1", Step.NOTHING, False)))


def test_cannot_be_told_and_none_are_both_no_single_payment() -> None:
    for answer in ("none", "cannot_be_told"):
        record = shadow_record(
            replace(MESSAGE, decision=FirstDecision(answer, None, Step.PERSON, False)),
            evidence=Evidence.REHEARSAL,
            rules=[row()],
            model=[row()],
            answer=ANSWER,
        )
        assert record.person is not None and record.person.payment is None
