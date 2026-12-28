"""The contract of docs/contracts.md, section 36. Nothing runs it yet, so these are pure tests."""

import hashlib
import hmac
import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from app.api.routes.customer_messages import message_signature
from app.domain.recovery.original_order import (
    PAGE_WORDS,
    AddressState,
    CheckoutStart,
    CloseReason,
    OrderFacts,
    PageAnswer,
    address_page,
    address_token,
    address_token_hash,
    answer_when_closed,
    may_change,
    may_offer_checkout,
    shown_reference,
)
from app.domain.recovery.shop_messages import (
    Credit,
    PurchaseResult,
    Reason,
    RecoveryIntent,
    Result,
    delivery_headers,
    is_confirmed,
    message_body,
    shop_message_signature,
)

ROOT = Path(__file__).resolve().parents[3]
KEY = "k" * 32
EVENT = UUID("11111111-2222-4333-8444-555555555555")
NOW = datetime(2026, 12, 28, 10, 0, tzinfo=UTC)
TOKEN = address_token(KEY, EVENT)
COMMON = {
    "event_id": EVENT,
    "sequence": 1,
    "created_at": NOW,
    "purchase_number": "A-1042",
    "order_id": "order_Abc123",
    "amount_minor": 349_900,
    "currency": "INR",
}
FACTS = OrderFacts(
    shop_name="Asha Books", order_reference="A-1042", amount_minor=349_900, currency="INR"
)
CHECKOUT = CheckoutStart(key_id="rzp_test_abc", order_id="order_Abc123")


def intent(**changes: object) -> RecoveryIntent:
    values = {
        "pay_url": f"https://pay.example/r/{TOKEN}",
        "pay_until": NOW + timedelta(hours=1),
    }
    return RecoveryIntent.model_validate(COMMON | values | changes)


def result(**changes: object) -> PurchaseResult:
    values = {
        "result": Result.RECOVERED,
        "credit": Credit.REPORTED_BY_ADDRESS,
        "payment_id": "pay_Abc123",
        "receipt_sha256": "a" * 64,
    }
    return PurchaseResult.model_validate(COMMON | values | changes)


# --- states ---------------------------------------------------------------------------------------


def test_only_a_ready_or_opened_address_may_offer_checkout() -> None:
    assert {state for state in AddressState if may_offer_checkout(state)} == {
        AddressState.READY,
        AddressState.OPENED,
    }


def test_no_change_ever_makes_an_ended_address_usable_again() -> None:
    ended = {state for state in AddressState if not may_offer_checkout(state)}
    for old in ended:
        for new in AddressState:
            if may_change(old, new, was_opened=True):
                assert not may_offer_checkout(new), (old, new)


def test_an_address_is_paid_only_after_it_was_opened() -> None:
    for old in AddressState:
        assert not may_change(old, AddressState.PAID, was_opened=False)
    # Checkout was already open when the address ended. The money is real all the same.
    for old in (
        AddressState.OPENED,
        AddressState.PAYMENT_REPORTED,
        AddressState.CLOSED,
        AddressState.EXPIRED,
    ):
        assert may_change(old, AddressState.PAID, was_opened=True)
    assert not may_change(AddressState.READY, AddressState.PAID, was_opened=True)


def test_a_reported_payment_waits_and_paid_is_final() -> None:
    assert not may_change(AddressState.PAYMENT_REPORTED, AddressState.EXPIRED, was_opened=True)
    assert not any(may_change(AddressState.PAID, new, was_opened=True) for new in AddressState)


# --- address --------------------------------------------------------------------------------------


def test_an_address_is_the_same_again_and_different_for_everything_else() -> None:
    assert re.fullmatch(r"[A-Za-z0-9_-]{43}", TOKEN)
    assert address_token(KEY, EVENT) == TOKEN
    assert len({TOKEN, address_token(KEY, uuid4()), address_token("o" * 32, EVENT)}) == 3
    assert EVENT.hex not in TOKEN
    assert re.fullmatch(r"[0-9a-f]{64}", address_token_hash(TOKEN))


# --- page -----------------------------------------------------------------------------------------


def test_every_answer_has_words_and_none_says_too_much() -> None:
    assert set(PAGE_WORDS) == set(PageAnswer)
    for title, text in PAGE_WORDS.values():
        words = f"{title} {text}".lower()
        for never in ("reclaimrail", "razorpay", "you have not paid", "not debited", "_"):
            assert never not in words
    for answer in (PageAnswer.BEING_CONFIRMED, PageAnswer.WAIT):
        assert "do not pay again" in PAGE_WORDS[answer][1]


def test_checkout_is_offered_on_an_open_page_and_on_no_other() -> None:
    assert address_page(PageAnswer.OPEN, order=FACTS, checkout=CHECKOUT).checkout == CHECKOUT
    with pytest.raises(ValidationError, match="Checkout belongs"):
        address_page(PageAnswer.OPEN, order=FACTS)
    for answer in set(PageAnswer) - {PageAnswer.OPEN}:
        with pytest.raises(ValidationError):
            address_page(answer, order=FACTS, checkout=CHECKOUT)
        with pytest.raises(ValidationError):
            address_page(answer, checkout=CHECKOUT)


def test_an_unknown_address_names_no_order_and_every_other_one_does() -> None:
    assert address_page(PageAnswer.NOT_FOUND).order is None
    with pytest.raises(ValidationError, match="names nothing"):
        address_page(PageAnswer.NOT_FOUND, order=FACTS)
    with pytest.raises(ValidationError, match="names its order"):
        address_page(PageAnswer.EXPIRED)


def test_the_customer_does_not_read_why_a_page_was_closed() -> None:
    for reason in CloseReason:
        expected = (
            PageAnswer.ALREADY_PAID if reason is CloseReason.PURCHASE_PAID else PageAnswer.CLOSED
        )
        assert answer_when_closed(reason) is expected


@pytest.mark.parametrize("number", ["order_Abc12345", "pay_29QQoUBi66xm2f", "A/pay_29QQoUBi66"])
def test_a_razorpay_id_is_never_shown_as_the_number_of_an_order(number: str) -> None:
    assert shown_reference(number) is None
    with pytest.raises(ValidationError, match="internal ID"):
        OrderFacts(shop_name="Asha", order_reference=number, amount_minor=1, currency="INR")


@pytest.mark.parametrize("number", ["A-1042", "2026/77", "border_crossing", "order_1"])
def test_the_number_of_the_shop_is_shown(number: str) -> None:
    assert shown_reference(number) == number


def test_a_live_key_cannot_reach_the_page() -> None:
    with pytest.raises(ValidationError):
        CheckoutStart(key_id="rzp_live_abc", order_id="order_Abc123")


# --- messages to the shop -------------------------------------------------------------------------


def test_the_signature_is_the_one_in_the_contract() -> None:
    """Worked out here without our code, as a shop would, and printed in the contract."""
    body = message_body(intent())
    headers = delivery_headers(KEY, account_id="acc_shop", event_id=EVENT, sent_at=NOW, body=body)
    time = headers["X-ReclaimRail-Timestamp"]
    assert time == "1798452000"
    signed = f"reclaimrail-to-shop.v1.acc_shop.{EVENT}.{time}.".encode() + body
    expected = hmac.new(KEY.encode(), signed, hashlib.sha256).hexdigest()
    assert headers["X-ReclaimRail-Signature"] == expected
    contract = (ROOT / "docs/contracts.md").read_text(encoding="utf-8")
    assert body.decode() in contract and expected in contract


def test_neither_side_can_send_the_others_message_back() -> None:
    body = message_body(result())
    time = "1798452000"
    ours = shop_message_signature(
        KEY, account_id="acc_shop", event_id=EVENT, timestamp=time, body=body
    )
    theirs = message_signature(KEY, account_id="acc_shop", timestamp=time, body=body)
    assert ours != theirs
    # Moving parts of the text between the fields does not help either.
    prefix = f"{EVENT}.{time}."
    for stamp, moved in ((time, prefix.encode() + body), (prefix + time, body)):
        assert ours != message_signature(KEY, account_id="acc_shop", timestamp=stamp, body=moved)


def test_a_changed_part_changes_the_signature() -> None:
    body = message_body(intent())
    right = {"account_id": "acc_shop", "event_id": EVENT, "timestamp": "1", "body": body}
    changes = (
        {"account_id": "acc_other"},
        {"event_id": uuid4()},
        {"timestamp": "2"},
        {"body": body + b" "},
    )
    signatures = {shop_message_signature(KEY, **(right | change)) for change in ({}, *changes)}
    assert len(signatures) == 5
    assert shop_message_signature("o" * 32, **right) not in signatures


def test_a_repeat_has_the_same_event_and_body_and_a_new_time() -> None:
    message = intent()
    assert message_body(message) == message_body(
        RecoveryIntent.model_validate_json(message_body(message))
    )
    first, second = (
        delivery_headers(
            KEY, account_id="acc_shop", event_id=EVENT, sent_at=at, body=message_body(message)
        )
        for at in (NOW, NOW + timedelta(minutes=1))
    )
    assert first["X-ReclaimRail-Event"] == second["X-ReclaimRail-Event"]
    assert first["X-ReclaimRail-Signature"] != second["X-ReclaimRail-Signature"]
    with pytest.raises(ValueError, match="time zone"):
        delivery_headers(
            KEY, account_id="acc_shop", event_id=EVENT, sent_at=NOW.replace(tzinfo=None), body=b""
        )


@pytest.mark.parametrize("field", ["customer_name", "phone", "email", "contact", "case_id"])
def test_no_message_has_room_for_contact_data_or_our_ids(field: str) -> None:
    for build in (intent, result):
        with pytest.raises(ValidationError):
            build(**{field: "x"})


def test_the_secret_part_of_an_address_is_not_in_a_log_or_an_error() -> None:
    assert TOKEN not in repr(intent()) and TOKEN not in str(intent())
    with pytest.raises(ValidationError) as refused:
        intent(pay_url=f"ftp://pay.example/r/{TOKEN}")
    assert TOKEN not in str(refused.value)


@pytest.mark.parametrize(
    "changes",
    [
        {"pay_until": NOW},
        {"pay_url": "https://pay.example/r/short"},
        {"pay_url": f"https://pay.example/r/{TOKEN}?next=x"},
        {"test_mode": False},
        {"sequence": 0},
        {"created_at": NOW.replace(tzinfo=None)},
        {"amount_minor": 0},
    ],
)
def test_a_wrong_intent_is_refused(changes: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        intent(**changes)


def test_only_a_recovered_purchase_names_a_payment_and_a_credit() -> None:
    assert result(credit=Credit.PAID_WHILE_ADDRESS_OPEN).payment_id == "pay_Abc123"
    for missing in ("payment_id", "credit"):
        with pytest.raises(ValidationError, match="belong to a recovered"):
            result(**{missing: None})
    for other in (Result.STOPPED, Result.NEEDS_ATTENTION):
        with pytest.raises(ValidationError, match="belong to a recovered"):
            result(result=other, reason=Reason.DISPUTE)


def test_each_reason_belongs_to_its_result() -> None:
    for reason in (*Reason, None):
        fits = []
        for kind in Result:
            paid = {} if kind is Result.RECOVERED else {"credit": None, "payment_id": None}
            try:
                result(result=kind, reason=reason, **paid)
            except ValidationError:
                continue
            fits.append(kind)
        # Ended by the shop: we stopped, or money came all the same and a person has to look.
        both = [Result.STOPPED, Result.NEEDS_ATTENTION]
        assert fits == both if reason is Reason.PURCHASE_ENDED else len(fits) == 1, reason
    # Paid without us is never "recovered".
    with pytest.raises(ValidationError):
        result(reason=Reason.PAID_WITHOUT_US)


def test_a_result_needs_the_hash_of_its_receipt() -> None:
    for wrong in (None, "", "A" * 64, "a" * 63):
        with pytest.raises(ValidationError):
            result(receipt_sha256=wrong)


@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        (200, json.dumps({"event_id": str(EVENT)}).encode(), True),
        (201, json.dumps({"event_id": str(EVENT)}).encode(), False),
        (302, json.dumps({"event_id": str(EVENT)}).encode(), False),
        (200, json.dumps({"event_id": EVENT.hex}).encode(), False),
        (200, b"<html>Welcome</html>", False),
        (200, b"", False),
        (200, b"[]", False),
        (200, b"\xff\xfe", False),
        (200, b"[" * 200_000, False),
        (503, b"", False),
    ],
)
def test_only_the_right_answer_confirms_a_message(status: int, body: bytes, expected: bool) -> None:
    assert is_confirmed(status, body, event_id=EVENT) is expected


# --- the written contract -------------------------------------------------------------------------


def test_the_contract_names_every_word_the_code_uses() -> None:
    text = (ROOT / "docs/contracts.md").read_text(encoding="utf-8")
    section = text.split("## 36. Finishing a purchase on its original order")[1].split("\n## ")[0]
    for words in (AddressState, CloseReason, PageAnswer, Result, Credit, Reason):
        for word in words:
            assert f"`{word.value}`" in section, word
    for title, sentence in PAGE_WORDS.values():
        assert title in section and sentence in section
