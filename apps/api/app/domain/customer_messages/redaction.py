"""Clean a customer's text and remove personal details before anything is stored.

Names cannot be found reliably by rules and may stay. Razorpay IDs, dates and amounts of money
stay on purpose, because a claim is checked against them.
"""

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from typing import Final

MAXIMUM_MESSAGE_LENGTH: Final = 2000

# An amount has at most eight digits and no more digits behind it, so it is no phone number.
_KEPT: Final = re.compile(
    r"\b(?:pay|order|plink|rfnd)_(?!\d+\b)[A-Za-z0-9]{6,40}\b"
    r"|(?:₹|\brs\b\.?|\binr\b)\s*(?!(?:\d,?){9})\d[\d,]{0,10}(?:\.\d{1,2})?(?![\d,]|[ .()-]{1,2}\d)"
    r"|(?<!\d)\d{1,2}[-/.]\d{1,2}[-/.](?:\d{4}|\d{2})(?!\d)",
    re.IGNORECASE,
)
_SECRETS: Final = (
    ("link", re.compile(r"\b(?:https?://|www\.)\S+", re.IGNORECASE)),
    ("email", re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")),
    ("upi id", re.compile(r"[\w.-]{2,}@[A-Za-z]{2,}")),
    (
        "code",
        re.compile(
            r"(?:\b(?:otp|cvv|cvc|m?pin|password|passcode)\b|ओटीपी|पिन|पासवर्ड)"
            r"(?:\s+(?:is|was|number|no|hai|है))?\s*[:=-]?\s*(?=\S*\d)\S{3,}",
            re.IGNORECASE,
        ),
    ),
    ("tax id", re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b", re.IGNORECASE)),
    ("number", re.compile(r"\+?\d(?:[ .()-]{0,2}\d){5,}")),
)


@dataclass(frozen=True, slots=True)
class RedactedText:
    text: str
    # How many details of each kind were removed. Never the details.
    removed: dict[str, int]


def _number_kind(digits: str) -> str:
    if 13 <= len(digits) <= 19:
        total = 0
        for index, digit in enumerate(reversed(digits)):
            value = int(digit) * (1 + index % 2)
            total += value - 9 if value > 9 else value
        if total % 10 == 0:
            return "card"
    return "phone" if 10 <= len(digits) <= 13 else "number"


def clean_text(raw: str) -> str:
    """One spelling per character, without invisible characters that could hide a word."""
    text = unicodedata.normalize("NFKC", raw).replace("’", "'").replace("‘", "'")
    text = "".join(
        character
        for character in text
        if character in "\n\t" or unicodedata.category(character) not in {"Cc", "Cf", "Co", "Cs"}
    )
    return re.sub(r"[ \t]+", " ", text).strip()


def redact_message(raw: str) -> RedactedText:
    text = clean_text(raw)
    if not text:
        raise ValueError("The message has no text")
    if len(text) > MAXIMUM_MESSAGE_LENGTH:
        raise ValueError(f"A message may have at most {MAXIMUM_MESSAGE_LENGTH} characters")
    removed: Counter[str] = Counter()

    def hide(part: str) -> str:
        for name, pattern in _SECRETS:

            def replace(match: re.Match[str], name: str = name) -> str:
                kind = name
                if name == "number":
                    kind = _number_kind("".join(filter(str.isdigit, match.group())))
                removed[kind] += 1
                return f"[{kind}]"

            part = pattern.sub(replace, part)
        return part

    # Links and codes go first, so that a kept ID or amount cannot shelter part of them.
    for name in ("link", "code"):
        pattern = dict(_SECRETS)[name]
        text, count = pattern.subn(f"[{name}]", text)
        if count:
            removed[name] += count
    pieces, position = [], 0
    for kept in _KEPT.finditer(text):
        pieces += [hide(text[position : kept.start()]), kept.group()]
        position = kept.end()
    pieces.append(hide(text[position:]))
    return RedactedText(text="".join(pieces), removed=dict(sorted(removed.items())))
