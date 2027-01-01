"""Which way to pay, and roughly when, did a customer name? Closed words, found by written rules.

Never the customer's own words: one of four ways, one of three times, or nothing. It counts only in
a part of a sentence in which the customer wants to pay, asks whether that is possible or says that
they will. "My card was declined" names a card and no wish. Doubt gives nothing: a "not", something
that happened already, a condition, money that should come back, or two different ways.

It promises nothing and holds nothing back. A day for which contact waits is a promise
(`domain/promises/`), and that is decided elsewhere.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Final

from app.domain.promises.dates import DatedText, local_day

_LETTER: Final = r"\w\u0900-\u097F"


def _rule(body: str) -> re.Pattern[str]:
    # \b does not work inside Devanagari words.
    return re.compile(rf"(?<![{_LETTER}])(?:{body})(?![{_LETTER}])", re.IGNORECASE)


class NamedMethod(StrEnum):
    UPI = "upi"
    CARD = "card"
    NETBANKING = "netbanking"
    WALLET = "wallet"


class NamedTime(StrEnum):
    TODAY = "today"
    EVENING = "evening"
    LATER_DAY = "later_day"


@dataclass(frozen=True, slots=True)
class NamedWords:
    method: NamedMethod | None = None
    time: NamedTime | None = None


# An app that is both a wallet and a UPI app names no certain way.
_METHODS: Final = {
    NamedMethod.UPI: _rule(r"upi|g\s?pay|google\s?pay|phonepe|bhim|यूपीआई"),
    NamedMethod.CARD: _rule(
        r"(?<!gift )(?<!sim )(?<!id )(?<!aadhaar )(?<!aadhar )(?<!pan )cards?|कार्ड"
    ),
    NamedMethod.NETBANKING: _rule(r"(?:net|internet)[\s-]?banking|नेट\s?बैंकिंग"),
    NamedMethod.WALLET: _rule(r"wallet|वॉलेट"),
}
_WANTS: Final = _rule(
    r"(?:can|could|may|shall|should)\s+(?:i|we)|(?:i|we)\s+(?:can|could|will|shall|want|prefer)|"
    r"(?:i|we)['’]?ll|(?:i|we)\s+would\s+(?:like|prefer)|(?:i|we)['’]d\s+(?:like|prefer)|"
    r"(?:i\s*a?['’]?m|we\s*(?:a|['’])re)\s+going\s+to|let\s+me|will\s+(?:pay|try|complete|do)|"
    r"is\s+it\s+possible\s+to|how\s+(?:can|do)\s+i|"
    r"kar(?:unga|ungi|enge)|(?:kar\s+)?(?:dunga|dungi|denge|doonga|doongi)|"
    r"(?:kar\s+)?sakt[aie]|karna\s+(?:hai|h|chahta|chahti)|"
    r"(?:कर\s?)?(?:ूंगा|ूंगी)|कर(?:ूंगा|ूंगी|ेंगे)|(?:दूंगा|दूंगी|देंगे)|सकत[ाेी]|करना\s+(?:है|चाहता|चाहती)"
)
_PAYS: Final = _rule(
    r"pay|paying|payment|complete\s+(?:it|this|the\s+(?:order|payment))|try(?:\s+(?:again|it|with))?|"
    r"bhugtan|भुगतान|पेमेंट|पेमेन्ट"
)
# "UPI se kar dunga": the small word says it, without a word for paying.
_WITH_IT: Final = r"\s+(?:se|से)"
_AGAINST: Final = _rule(
    r"not|no|never|can['’]?t|cannot|couldn['’]?t|won['’]?t|don['’]?t|didn['’]?t|unable|"
    r"nahi+n?|nhi+|nai|mat|नहीं|नही|मत|"
    r"was|were|did|had|been|failed|failing|tried|declined|paid|debited|deducted|charged|blocked|"
    r"expired|tha|thi|hua|hui|gaya|gayi|kiya|था|थी|हुआ|हुई|गया|गई|किया|"
    r"if|unless|agar|yadi|अगर|यदि|"
    r"refund(?:ed)?|back|return(?:ed)?|wapas|vapas|वापस|रिफंड|stop|unsubscribe|"
    r"maybe|perhaps|might|shayad|शायद"
)
_EVENING: Final = _rule(r"evening|tonight|shaam|raat|शाम|रात")
_END: Final = re.compile(r"[!?;,\n।|]+|[.](?=\s|$)|\s(?:but|lekin|par|लेकिन)\s", re.IGNORECASE)


def _parts(text: str) -> Iterator[tuple[int, int]]:
    start = 0
    for end in _END.finditer(text):
        yield start, end.start()
        start = end.end()
    yield start, len(text)


def named_words(text: str, *, sent_at: datetime, timezone: str) -> NamedWords:
    dated = DatedText(text, sent_at=sent_at, timezone=timezone)
    methods: set[NamedMethod] = set()
    times: set[NamedTime] = set()
    for start, end in _parts(text):
        said = text[start:end]
        if _AGAINST.search(said) or not _WANTS.search(said):
            continue
        here = {way for way, rule in _METHODS.items() if rule.search(said)}
        with_it = any(
            re.match(_WITH_IT, said[found.end() :], re.IGNORECASE)
            for rule in _METHODS.values()
            for found in rule.finditer(said)
        )
        if not (_PAYS.search(said) or with_it):
            continue
        methods |= here
        day = dated.day(start, end).day
        if day is not None and day > local_day(sent_at, timezone):
            times.add(NamedTime.LATER_DAY)
        elif _EVENING.search(said):
            times.add(NamedTime.EVENING)
        elif day is not None:
            times.add(NamedTime.TODAY)
    return NamedWords(
        methods.pop() if len(methods) == 1 else None, times.pop() if len(times) == 1 else None
    )
