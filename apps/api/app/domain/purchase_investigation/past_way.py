"""Which way of paying did a customer use? Closed words, found by written rules.

``named_words`` answers another question: how somebody *wants* to pay. "My card was declined" names
a past try and no wish, and "I will pay by UPI" names no past try. Each rule leaves out what the
other one is for. Doubt gives nothing: two ways, or a way that the customer did not use.

It only helps to tell two payments apart. It never says that a payment was made.
"""

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Final

from app.domain.customer_messages.baseline import LETTER
from app.domain.customer_messages.named_words import named_words

PAST_WAY_VERSION: Final = "past-way-v1"


def _rule(words: str) -> re.Pattern[str]:
    # \b does not work inside Devanagari words.
    return re.compile(rf"(?<!{LETTER.pattern})(?:{words})(?!{LETTER.pattern})", re.IGNORECASE)


# The words of Razorpay for these ways.
_WAYS: Final = {
    "upi": _rule(r"upi|g\s?pay|google\s?pay|phone\s?pe|bhim|यूपीआई|गूगल\s?पे|फोन\s?पे"),
    "card": _rule(r"(?:credit\s|debit\s)?cards?|कार्ड"),
    "netbanking": _rule(r"(?:net|internet)[\s-]?banking|नेट\s?बैंकिंग"),
    "wallet": _rule(r"wallet|वॉलेट"),
}
WAYS: Final = frozenset(_WAYS)
_END: Final = re.compile(r"[!?;,\n।|]+|[.](?=\s|$)|\s(?:but|lekin|par|लेकिन)\s", re.IGNORECASE)
# "Not by UPI", "did not use my card", "UPI se nahi kiya".
_ANY_WAY: Final = "|".join(f"(?:{rule.pattern})" for rule in _WAYS.values())
_NOT_USED: Final = re.compile(
    rf"(?:\bnot|n['’]t)\s+(?:(?:use|used|pay|paid|by|via|with|through|using|from|my|the)\s+)+"
    rf"(?:{_ANY_WAY})|(?:{_ANY_WAY})\s+(?:se|से)\s+(?:nahi+n?|nhi+|नहीं|नही)",
    re.IGNORECASE,
)
# A way that was named for a wish does not depend on the day.
_ANY_DAY: Final = datetime(2027, 1, 1, tzinfo=UTC)


def _ways(words: str) -> frozenset[str]:
    return frozenset(way for way, rule in _WAYS.items() if rule.search(words))


def _parts(text: str) -> Iterator[tuple[int, int]]:
    start = 0
    for end in _END.finditer(text):
        yield start, end.start()
        start = end.end()
    yield start, len(text)


def past_way(text: str, start: int, end: int) -> str | None:
    """The way beside the claim at ``start`` to ``end``: in its own words, else in its part of the
    sentence, else anywhere in the message."""
    parts = [
        (begin, stop)
        for begin, stop in _parts(text)
        if named_words(text[begin:stop], sent_at=_ANY_DAY, timezone="UTC").method is None
        and not _NOT_USED.search(text[begin:stop])
    ]
    beside = [(begin, stop) for begin, stop in parts if begin < end and start < stop]
    own = [(max(begin, start), min(stop, end)) for begin, stop in beside]
    for places in (own, beside, parts):
        found = frozenset[str]().union(*(_ways(text[begin:stop]) for begin, stop in places))
        if found:
            return next(iter(found)) if len(found) == 1 else None
    return None
