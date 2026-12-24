"""Customer messages without a database: hiding details, reading by rules, checking claims."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.domain.customer_messages.baseline import read_by_rules
from app.domain.customer_messages.claims import (
    Certainty,
    ClaimKind,
    ClaimVerdict,
    CustomerClaim,
    ForeignEvidenceError,
    InvalidReadingError,
    MessageReading,
    PaymentFact,
    ReadingOutcome,
    ReviewReason,
    caution_for,
    check_claim,
    validate_reading,
)
from app.domain.customer_messages.redaction import redact_message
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
