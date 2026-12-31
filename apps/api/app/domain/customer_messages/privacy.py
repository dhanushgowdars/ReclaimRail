"""A second, stricter cleaning, only for text that would leave to an outside model.

What is stored was cleaned once by ``redaction``. Here everything goes that a reader does not need:
names, addresses, IDs, exact times. When the result still looks personal, or when these rules
cannot judge the text at all, nothing is sent and the written rules decide alone.

This is not anonymisation. A name in lower-case Latin or in Hindi letters without a cue such as "my
name is", or a street without a typical word, is not recognised. ``docs/contracts.md``, section 28.
"""

import re
import unicodedata
from bisect import bisect_right
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC
from typing import Final

from app.domain.customer_messages.baseline import LETTER, named_amount
from app.domain.customer_messages.claims import (
    ClaimKind,
    CustomerClaim,
    MessageReader,
    MessageReading,
    ReadingRequest,
    references_in,
    validate_reading,
)
from app.domain.customer_messages.redaction import redact_message

PRIVACY_VERSION: Final = "p2"
# A long letter holds more that nobody foresaw. A person reads it.
MAXIMUM_TEXT_TO_SEND: Final = 1_000


class NotSafeToSendError(ValueError):
    """The text stays here. The reason names a rule and never a word of the text."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


_WORD: Final = r"[^\W\d_][\w\u0900-\u097F'.-]*"
_HINDI: Final = r"[\u0900-\u0963\u0966-\u097F]+"
# Words that follow a cue such as "I am" and are no name. What comes after them is not looked at.
_NO_NAME_WORDS: Final = (
    "not|now|the|a|an|very|so|still|just|also|already|really|sure|done|getting|going|waiting|"
    "trying|unable|able|sorry|here|in|on|at|from|your|my|to|and|or|is|was|hai|tha|nahi|nahin|"
    "fed|tired|sick|angry|happy|paying|facing|asking|writing|calling|unsure|confused|out|back|with|"
    "for|about|no|yet|too|stuck|using|travelling|traveling|busy|late|broke"
)
_NO_NAME: Final = rf"(?!(?:{_NO_NAME_WORDS})\b)"
_WHO: Final = (
    _NO_NAME + r"([a-z][a-z'.-]+(?:\s+(?!hai\b|hoon\b|hun\b|and\b|from\b|my\b)[a-z][a-z'.-]+)?)"
    r"(?=\s+(?:hai|hoon|hun|here|speaking|bol|from|and)\b|\s*[,.!;:\n]|\s*$)"
)
# These begin an introduction or any other sentence: "I am Rahul", "I am blocking you".
_MAYBE_WHO: Final = re.compile(r"\b(?:this\s+is|i\s+am|i'm|main|mai)\s+" + _WHO, re.IGNORECASE)
# Each pattern has one group, the part to hide. The words before it stay, so the sense stays.
_HIDDEN: Final[tuple[tuple[str, re.Pattern[str]], ...]] = tuple(
    (kind, re.compile(pattern, flags))
    for kind, flags, pattern in (
        ("payment id", 0, r"\b((?:pay|order|plink|rfnd)_[A-Za-z0-9]{4,})"),
        (
            "email",
            re.IGNORECASE,
            r"\b((?:\w+\s+dot\s+)*[\w.+-]+\s*(?:@|\(at\)|\[at\]|\bat\b)\s*[\w-]+\s*(?:\.|\bdot\b)\s*(?:com|in|org|net|co)\b)",
        ),
        ("handle", 0, r"(?<!\w)(@[A-Za-z_][\w.]{2,})"),
        # Bank branch, tax and shop numbers: letters and digits in one word.
        ("reference", 0, r"(?<![\w#])(#\s?[\w-]*\d[\w-]*)"),
        (
            "reference",
            0,
            r"\b((?=[A-Za-z0-9/-]*[A-Za-z])(?=(?:[A-Za-z/-]*\d){3})[A-Za-z0-9][A-Za-z0-9/-]{4,})\b",
        ),
        (
            "account",
            re.IGNORECASE,
            r"\b(?:a/c|ac|acct|account|card|khata|khate|utr|rrn|ref(?:erence)?|txn|order|booking|invoice)"
            r"(?:\s+(?:no|number|num|id|ending|ends|ending\s+in|ending\s+with|with|in|last\s+(?:four|4)|is|ka|"
            r"digits?))*\.?\s*[:#-]?\s*([xX*.]*\d{3,}[\w-]*)",
        ),
        ("account", 0, r"(?<!\w)([xX*]{2,}\s?\d{2,})"),
        (
            "name",
            re.IGNORECASE,
            r"\b(?:my\s+name\s+is|name\s*[:=-]|name\s+is|mera\s+naam|mera\s+nam|naam\s+hai)\s+"
            + _WHO,
        ),
        (
            "name",
            0,
            r"(?:मेरा\s+नाम|नाम)\s*[:-]?\s*(" + _HINDI + r"(?:\s+(?!है|हैं|और)" + _HINDI + r")?)",
        ),
        ("name", 0, r"(?:श्री|श्रीमती|कुमारी)\s+(" + _HINDI + r"(?:\s+" + _HINDI + r")?)"),
        (
            "name",
            re.IGNORECASE,
            r"\b(?:mr|mrs|ms|dr|shri|smt|sri|kumari)\b\.?\s+(" + _WORD + r"(?:\s+[A-Z][\w'.-]+)?)",
        ),
        (
            "name",
            re.IGNORECASE,
            r"\b(?!(?:bhai|bhaiya|didi|sir|madam|uncle|aunty|haan|han|nahi|please|theek|thik)\b)([a-z]{3,})\s+ji\b",
        ),
        (
            "name",
            re.IGNORECASE,
            r"(?:\bregards|\bthanks\s*(?:&|and)\s*regards|\bsincerely|\byours|\bfrom\s*:)\s*[,:\n-]*\s*("
            + _WORD
            + r"(?:\s+"
            + _WORD
            + r")?)\s*$",
        ),
        # An address: from its first typical word or house number to the end of that sentence.
        (
            "address",
            re.IGNORECASE,
            r"\b((?:flat|house|h\.?\s?no|plot|door|shop|room|block|apartment|apt|makaan|makan|ghar)\s*"
            r"(?:no|number|num)?\.?\s*[:#-]?\s*[a-z]?-?\d[^.!?\n।]*)",
        ),
        (
            "address",
            re.IGNORECASE,
            r"\b((?:[\w-]+[ ,]+){0,4}(?:street|road|nagar|colony|vihar|marg|gali|lane|enclave|"
            r"layout|chowk|society|apartments?|towers?|mohalla|puram|sector|phase)\b"
            r"(?:[ ,-]*(?:\d+\w*|[A-Z][\w-]+))*)",
        ),
        (
            "address",
            0,
            r"((?:"
            + _HINDI
            + r"\s+){0,2}(?:नगर|कॉलोनी|गली|मोहल्ला|मार्ग|सेक्टर|मकान|फ्लैट|रोड)(?:\s+(?:\d+|नंबर))*)",
        ),
        (
            "address",
            re.IGNORECASE,
            r"(?:\b(?:deliver(?:y)?\s+to|ship\s+to|(?:my|mera|new|naya)\s+(?:address|pata)\s*(?:is|hai|:|-)|"
            r"address\s*(?:is|:|-|(?=\d)))|(?:मेरा|नया|घर\s+का)\s+पता(?!\s+नहीं))\s*(?:है)?\s*[:-]?\s*"
            r"(?!\[)([^.!?\n।]{4,})",
        ),
        (
            "postcode",
            re.IGNORECASE,
            r"\b(?:pin\s*code|pincode|pin|zip)\s*[:-]?\s*(\d{3}\s?\d{3})\b",
        ),
    )
)
# Capitalised words that name no person or place, so they help and may stay.
_KNOWN_WORDS: Final = """
i i'm i've i'll i'd ok okay please thanks thank sir madam hello hi dear team the a an and but or
if so no not yes my your our their his her it this that what why when where how who we you they
google pay phonepe paytm bhim upi gpay amazon razorpay visa mastercard rupay amex american
express paypal cred mobikwik freecharge netbanking whatsapp gmail android iphone apple chrome
sms otp emi cod sbi hdfc icici axis kotak pnb idfc bob canara union bank indusind federal idbi
rbi npci neft imps rtgs monday tuesday wednesday thursday friday saturday sunday january
february march april may june july august september october november december diwali holi eid
christmas english hindi hinglish india indian rs inr rupees status paid captured verified
success failed refund payment order link card cash cheque kal aaj paise paisa bhai didi papa
mummy maa bhaiya uncle aunty don't can't won't already just have amount money account customer
someone nobody everyone first second third every last after before
"""
_KNOWN: Final = frozenset(_KNOWN_WORDS.split())
# "This is fraud", "I am blocking you", "main hi bharunga" (T-170). These stay, and the word beside
# them is still hidden: "this is fraud Sharma". Only words that are no name in India may stand
# here. Left out for that reason, among others: abhi, dukhi, kal, kar, khush, sach, sahi, wahi.
_PLAIN_WORDS: Final = """
fraud frauds fraudulent scam scams scammed scammer scammers cheat cheats cheated cheater cheaters
cheating theft stolen robbery robbed loot looted looting fake false illegal unauthorised
unauthorized unfair wrong incorrect unacceptable ridiculous disgusting harassment harassed spam
urgent emergency serious double duplicate twice charge charged debit debited deducted deduction
transaction payment refund order mistake error problem issue complaint complaining reporting
police unhappy upset worried disappointed frustrated annoyed helpless scared interested ready free
blocking cancelling canceling leaving refusing disputing requesting demanding stop please you me
galat galti dhokha dhoka farzi nakli jhooth jhoot jhuth jhootha jhoota jhutha chori chor thag thagi
pareshan naraz naraaz shikayat bhi hi yahi
karunga karungi dunga dungi doonga doongi bharunga bharungi
"""
_PLAIN: Final = frozenset(_PLAIN_WORDS.split())
_CAPITAL_AND_NO_NAME: Final = _KNOWN | _PLAIN
_NEVER_A_NAME: Final = _PLAIN | frozenset(_NO_NAME_WORDS.split("|"))
# "5th Oct". Without a number before it "Jan" may be a person.
_SHORT_MONTHS: Final = re.compile(
    r"jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec",
    re.IGNORECASE,
)
_DAY_BEFORE: Final = re.compile(r"\b\d{1,2}(?:st|nd|rd|th)?\s+$", re.IGNORECASE)
# At least one small letter after the first, so shouting ("TXN SUCCESS") is no name.
_CAPITALISED: Final = re.compile(
    r"(?<![\w\u0900-\u097F'\[])[A-Z][A-Za-z']*[a-z][A-Za-z']*(?:\s+[A-Z][A-Za-z']*[a-z][A-Za-z']*)*"
)
# "Suresh paid it": here the first word of a sentence is a person.
_ACTS: Final = re.compile(
    r"\s+(?:ne|paid|said|told|called|here|speaking|this\s+side)\b", re.IGNORECASE
)
_DIGIT_WORD: Final = (
    r"(?:zero|one|two|three|four|five|six|seven|eight|nine|double|triple|shunya|ek|do|teen|char|chaar|"
    r"paanch|panch|chhe|che|saat|aath|nau|शून्य|एक|दो|तीन|चार|पांच|पाँच|छह|छः|सात|आठ|नौ)"
)
# Anything here after hiding means that something personal may still stand in the text.
_STILL_PERSONAL: Final = (
    (
        "spelled_out_number",
        re.compile(rf"(?:{_DIGIT_WORD}[\s,-]+){{5,}}{_DIGIT_WORD}", re.IGNORECASE),
    ),
    ("sign_of_an_address", re.compile(r"@|\bdot\s+com\b", re.IGNORECASE)),
    ("long_number", re.compile(r"(?<![₹\d,.])\d{6,}")),
    (
        "names_an_identity_document",
        re.compile(
            r"\b(?:aadh?aar|passport|voter\s+id|driving\s+licen[cs]e|date\s+of\s+birth|dob)\b|आधार|पासपोर्ट",
            re.IGNORECASE,
        ),
    ),
    (
        "speaks_of_a_credential",
        re.compile(r"\[code\]|\b(?:otp|cvv|password|passcode)\s+(?:is|hai)\b", re.IGNORECASE),
    ),
)
_READABLE_SCRIPTS: Final = ("LATIN", "DEVANAGARI")
_AMOUNT: Final = re.compile(
    r"(?:₹|\brs\b\.?|\binr\b)\s*\d[\d,]*(?:\.\d{1,2})?|\d[\d,]*(?:\.\d{1,2})?\s*(?:₹|/-|rs\b|inr\b|rup)",
    re.IGNORECASE,
)
_PLACEHOLDER: Final = re.compile(r"\[[a-z ]+\]")


@dataclass(frozen=True, slots=True)
class PreparedText:
    """What may be sent, and how to find each of its places in the stored text again."""

    text: str
    # How many details of each kind were replaced. Never the details.
    removed: dict[str, int]
    original: str
    # (start in ``text``, end in ``text``, start in ``original``, end in ``original``) per piece.
    _pieces: tuple[tuple[int, int, int, int, bool], ...]

    def _place(self, position: int, *, end: bool) -> int:
        starts = [piece[0] for piece in self._pieces]
        index = max(0, bisect_right(starts, position - (1 if end else 0)) - 1)
        begin, _, original, original_end, replaced = self._pieces[index]
        if replaced:  # A place inside "[name]" means the whole name.
            return original_end if end else original
        return original + position - begin

    def restore(self, reading: MessageReading) -> MessageReading:
        """The same reading with places, words, amount and payment ID of the stored text."""
        claims = []
        for claim in reading.claims:
            start = self._place(claim.start, end=False)
            stop = self._place(claim.end, end=True)
            quote, money = self.original[start:stop], claim.kind is not ClaimKind.STOP_CONTACT
            ids = references_in(quote) or references_in(self.original)
            claims.append(
                CustomerClaim.model_validate(
                    {
                        **claim.model_dump(),
                        "start": start,
                        "quote": quote,
                        "amount_minor": named_amount(self.original, start, stop) if money else None,
                        "payment_reference": ids[0] if money and len(ids) == 1 else None,
                    }
                )
            )
        return validate_reading(self.original, reading.model_copy(update={"claims": tuple(claims)}))


def _introduced(text: str) -> list[tuple[int, int]]:
    """Who follows "I am" or "this is". Plain words stay, and every other word goes."""
    found: list[tuple[int, int]] = []
    for match in _MAYBE_WHO.finditer(text):
        for word in re.finditer(r"\S+", match[1]):
            if word[0].lower().strip(".'-") in _NEVER_A_NAME:
                continue
            start, end = match.start(1) + word.start(), match.start(1) + word.end()
            if found and text[found[-1][1] : start].isspace():
                start = found.pop()[0]  # First name and surname are one name.
            found.append((start, end))
    return found


def _capitalised_names(text: str) -> list[tuple[int, int]]:
    """Capitalised words inside a sentence. "Rahul Sharma" and "Kochi" go, "Google Pay" stays."""
    found: list[tuple[int, int]] = []
    for match in _CAPITALISED.finditer(text):
        before = text[: match.start()].rstrip(" \"'(")
        opens = not before or before[-1] in ".!?\n।:|"
        for index, word in enumerate(re.finditer(r"\S+", match.group())):
            following = [item.lower() for item in match.group().split()[index + 1 :]]
            if (
                opens
                and index == 0
                and not (
                    (following and following[0] not in _KNOWN)
                    or (not following and _ACTS.match(text, match.end()))
                )
            ):
                continue  # Any other word can open a sentence.
            if (
                _SHORT_MONTHS.fullmatch(word.group())
                and not (following and following[0] not in _KNOWN)
                and _DAY_BEFORE.search(text, 0, match.start() + word.start())
            ):
                continue  # "5th Oct", but not "5 Jan Mohammad".
            if word.group().lower() not in _CAPITAL_AND_NO_NAME:
                start, end = match.start() + word.start(), match.start() + word.end()
                if found and not text[found[-1][1] : start].strip():
                    start = found.pop()[0]  # First name and surname are one name.
                found.append((start, end))
    return found


def _merged(spans: Sequence[tuple[int, int, str]]) -> list[tuple[int, int, str]]:
    result: list[tuple[int, int, str]] = []
    for start, end, kind in sorted(spans, key=lambda item: (item[0], -item[1])):
        if result and start < result[-1][1]:
            first, last, name = result[-1]
            result[-1] = (first, max(last, end), name)
        else:
            result.append((start, end, kind))
    return result


def prepare_for_model(text: str) -> PreparedText:
    """Hide what a reader does not need, or refuse. ``text`` is the stored, cleaned text."""
    if redact_message(text).text != text:
        raise NotSafeToSendError("not_cleaned")
    if len(text) > MAXIMUM_TEXT_TO_SEND:
        raise NotSafeToSendError("too_long")
    if any(
        unicodedata.category(letter).startswith("L")
        and not unicodedata.name(letter, "").startswith(_READABLE_SCRIPTS)
        for letter in text
    ):
        raise NotSafeToSendError("script_not_checked")
    kept = [match.span() for match in _PLACEHOLDER.finditer(text)]
    amounts = [match.span() for match in _AMOUNT.finditer(text)]
    spans = [
        (*match.span(1), kind)
        for kind, pattern in _HIDDEN
        for match in pattern.finditer(text)
        # An amount of money is needed. It goes only as part of an address.
        if kind == "address" or not any(a < match.end(1) and match.start(1) < b for a, b in amounts)
    ]
    spans += [(*place, "name") for place in (*_introduced(text), *_capitalised_names(text))]
    spans = [span for span in spans if not any(a <= span[0] and span[1] <= b for a, b in kept)]
    pieces: list[tuple[int, int, int, int, bool]] = []
    parts: list[str] = []
    removed: Counter[str] = Counter()
    written = position = 0
    for start, end, kind in _merged(spans):
        for part, begin, stop, replaced in (
            (text[position:start], position, start, False),
            (f"[{kind}]", start, end, True),
        ):
            if part:
                parts.append(part)
                pieces.append((written, written + len(part), begin, stop, replaced))
                written += len(part)
        removed[kind] += 1
        position = end
    rest = text[position:]
    parts.append(rest)
    pieces.append((written, written + len(rest), position, len(text), False))
    prepared = "".join(parts)
    for reason, pattern in _STILL_PERSONAL:
        if pattern.search(prepared):
            raise NotSafeToSendError(reason)
    if not LETTER.search(_PLACEHOLDER.sub("", prepared)):
        raise NotSafeToSendError("nothing_left")
    return PreparedText(prepared, dict(sorted(removed.items())), text, tuple(pieces))


class PrivateReader:
    """Any outside reader, but it only ever sees the prepared text and the day.

    The product uses no reader without this. The evaluation of 2026 measured readers without it,
    so its scores do not cover what hiding a name costs.
    """

    def __init__(self, inner: MessageReader) -> None:
        self.name = inner.name
        self.version = f"{PRIVACY_VERSION}+{inner.version}"
        self._inner = inner

    async def read(self, request: ReadingRequest) -> MessageReading:
        prepared = prepare_for_model(request.text)
        day = request.sent_at.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        reading = await self._inner.read(
            replace(request, text=prepared.text, sent_at=day, facts=(), look_up=None, case_id=None)
        )
        return prepared.restore(validate_reading(prepared.text, reading))
