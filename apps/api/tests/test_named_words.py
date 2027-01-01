"""The closed words for a way and a time to pay. Synthetic sentences, written for these tests."""

from datetime import UTC, datetime

import pytest

from app.domain.customer_messages.named_words import named_words
from app.domain.strategy.strategist import CLOSED_WORDS, NAMED_METHOD, NAMED_TIME

SENT = datetime(2026, 12, 1, 6, tzinfo=UTC)


def read(text: str) -> tuple[str | None, str | None]:
    found = named_words(text, sent_at=SENT, timezone="Asia/Kolkata")
    return found.method, found.time


@pytest.mark.parametrize(
    ("text", "method", "time"),
    [
        ("Can I pay by UPI?", "upi", None),
        ("can i pay with card tomorrow", "card", "later_day"),
        ("I will pay tonight by gpay", "upi", "evening"),
        ("I'll pay today", None, "today"),
        ("I can pay in the evening tomorrow", None, "later_day"),
        ("Card failed but can I pay by net banking", "netbanking", None),
        ("UPI se kar dunga shaam ko", "upi", "evening"),
        ("main kal UPI se pay karunga", "upi", "later_day"),
        ("aaj card se karunga", "card", "today"),
        ("मैं कल यूपीआई से भुगतान करूंगा", "upi", "later_day"),
        ("क्या मैं कार्ड से भुगतान कर सकता हूं", "card", None),
    ],
)
def test_a_wish_to_pay_names_a_way_or_a_time(
    text: str, method: str | None, time: str | None
) -> None:
    assert read(text) == (method, time)
    assert method is None or method in CLOSED_WORDS[NAMED_METHOD]
    assert time is None or time in CLOSED_WORDS[NAMED_TIME]


@pytest.mark.parametrize(
    "text",
    [
        "My card was declined",
        "card",
        "Payment by UPI failed yesterday",
        "I don't want to pay by card",
        "main card se nahi karunga",
        "मैं कार्ड से भुगतान नहीं करूंगा",
        "If my salary comes, I will pay on Friday",
        "I will pay by card if it works",
        "I want my payment refunded to my card",
        "can I pay by card or upi",
        "I will pay by paytm",
        "I will buy a gift card",
        "I will call you on phone pe",
        "Stop messaging me, I will not pay today",
        "",
    ],
)
def test_doubt_gives_nothing(text: str) -> None:
    assert read(text) == (None, None)


def test_the_day_is_the_one_of_the_shop() -> None:
    late = datetime(2026, 12, 1, 19, tzinfo=UTC)  # Already 2 December in India.
    for zone, time in (("Asia/Kolkata", "today"), ("UTC", "later_day")):
        found = named_words("I will pay on 2 December", sent_at=late, timezone=zone)
        assert found.time == time
