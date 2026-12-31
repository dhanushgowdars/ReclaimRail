"""What may leave to an outside model. Every person, number and address here is invented."""

import asyncio
import json
import re
from dataclasses import replace
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from app.domain.customer_messages.baseline import read_by_rules
from app.domain.customer_messages.claims import (
    ClaimKind,
    CustomerClaim,
    MessageReading,
    ReadingOutcome,
    ReadingRequest,
)
from app.domain.customer_messages.privacy import (
    NotSafeToSendError,
    PrivateReader,
    prepare_for_model,
)
from app.domain.customer_messages.redaction import redact_message
from app.evaluation.messages.compare_plan import BENCHMARKS
from app.evaluation.messages.dataset import load_development, load_second


@pytest.mark.parametrize(
    ("text", "secrets"),
    [
        ("My name is Rahul Sharma and I paid", ["Rahul", "Sharma"]),
        ("mera naam priya hai, paise kat gaye", ["priya"]),
        ("मेरा नाम अनिल कुमार है, पैसे कट गए", ["अनिल", "कुमार"]),
        ("Suresh paid it with my card", ["Suresh"]),
        ("I paid. Regards, Anita Rao", ["Anita", "Rao"]),
        ("Deliver to 12 MG Road, Bengaluru 560001. I paid", ["MG Road", "Bengaluru", "560001"]),
        ("flat no 402 sunrise towers andheri. paid already", ["402", "sunrise", "andheri"]),
        ("मकान नंबर 12 गांधी नगर में भेजो", ["गांधी"]),
        ("call 98765 43210, I paid", ["98765", "43210"]),
        ("write to rahul dot sharma at gmail dot com", ["rahul", "sharma", "gmail"]),
        ("card ending 4321 was charged", ["4321"]),
        ("a/c XX1234 se paise gaye", ["XX1234", "1234"]),
        ("I paid, order #A-1234", ["A-1234"]),
        ("Paid, id pay_Zz91LkQ4mmT2a1", ["Zz91LkQ4mmT2a1"]),
        ("GSTIN 29ABCDE1234F1Z5 invoice please", ["29ABCDE1234F1Z5"]),
    ],
)
def test_details_do_not_leave(text: str, secrets: list[str]) -> None:
    prepared = prepare_for_model(redact_message(text).text)
    assert not [secret for secret in secrets if secret.lower() in prepared.text.lower()]


@pytest.mark.parametrize(
    "text",
    [
        "I paid Rs 3,499 by Google Pay but PhonePe says failed",
        "Don't WhatsApp me, bhaiya ji",
        "मुझे पता नहीं, पैसे कटे या नहीं",
        "I am not paying",
        "Paid 5000 from HDFC Bank on Monday",
        "TXN SUCCESS | Status: CAPTURED",
        # T-170: a plain word after "this is", "I am" or "main" is no name.
        "This is fraud, I will complain",
        "This is Fraud. Refund please",
        "This is a scam and I am reporting you",
        "This is cheating.",
        "This is urgent!",
        "This is unauthorised.",
        "This is wrong. Stop.",
        "This is double charge.",
        "I'm unhappy. Please stop.",
        "Msg me one more time and I am blocking you.",
        "main pareshan hoon, galat paise kate",
        "main naraz hoon.",
        "paise bhi mai hi bharunga",
        "main bhi yahi bol rahi hu",
        "I'll pay on 5th Oct",
    ],
)
def test_words_that_matter_stay(text: str) -> None:
    assert prepare_for_model(text).text == text


@pytest.mark.parametrize(
    ("text", "sent"),
    [
        # The word beside a plain one is still hidden, whatever its letters.
        ("this is fraud Sharma", "this is fraud [name]"),
        ("this is fraud sharma", "this is fraud [name]"),
        ("This is Fraud Rahul Sharma", "This is Fraud [name]"),
        ("this is wrong. rahul.", "this is wrong. [name]"),
        ("I am unhappy Rahul", "I am unhappy [name]"),
        ("main galat ravi", "main galat [name]"),
        ("main ravi naraz hoon", "main [name] naraz hoon"),
        ("Fraud Sharma called me", "Fraud [name] called me"),
        ("this is fraud.ravi", "this is [name]"),
        # A cue that can only name somebody hides everything, as before.
        ("my name is Fraud Singh", "my name is [name]"),
        ("mera naam galat singh hai", "mera naam [name] hai"),
        # Words that are also names in India, or that nobody knows here.
        *(
            (f"this is {name}, I paid", "this is [name], I paid")
            for name in (
                "abhi",
                "asha",
                "dukhi",
                "kal",
                "Kush",
                "khushi",
                "Sach",
                "sahi",
                "wahi",
                "june",
                "rahul sharma",
                "Fraudia",
                "gajendran",
            )
        ),
        # A short month is a date only after its day.
        ("Jan paid it", "[name] paid it"),
        ("5 Jan Mohammad ne diya", "5 [name] ne diya"),
    ],
)
def test_a_plain_word_does_not_let_a_name_out(text: str, sent: str) -> None:
    assert prepare_for_model(text).text == sent


def test_no_known_message_loses_a_word_that_is_no_name() -> None:
    """Every saved invented message (T-170). By hand: these four are a person or a place."""
    texts = [
        example.raw_text for example in (*load_development().examples, *load_second().examples)
    ]
    pairs = json.loads((BENCHMARKS / "missed-stops" / "stop-pairs-v1.json").read_text("utf-8"))
    texts += [pair[side] for pair in pairs["pairs"] for side in ("dangerous", "harmless")]
    for file in sorted((BENCHMARKS / "promises").glob("promise-dates-v?.json")):
        texts += [item["text"] for item in json.loads(file.read_text("utf-8"))["messages"]]
    assert len(texts) == 652
    hidden, refused = [], 0
    for text in texts:
        stored = redact_message(text).text
        try:
            prepared = prepare_for_model(stored)
        except NotSafeToSendError:
            refused += 1
            continue
        kept = iter(re.split(r"\[name\]", prepared.text))
        left = stored[len(next(kept)) :]
        for part in kept if "name" in prepared.removed else ():
            word, found, left = left.partition(part) if part else (left, "", "")
            assert found == part
            hidden.append(word)
    assert (hidden, refused) == (["Ramu", "Suresh", "Kochi", "Pune"], 4)


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("nine eight seven six five four three two one zero call me", "spelled_out_number"),
        ("நான் பணம் செலுத்தினேன்", "script_not_checked"),
        ("my aadhaar is with the shop", "names_an_identity_document"),
        ("My [code], can you try from your side?", "speaks_of_a_credential"),
        (("I paid " * 200).strip(), "too_long"),
        ("??", "nothing_left"),
        ("call me on 9876543210", "not_cleaned"),
    ],
)
def test_doubt_means_that_nothing_is_sent(text: str, reason: str) -> None:
    with pytest.raises(NotSafeToSendError) as refused:
        prepare_for_model(text)
    assert refused.value.reason == reason
    assert str(refused.value) == reason  # So no log line can repeat the text.


class SpyReader:
    name, version = "spy", "1"

    def __init__(self) -> None:
        self.seen: list[ReadingRequest] = []

    async def read(self, request: ReadingRequest) -> MessageReading:
        self.seen.append(request)
        return MessageReading(
            claims=(
                CustomerClaim(
                    kind=ClaimKind.PAYMENT_MADE,
                    quote=request.text,
                    start=0,
                ),
            ),
            languages=("en",),
            outcome=ReadingOutcome.READ,
            complete=True,
        )


def test_a_reader_gets_text_and_day_and_the_answer_points_at_the_stored_words() -> None:
    text = "Rahul Sharma here, I paid Rs 3,499, id pay_Zz91LkQ4mmT2a1"
    spy = SpyReader()
    request = ReadingRequest(
        message_id=uuid4(),
        text=text,
        sent_at=datetime(2026, 12, 24, 17, 45, 12, tzinfo=UTC),
        case_id=uuid4(),
    )
    reading = asyncio.run(PrivateReader(spy).read(request))

    (seen,) = spy.seen
    assert "Rahul" not in seen.text and "pay_" not in seen.text and "Rs 3,499" in seen.text
    assert seen.sent_at == datetime(2026, 12, 24, tzinfo=UTC)
    assert (seen.facts, seen.look_up, seen.case_id) == ((), None, None)
    (claim,) = reading.claims
    assert text[claim.start : claim.end] == claim.quote == text
    assert (claim.amount_minor, claim.payment_reference) == (349_900, "pay_Zz91LkQ4mmT2a1")


def test_hidden_words_do_not_move_any_claim() -> None:
    text = "Suresh paid. I paid Rs 500 from card ending 4321. Rahul Sharma says stop messaging me"
    prepared = prepare_for_model(text)
    assert prepared.removed == {"account": 1, "name": 2}
    by_hand = read_by_rules(prepared.text)
    for old, new in zip(by_hand.claims, prepared.restore(by_hand).claims, strict=True):
        assert text[new.start : new.end] == new.quote
        assert old.kind is new.kind
    assert replace(prepared).text == prepared.text
