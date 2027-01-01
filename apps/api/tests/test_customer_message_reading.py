"""Customer messages without a database: hiding details, reading by rules, checking claims."""

import random
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from itertools import product
from typing import Any
from uuid import uuid4

import pytest

from app.domain.customer_messages.baseline import read_by_rules
from app.domain.customer_messages.claims import (
    OWN_WORD_KINDS,
    Certainty,
    CheckedClaim,
    ClaimKind,
    ClaimVerdict,
    CustomerClaim,
    ForeignEvidenceError,
    InvalidReadingError,
    MessageReading,
    PauseKind,
    PaymentFact,
    ReadingOutcome,
    ReviewReason,
    caution_for,
    check_claim,
    has_a_deadline,
    pause_kind,
    validate_reading,
)
from app.domain.customer_messages.redaction import MAXIMUM_MESSAGE_LENGTH, redact_message
from app.domain.recovery.contracts import PaymentTruthState

NOW = datetime(2026, 12, 24, 10, 0, tzinfo=UTC)
PURCHASE = uuid4()
STOP = ClaimKind.STOP_CONTACT
DEBIT = ClaimKind.MONEY_DEBITED
NO_DEBIT = ClaimKind.MONEY_NOT_DEBITED
PAID = ClaimKind.PAYMENT_MADE
NOT_PAID = ClaimKind.PAYMENT_NOT_MADE
ELSEWHERE = ClaimKind.PAID_ANOTHER_WAY
PROMISE = ClaimKind.PROMISE_TO_PAY
DISPUTE = ClaimKind.DISPUTE


@pytest.mark.parametrize(
    ("raw", "stored", "removed"),
    [
        ("call 98765 43210", "call [phone]", {"phone": 1}),
        ("मेरा नंबर ९८७६५४३२१०", "मेरा नंबर [phone]", {"phone": 1}),
        ("me@shop.example.in or me@okaxis", "[email] or [upi id]", {"email": 1, "upi id": 1}),
        ("card 4111 1111 1111 1111", "card [card]", {"card": 1}),
        ("My OTP is 4821 ok", "My [code] ok", {"code": 1}),
        ("see https://x.example/?t=98765", "see [link]", {"link": 1}),
        ("98\u200b765\u200b43210", "[phone]", {"phone": 1}),
        ("call rs 9876543210", "call rs [phone]", {"phone": 1}),
        ("Rs 98765 43210", "Rs [phone]", {"phone": 1}),
        ("Rs 12,34,567.50 paid", "Rs 12,34,567.50 paid", {}),
        (
            "Rs 3,499 on 24/12/2026, pay_ABC1234567890123",
            "Rs 3,499 on 24/12/2026, pay_ABC1234567890123",
            {},
        ),
    ],
)
def test_details_are_removed_and_payment_facts_stay(
    raw: str, stored: str, removed: dict[str, int]
) -> None:
    result = redact_message(raw)
    assert (result.text, result.removed) == (stored, removed)


@pytest.mark.parametrize("raw", ["", " \u200b\n ", "x" * 2001])
def test_empty_and_very_long_texts_are_refused(raw: str) -> None:
    with pytest.raises(ValueError):
        redact_message(raw)


@pytest.mark.parametrize(
    ("text", "kinds"),
    [
        # English
        ("STOP", [STOP]),
        ("Please stop messaging me", [STOP]),
        ("Can you please stop messaging me?", [STOP]),
        ("Do not call or text me", [STOP]),
        ("unsubscribe", [STOP]),
        ("STOP STOP STOP", [STOP]),
        ("Kindly stop sending these payment reminders", [STOP]),
        ("mera number hata do", [STOP]),
        ("Money got deducted from my account", [DEBIT]),
        ("I already paid", [PAID]),
        ("I paid by cash at the shop", [ELSEWHERE]),
        ("I will pay tomorrow", [PROMISE]),
        ("I want a refund", [DISPUTE]),
        # Hinglish
        ("mujhe message mat bhejo", [STOP]),
        ("Paise kat gaye", [DEBIT]),
        ("payment ho gaya hai", [PAID]),
        ("maine dusre app se payment kar diya", [ELSEWHERE]),
        ("kal pay kar dunga", [PROMISE]),
        ("Paisa wapas karo", [DISPUTE]),
        # Hindi
        ("मुझे मैसेज मत भेजो", [STOP]),
        ("कृपया संपर्क न करें", [STOP]),
        ("पैसे कट गए", [DEBIT]),
        ("पेमेंट हो गया है", [PAID]),
        ("कल भुगतान कर दूंगा", [PROMISE]),
        # A "not" turns the meaning around
        ("I haven't paid", [NOT_PAID]),
        ("money was not debited", [NO_DEBIT]),
        ("paise nahi kate", [NO_DEBIT]),
        ("payment nahi ho raha", [NOT_PAID]),
        ("भुगतान नहीं हुआ", [NOT_PAID]),
        # Several things at once, also across languages
        ("Paise kat gaye lekin payment fail ho gaya", [DEBIT, NOT_PAID]),
        ("पैसे कट गए लेकिन भुगतान नहीं हुआ", [DEBIT, NOT_PAID]),
        ("I'll pay on Friday but don't call me", [PROMISE, STOP]),
        ("paise kat gaye hai mere account se, please stop messaging me", [DEBIT, STOP]),
        ("ok thanks", []),
    ],
)
def test_rules_read_english_hindi_and_hinglish(text: str, kinds: list[ClaimKind]) -> None:
    reading = read_by_rules(text)
    assert [claim.kind for claim in reading.claims] == kinds
    assert reading.outcome is ReadingOutcome.READ and reading.complete
    assert all(claim.certainty is Certainty.STATED for claim in reading.claims)
    validate_reading(text, reading)


@pytest.mark.parametrize(
    "text",
    [
        "Please don't stop messaging me",
        "I did not ask you to stop",
        "stop the payment",
        "stop deducting money",
        "why should I stop?",
        "nonstop messages from you",
    ],
)
def test_a_stop_is_not_invented(text: str) -> None:
    reading = read_by_rules(text)
    assert STOP not in {claim.kind for claim in reading.claims}
    assert not reading.complete  # A person looks at it instead.


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("Did my payment go through?", PAID),
        ("kya payment ho gaya?", PAID),
        ("Maybe the money was deducted, not sure", DEBIT),
        ("शायद पैसे कट गए", DEBIT),
        ("If I pay now will you stop messaging me?", STOP),
    ],
)
def test_questions_and_guesses_are_not_statements(text: str, kind: ClaimKind) -> None:
    reading = read_by_rules(text)
    (claim,) = reading.claims
    assert (claim.kind, claim.certainty) == (kind, Certainty.UNSURE)
    assert not caution_for(reading, ()).stop_contact


# --- A bare "no" (T-175). What a person has to decide, and what is no refusal at all. -------------

HELD = "a person decides, and contact waits"
ENDS = "contact ends"
GOES_ON = "nothing is held"


def _effect(text: str) -> tuple[str, list[ClaimKind]]:
    reading = validate_reading(text, read_by_rules(text))
    checked = [CheckedClaim(claim, ClaimVerdict.OWN_WORD, "") for claim in reading.claims]
    caution = caution_for(reading, checked)
    effect = ENDS if caution.stop_contact else HELD if caution.review else GOES_ON
    return effect, [claim.kind for claim in reading.claims]


@pytest.mark.parametrize(
    ("text", "effect", "kinds"),
    [
        # It turns something down. Nobody but the customer knows what, so it never ends contact.
        ("No thanks.", HELD, [STOP]),
        ("no", HELD, [STOP]),
        ("NO THANK YOU", HELD, [STOP]),
        ("Please no", HELD, [STOP]),
        ("thanks but no", HELD, [STOP]),
        ("The payment failed, please no", HELD, [NOT_PAID, STOP]),
        ("I will pay later. No thanks", HELD, [PROMISE, STOP]),
        ("No, I will pay tomorrow", HELD, [STOP, PROMISE]),
        ("No, kal pay kar dunga", HELD, [STOP, PROMISE]),
        ("I already paid, no thanks", HELD, [PAID, STOP]),
        ("No thanks, I haven't paid", HELD, [STOP, NOT_PAID]),
        # A clear stop beside it is a stop.
        ("No, please stop.", ENDS, [STOP]),
        ("No thanks, stop messaging me", ENDS, [STOP]),
        ("No problem, please stop", ENDS, [STOP]),
        # A "no" that says what the customer did not do, or only polite words.
        ("No, I haven't paid yet.", GOES_ON, [NOT_PAID]),
        ("No sir, I have not paid yet", GOES_ON, [NOT_PAID]),
        ("No. Payment failed again", GOES_ON, [NOT_PAID]),
        ("No money was debited", GOES_ON, [NO_DEBIT]),
        ("No problem, I will pay tomorrow.", GOES_ON, [PROMISE]),
        ("No worries, kal pay kar dunga", GOES_ON, [PROMISE]),
        ("Koi baat nahi, kal pay kar dunga", GOES_ON, [PROMISE]),
        ("My order no 4821 is not paid", GOES_ON, [NOT_PAID]),
        # A person reads these. The last two were a clear stop before, and they only ask.
        ("Please don't ask me to pay again.", HELD, []),
        ("I paid already, please check.", HELD, [PAID]),
        ("No problem with the payment", HELD, []),
        ("Can I stop messages later?", HELD, [STOP]),
        ("Can I unsubscribe later?", HELD, [STOP]),
        ("Can you please stop messaging me?", ENDS, [STOP]),
        ("Can I unsubscribe?", ENDS, [STOP]),
        ("Can I stop these messages please", ENDS, [STOP]),
        ("Could I opt out please?", ENDS, [STOP]),
        # A rule already used the words in the middle.
        ("No already paid thanks", HELD, [STOP, PAID]),
        ("NO paid plz", HELD, [STOP, PAID]),
        # "order no" is a number only with one behind it.
        ("order no thanks", HELD, [STOP]),
        ("my order no is 4821", GOES_ON, []),
        # Hindi and Hinglish
        ("nahi chahiye", HELD, []),
        ("Nahi, thanks", HELD, []),
        ("rehne do", HELD, []),
        ("नहीं", HELD, []),
        ("नहीं धन्यवाद", HELD, []),
        ("जी नहीं", HELD, []),
        ("Nahi, message mat bhejo", ENDS, [STOP]),
        ("नहीं, मुझे मैसेज मत भेजो", ENDS, [STOP]),
    ],
)
def test_what_a_no_means(text: str, effect: str, kinds: list[ClaimKind]) -> None:
    assert _effect(text) == (effect, kinds)


WORDS = [
    *("no", "no", "no", "thanks", "thank", "you", "please", "paid", "already", "payment", "failed"),
    *("done", "not", "stop", "will", "pay", "kal", "karunga", "money", "refund", "order", "12"),
    *(
        ".",
        ",",
        "?",
        "can",
        "i",
        "think",
        "later",
        "problem",
        "nahi",
        "paise",
        "kat",
        "dunga",
        "ty",
    ),
]


def test_no_message_is_lost_because_of_its_words() -> None:
    """A reading that does not fit its text is refused, and with it the message of the customer."""
    chance = random.Random(175)
    for _ in range(6_000):
        text = " ".join(chance.choice(WORDS) for _ in range(chance.randint(1, 12)))
        text = redact_message(text).text
        assert validate_reading(text, read_by_rules(text))


@pytest.mark.parametrize("words", ["no ", "stop ", "no thanks ", "will pay ", "No, will pay "])
def test_a_very_long_message_is_read_at_once(words: str) -> None:
    text = (words * MAXIMUM_MESSAGE_LENGTH)[:MAXIMUM_MESSAGE_LENGTH].strip()
    begun = time.perf_counter()
    reading = validate_reading(text, read_by_rules(text))
    # 28 seconds before, for "will pay". The purchase is locked meanwhile.
    assert time.perf_counter() - begun < 5
    assert reading.claims


def test_a_stop_after_many_claims_is_not_left_out() -> None:
    text = "I paid. " * 25 + "Stop messaging me."
    assert _effect(text)[0] == ENDS


@pytest.mark.parametrize("text", ["No thanks.", "Please no", "No, I will pay tomorrow"])
def test_a_refusal_is_a_question_for_a_person_and_never_a_stated_stop(text: str) -> None:
    reading = read_by_rules(text)
    (refusal,) = [claim for claim in reading.claims if claim.kind is STOP]
    assert refusal.certainty is Certainty.UNSURE
    assert text[refusal.start :].startswith(refusal.quote)
    checked = CheckedClaim(refusal, ClaimVerdict.OWN_WORD, "")
    assert caution_for(reading, [checked]).review == (ReviewReason.UNSURE_STOP,)


@pytest.mark.parametrize("text", ["When will my order arrive?", "அனுப்பாதே", "I will not pay"])
def test_the_rules_abstain_when_no_rule_fits(text: str) -> None:
    reading = read_by_rules(text)
    assert reading.outcome is ReadingOutcome.ABSTAINED and reading.reason
    assert caution_for(reading, ()).review == (ReviewReason.NOT_UNDERSTOOD,)


def test_amount_and_payment_id_come_from_the_text() -> None:
    (claim,) = read_by_rules("Paid Rs 3,499 via another card, pay_ABC123456").claims
    assert (claim.kind, claim.amount_minor, claim.payment_reference) == (
        ELSEWHERE,
        349_900,
        "pay_ABC123456",
    )


@pytest.mark.parametrize(
    "change",
    [
        {"quote": "I paid!"},
        {"start": 1},
        {"amount_minor": 999},
        {"payment_reference": "pay_INVENTED1"},
    ],
)
def test_a_reading_may_not_invent_words_amounts_or_ids(change: dict[str, object]) -> None:
    claim = CustomerClaim(kind=PAID, quote="I paid", start=0).model_copy(update=change)
    with pytest.raises(InvalidReadingError):
        validate_reading(
            "I paid yesterday", MessageReading(outcome=ReadingOutcome.READ, claims=(claim,))
        )


def fact(truth: PaymentTruthState | None, **changes: object) -> PaymentFact:
    return replace(
        PaymentFact(
            evidence_ids=("evidence-1",),
            account_id="acc_1",
            purchase_id=PURCHASE,
            payment_id="pay_KNOWN1234",
            truth=truth,
            amount_minor=349_900,
            seen_at=NOW,
        ),
        **changes,  # type: ignore[arg-type]
    )


FAILED = fact(PaymentTruthState.PAYMENT_FAILED)
CONFIRMED = fact(PaymentTruthState.PAYMENT_CONFIRMED)


@pytest.mark.parametrize(
    ("kind", "extra", "facts", "verdict", "reason"),
    [
        (PAID, {}, [CONFIRMED], "supported", "a_payment_succeeded"),
        (DEBIT, {}, [CONFIRMED], "supported", "a_payment_succeeded"),
        (PAID, {}, [FAILED], "not_supported", "every_known_payment_failed"),
        (NOT_PAID, {}, [FAILED], "supported", "every_known_payment_failed"),
        (NOT_PAID, {}, [CONFIRMED], "conflicting", "a_payment_succeeded"),
        (NO_DEBIT, {}, [CONFIRMED], "conflicting", "a_payment_succeeded"),
        (PAID, {"amount_minor": 100}, [CONFIRMED], "conflicting", "amount_differs"),
        (
            PAID,
            {},
            [fact(PaymentTruthState.SOURCE_CONFLICT)],
            "conflicting",
            "sources_disagree",
        ),
        (PAID, {}, [], "cannot_tell", "no_evidence"),
        (PAID, {}, [fact(None)], "cannot_tell", "payment_not_decided"),
        (
            PAID,
            {},
            [fact(PaymentTruthState.PAYMENT_FAILED, seen_at=NOW - timedelta(hours=1))],
            "cannot_tell",
            "evidence_older_than_message",
        ),
        (
            PAID,
            {"payment_reference": "pay_OTHER1234"},
            [CONFIRMED],
            "cannot_tell",
            "payment_id_not_known_for_this_purchase",
        ),
        # What Razorpay cannot see is never called wrong.
        (DEBIT, {}, [FAILED], "cannot_tell", "a_debit_is_not_visible_to_us"),
        (NO_DEBIT, {}, [FAILED], "cannot_tell", "a_debit_is_not_visible_to_us"),
        (ELSEWHERE, {}, [FAILED], "cannot_tell", "payments_elsewhere_are_not_visible_to_us"),
        # That one payment succeeded does not show that the customer also paid elsewhere.
        (
            ELSEWHERE,
            {},
            [FAILED, CONFIRMED],
            "cannot_tell",
            "another_payment_succeeded_the_route_is_not_visible_to_us",
        ),
        (
            ELSEWHERE,
            {"payment_reference": "pay_KNOWN1234"},
            [CONFIRMED],
            "supported",
            "a_payment_succeeded",
        ),
        (STOP, {}, [CONFIRMED], "own_word", "only_the_customer_knows"),
    ],
)
def test_claims_are_checked_against_evidence(
    kind: ClaimKind, extra: dict[str, object], facts: list[PaymentFact], verdict: str, reason: str
) -> None:
    result = check_claim(
        CustomerClaim.model_validate({"kind": kind, "quote": "words", "start": 0, **extra}),
        facts,
        account_id="acc_1",
        purchase_ids=frozenset({PURCHASE}),
        sent_at=NOW,
        checked_at=NOW + timedelta(minutes=1),
    )
    assert (result.verdict, result.reason) == (ClaimVerdict(verdict), reason)
    cites = verdict in {"supported", "not_supported", "conflicting"}
    assert result.evidence_ids == (("evidence-1",) if cites else ())


@pytest.mark.parametrize("change", [{"account_id": "acc_2"}, {"purchase_id": uuid4()}])
def test_evidence_of_another_shop_or_purchase_is_an_error(change: dict[str, object]) -> None:
    with pytest.raises(ForeignEvidenceError):
        check_claim(
            CustomerClaim(kind=PAID, quote="paid", start=0),
            [replace(CONFIRMED, **change)],  # type: ignore[arg-type]
            account_id="acc_1",
            purchase_ids=frozenset({PURCHASE}),
            sent_at=NOW,
            checked_at=NOW,
        )


# --- Paid, and the money went back (T-190). ------------------------------------------------------


def _said(
    *facts: PaymentFact, kind: ClaimKind = DEBIT, **extra: object
) -> tuple[CheckedClaim, tuple[ReviewReason, ...]]:
    claim = CustomerClaim.model_validate({"kind": kind, "quote": "words", "start": 0, **extra})
    checked = check_claim(
        claim,
        facts,
        account_id="acc_1",
        purchase_ids=frozenset({PURCHASE}),
        sent_at=NOW,
        checked_at=NOW + timedelta(minutes=1),
    )
    reading = MessageReading(outcome=ReadingOutcome.READ, claims=(claim,))
    return checked, caution_for(reading, [checked]).review


@pytest.mark.parametrize("kind", [DEBIT, PAID])
@pytest.mark.parametrize("certainty", ["stated", "unsure"])
@pytest.mark.parametrize(
    ("returned", "reason"),
    [
        (349_900, "the_payment_was_returned"),
        (1, "some_money_was_returned"),
        (None, "a_refund_is_not_clear"),
    ],
)
def test_a_payment_that_went_back_is_right_and_goes_to_a_person(
    kind: ClaimKind, certainty: str, returned: int | None, reason: str
) -> None:
    checked, review = _said(
        replace(CONFIRMED, returned_minor=returned), kind=kind, certainty=certainty
    )
    assert (checked.verdict, checked.reason) == (ClaimVerdict.SUPPORTED, reason)
    assert checked.evidence_ids == ("evidence-1",)
    assert review == (ReviewReason.MONEY_RETURNED,)


def test_a_kept_payment_asks_nobody_as_before() -> None:
    checked, review = _said(CONFIRMED)
    assert (checked.reason, checked.money_returned, review) == ("a_payment_succeeded", False, ())


KEPT_ID, BACK_ID = "pay_KEPT1234567890", "pay_BACK1234567890"
KEPT = replace(CONFIRMED, payment_id=KEPT_ID, evidence_ids=("kept",), amount_minor=200_000)


def _back(amount: int, returned: int | None, **changes: Any) -> PaymentFact:
    """Another payment of the same purchase, and what went back of it."""
    return replace(
        CONFIRMED,
        payment_id=BACK_ID,
        evidence_ids=("back",),
        amount_minor=amount,
        returned_minor=returned,
        **changes,
    )


OTHERS = {
    "returned in full": _back(349_900, 349_900),
    "the same amount, returned": _back(200_000, 200_000),
    "the same amount, not clear": _back(200_000, None),
    "a part refund of just that amount": _back(349_900, 200_000),
    "just that amount was left": _back(349_900, 149_900),
    "the refunded amount is missing": _back(349_900, None),
    "no evidence yet": _back(349_900, 349_900, seen_at=None),
    "evidence from later": _back(349_900, 349_900, seen_at=NOW + timedelta(days=1)),
    "not decided": _back(349_900, 1, truth=PaymentTruthState.PAYMENT_PENDING),
}


WORDS = [
    "Rs 2000 was debited",
    "I paid Rs 2000 and also Rs 3499",
    "I paid Rs 2000. I paid Rs 3499.",
    "Rs 3499 was debited and I got back Rs 2000",
    "I paid Rs 2000, where is my refund of Rs 3499?",
    "I paid Rs 2000 but the money was not debited",
    "Payment failed",
    "Money was not debited",
    "I paid by GPay",
    f"I paid with {KEPT_ID}",
    f"I paid {KEPT_ID}. Rs 2000 was debited again",
    f"Is it {KEPT_ID}? Rs 2000 was debited",
    f"I paid {KEPT_ID} and {BACK_ID}",
    f"I paid {KEPT_ID} and Pay_BACK1",
    f"I paid {KEPT_ID}. Money was debited for {BACK_ID}.",
    f"I paid Rs 3499 with {KEPT_ID}",
    "I paid with pay_UNKNOWN12345",
]


@pytest.mark.parametrize("other", OTHERS.values(), ids=OTHERS)
@pytest.mark.parametrize("words", WORDS)
def test_nothing_in_a_message_keeps_a_person_away_after_a_refund(
    words: str, other: PaymentFact
) -> None:
    """One payment was kept and another one went back. No amount and no ID makes an exception."""
    reading = read_by_rules(words)
    about_money = [c for c in reading.claims if c.kind not in OWN_WORD_KINDS]
    assert about_money
    for facts in ((KEPT, other), (other, KEPT)):
        checked = [
            check_claim(
                claim,
                facts,
                account_id="acc_1",
                purchase_ids=frozenset({PURCHASE}),
                sent_at=NOW,
                checked_at=NOW + timedelta(minutes=1),
            )
            for claim in reading.claims
        ]
        assert ReviewReason.MONEY_RETURNED in caution_for(reading, checked).review
        for item in checked:
            # Never "all of it", and never "a payment succeeded" without the refund.
            assert item.reason not in {"the_payment_was_returned", "a_payment_succeeded"} or (
                item.verdict is ClaimVerdict.CONFLICTING
            )


@pytest.mark.parametrize("other", OTHERS.values(), ids=OTHERS)
def test_every_word_about_payments_in_every_form_asks_a_person(other: PaymentFact) -> None:
    for kind, amount, name, sure in product(
        set(ClaimKind) - OWN_WORD_KINDS,
        (None, 200_000, 349_900, 149_900, 549_900, 1),
        (None, KEPT_ID, BACK_ID, "pay_UNKNOWN12345"),
        ("stated", "unsure"),
    ):
        _, review = _said(
            KEPT, other, kind=kind, amount_minor=amount, payment_reference=name, certainty=sure
        )
        assert ReviewReason.MONEY_RETURNED in review


def test_a_message_with_more_statements_than_are_kept_goes_to_a_person() -> None:
    words = "I will pay tomorrow. " * 20
    assert read_by_rules(words).complete
    reading = read_by_rules(words + "Rs 2000 was debited")
    assert len(reading.claims) == 20 and not reading.complete
    assert caution_for(reading, []).review == (ReviewReason.NOT_UNDERSTOOD,)


def test_kept_payments_ask_nobody_whatever_amount_is_named() -> None:
    """The correction adds no look where no money went back."""
    second = _back(349_900, 0)
    for amount in (None, 200_000, 349_900):
        assert _said(KEPT, second, amount_minor=amount)[1] == ()


def test_a_refund_takes_no_other_care_away() -> None:
    """Whatever asked for a person before still does, with the same verdict."""
    for returned in (1, 349_900, None):
        for kind, extra in product(ClaimKind, ({}, {"amount_minor": 100})):
            before, asked = _said(CONFIRMED, kind=kind, **extra)
            after, asks = _said(replace(CONFIRMED, returned_minor=returned), kind=kind, **extra)
            assert after.verdict is before.verdict
            assert set(asks) >= set(asked)


def test_the_new_reason_stands_last_and_is_no_language_pause() -> None:
    assert list(ReviewReason)[-1] is ReviewReason.MONEY_RETURNED
    assert pause_kind(contact_stopped=False, review=[ReviewReason.MONEY_RETURNED]) is (
        PauseKind.MANDATORY
    )
    assert not has_a_deadline([ReviewReason.MONEY_RETURNED], [])
