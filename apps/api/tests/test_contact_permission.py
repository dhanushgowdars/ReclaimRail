import pytest

from app.domain.recovery import ContactAnswer, ContactRefusal, RecoveryChannel, contact_refusal
from app.integrations.razorpay.references import contact_permission_channels
from app.services.contact_permission_service import (
    ContactKey,
    Recipient,
    normalized_email,
    normalized_phone,
)

SMS, EMAIL = RecoveryChannel.SMS, RecoveryChannel.EMAIL
SHOP_YES = ContactAnswer(granted=True, from_shop=True, channel=SMS)
PERSON_YES = ContactAnswer(granted=True, from_shop=False, channel=SMS)
NO = ContactAnswer(granted=False, from_shop=False)
KEY = ContactKey(b"a contact key that only tests use")


@pytest.mark.parametrize(
    ("answers", "expected"),
    [
        ((), ContactRefusal.NOT_GIVEN),
        ((SHOP_YES,), None),
        ((SHOP_YES, NO), ContactRefusal.WITHDRAWN),
        ((NO, SHOP_YES), ContactRefusal.WITHDRAWN),
        ((NO, PERSON_YES), None),
        ((PERSON_YES, NO), ContactRefusal.WITHDRAWN),
        ((NO, SHOP_YES, PERSON_YES, NO), ContactRefusal.WITHDRAWN),
    ],
)
def test_the_last_answer_counts_and_a_shop_note_never_undoes_a_no(
    answers: tuple[ContactAnswer, ...], expected: ContactRefusal | None
) -> None:
    assert contact_refusal(SMS, purchase_answers=answers) is expected


def test_a_yes_is_for_one_channel_and_a_no_for_all() -> None:
    assert contact_refusal(EMAIL, purchase_answers=(SHOP_YES,)) is ContactRefusal.NOT_GIVEN
    assert contact_refusal(EMAIL, purchase_answers=(NO,)) is ContactRefusal.WITHDRAWN


def test_a_persons_no_beats_a_yes_for_this_purchase() -> None:
    def ask(*person: ContactAnswer) -> ContactRefusal | None:
        return contact_refusal(SMS, purchase_answers=(PERSON_YES,), person_answers=((), person))

    assert ask(NO) is ContactRefusal.WITHDRAWN
    assert ask(NO, PERSON_YES) is None


@pytest.mark.parametrize(
    "value", ["+91 98765-43210", "9876543210", "09876543210", "00919876543210", "919876543210"]
)
def test_one_number_has_one_spelling(value: str) -> None:
    assert normalized_phone(value) == "919876543210"


@pytest.mark.parametrize("value", [None, "", "12", "abc", "1" * 16])
def test_what_is_not_a_number_is_missing(value: str | None) -> None:
    assert normalized_phone(value) is None


def test_the_placeholder_address_is_not_a_person() -> None:
    assert normalized_email("Void@Razorpay.com") is None
    assert normalized_email(" Asha@Example.com ") == "asha@example.com"


def test_contact_details_and_the_key_never_appear_in_text() -> None:
    recipient = Recipient(phone="+919876543210", email="asha@example.com")
    fingerprints = recipient.fingerprints(KEY)
    text = f"{recipient!r} {KEY!r} {fingerprints}"
    for secret in ("9876543210", "asha", "only tests use"):
        assert secret not in text
    other = ContactKey(b"another key of at least 32 characters")
    assert set(fingerprints).isdisjoint(recipient.fingerprints(other))
    assert KEY.key_id != other.key_id


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("sms", (SMS,)),
        ("email", (EMAIL,)),
        ("sms,email", (SMS, EMAIL)),
        (" SMS , whatsapp ", (SMS,)),
        ("yes", ()),
        ("", ()),
        (True, ()),
        (None, ()),
    ],
)
def test_only_named_channels_in_the_order_are_a_yes(
    value: object, expected: tuple[RecoveryChannel, ...]
) -> None:
    assert contact_permission_channels({"recovery_contact": value}) == expected
    assert contact_permission_channels({}) == ()
