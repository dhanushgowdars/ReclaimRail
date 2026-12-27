"""Which day do these words name? English, Hindi and Hinglish, by written rules.

A model may say that the customer promises to pay and copy the words. It never gives the day: that
is worked out here, from the words and the time of the message in the shop's time zone. Words that
can mean two days, or no certain day, give no day, and a person looks.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from enum import StrEnum
from typing import Final
from zoneinfo import ZoneInfo

_LETTER: Final = r"\w\u0900-\u097F"


def _rule(body: str) -> re.Pattern[str]:
    # \b does not work inside Devanagari words. The names of days and months fill the braces.
    return re.compile(rf"(?<![{_LETTER}])(?:{body})(?![{_LETTER}])", re.IGNORECASE)


_WEEKDAYS: Final = (
    r"mon(?:day)?|somvaar|somwar|somvar|सोमवार",
    r"tue(?:s(?:day)?)?|mangalvaar|mangalwar|mangalvar|mangal|मंगलवार|मंगल",
    r"wed(?:nesday)?|budhvaar|budhwar|budhvar|बुधवार",
    r"thu(?:rs?(?:day)?)?|guruvaar|guruwar|guruvar|गुरुवार|गुरूवार",
    r"fri(?:day)?|shukravaar|shukrawar|shukravar|jumm?[ae]|शुक्रवार|जुम्मे|जुमे",
    r"sat(?:urday)?|shanivaar|shaniwar|shanivar|शनिवार",
    r"sun(?:day)?|ravivaar|raviwar|ravivar|itvaar|itwar|रविवार|इतवार",
)
_MONTHS: Final = (
    r"jan(?:uary)?|जनवरी",
    r"feb(?:ruary)?|फरवरी|फ़रवरी",
    r"mar(?:ch)?|मार्च",
    r"apr(?:il)?|अप्रैल",
    r"may|मई",
    r"june?|जून",
    r"july?|जुलाई",
    r"aug(?:ust)?|अगस्त",
    r"sept?(?:ember)?|सितंबर|सितम्बर",
    r"oct(?:ober)?|अक्टूबर|अक्तूबर",
    r"nov(?:ember)?|नवंबर|नवम्बर",
    r"dec(?:ember)?|दिसंबर|दिसम्बर",
)
_NUMBERS: Final = {
    **dict.fromkeys(("a", "one", "ek", "एक"), 1),
    **dict.fromkeys(("two", "do", "दो"), 2),
    **dict.fromkeys(("three", "teen", "तीन"), 3),
    **dict.fromkeys(("four", "char", "chaar", "चार"), 4),
    **dict.fromkeys(("five", "paanch", "panch", "पांच", "पाँच"), 5),
    **dict.fromkeys(("six", "che", "chhe", "छह"), 6),
    **dict.fromkeys(("seven", "saat", "सात"), 7),
    **dict.fromkeys(("eight", "aath", "आठ"), 8),
    **dict.fromkeys(("ten", "das", "दस"), 10),
}
_NUMBER: Final = rf"\d{{1,3}}|{'|'.join(_NUMBERS)}"
# Only before "tarikh", where nothing but a day of the month can stand.
_DAY_WORDS: Final = {
    **{name: number for name, number in _NUMBERS.items() if name not in {"a", "one"}},
    **dict.fromkeys(("pehli", "पहली", "pahli"), 1),
    **dict.fromkeys(("nau", "नौ"), 9),
    **dict.fromkeys(("gyarah", "ग्यारह"), 11),
    **dict.fromkeys(("barah", "बारह"), 12),
    **dict.fromkeys(("pandrah", "pandra", "पंद्रह", "पन्द्रह"), 15),
    **dict.fromkeys(("bees", "बीस"), 20),
    **dict.fromkeys(("pachees", "pachis", "पच्चीस"), 25),
    **dict.fromkeys(("tees", "तीस"), 30),
}
_DAY: Final = r"\d{1,2}"
_ORDINAL: Final = r"(?:st|nd|rd|th)"
_ANY_MONTH: Final = "|".join(_MONTHS)
_ANY_WEEKDAY: Final = "|".join(_WEEKDAYS)
_TARIKH: Final = r"tarikh|tareekh|tareek|tarik|तारीख|तारीख़"
_CLOCK: Final = (
    r"[ap]\.?m|o'?\s?clock|baje|बजे|in\s+the\s+(?:morning|afternoon|evening)|hrs|rs|rupees|%"
)
_DAYS: Final = r"(?:days?|din|dino|dinon|दिन|दिनों)"
_WEEKS: Final = r"(?:weeks?|hafte|hafta|हफ्ते|हफ़्ते|सप्ताह)"

# Words about a time that name no certain day. They are looked for first and use their words up.
# "Soon" and "later" are not here: they name no day at all, so there is nothing to wait for.
_NO_CERTAIN_DAY: Final = _rule(
    rf"(?:{_NUMBER})\s*(?:-|–|to|or|se|ya|से|या)\s*(?:{_NUMBER})\s*(?:{_DAYS}|{_WEEKS})"
    rf"|(?:after|before|baad|pehle)\s+(?:the\s+)?{_DAY}{_ORDINAL}(?:\s+(?:of\s+)?(?:{_ANY_MONTH}))?"
    # "By 5" can be the 5th or five o'clock.
    rf"|by\s+{_DAY}(?![\d/-]|[.:]\d|\s*(?:{_ORDINAL}|{_TARIKH}|{_ANY_MONTH}|{_CLOCK})(?!\w))"
    rf"|{_DAY}(?:\s?{_ORDINAL})?(?:\s?(?:{_TARIKH}))?\s(?:ke|के)\s(?:baad|pehle|बाद|पहले)"
    rf"|(?:after|before)\s+(?:{_ANY_WEEKDAY})"
    rf"|{_DAY}\s(?:aur|and|se|और|से)\s{_DAY}\s(?:ke|के)\s(?:beech|bich|बीच)"
    rf"|{_DAY}\s(?:se|से)\s(?:pehle|pahle|le|lekar|kabhi|पहले|लेकर|कभी)"
    rf"|(?:next|agle|agla|coming\s+week|अगले)\s+(?:{_ANY_WEEKDAY}|week|month|hafte|mahine|maheene|"
    r"हफ्ते|हफ़्ते|महीने)"
    r"|(?:this|is|इस)\s+(?:week|month|hafte|mahine|हफ्ते|महीने)|(?:month|mahine|महीने)[\s-]*(?:end|"
    r"ke\s+end|ke\s+ant|के\s+अंत)|end\s+of\s+(?:the\s+|this\s+)?month|week[\s-]?end|weekend"
    r"|(?:a\s+)?(?:few|couple\s+of|some|kuch|कुछ)\s+(?:days?|weeks?|din|दिन|हफ्ते)"
    r"|(?:do|teen|char)\s+(?:teen|char|paanch)\s+din"
    r"|(?:one|a|ek|\d)\s+(?:month|mahine|mahina)"
    r"|(?:salary|pay\s?day|tankhwah|tankha|वेतन|तनख्वाह)\s+(?:ke\s+baad|के\s+बाद|aate\s+hi|आते\s+ही)"
    r"|(?:after|when|once)\s+(?:i\s+get\s+)?(?:my\s+)?(?:the\s+)?(?:salary|pay\s?day)"
    r"|between\s+(?:the\s+)?\w+\s+(?:and|to)\s+(?:the\s+)?\w+"
    rf"|(?:{_ANY_WEEKDAY})\s*(?:-|–|to|or|se|ya|से|या)\s*(?:{_ANY_WEEKDAY})"
    rf"|(?:in|during|by|before|after)\s+(?:{_ANY_MONTH})(?!\s*\d)"
    rf"|(?:{_ANY_MONTH})\s+(?:me|mein|tak|में|तक)"
    # The calendar here knows no festivals.
    r"|diwali|deepavali|holi|eid|rakhi|raksha\s*bandhan|navratri|dussehra|onam|pongal|christmas|"
    r"दिवाली|दीवाली|होली|ईद|राखी|नवरात्रि|दशहरा"
)
_NEXT_MONTHS_DAY: Final = _rule(
    rf"(?:agle|अगले)\s+(?:mahine|maheene|month|महीने)\s+(?:ki|ke|की|के)\s+(?P<a>\d{{1,2}})"
    rf"(?:\s*(?:{_TARIKH}))?(?:\s+(?:ko|tak|को|तक))?"
    rf"|(?:on\s+)?(?:the\s+)?(?P<b>\d{{1,2}})\s*{_ORDINAL}\s+(?:of\s+)?next\s+month"
)
_LAST_DAY: Final = _rule(
    r"last\s+(?:day|date)\s+of\s+(?:the|this)\s+month|(?:mahine|महीने)\s+(?:ke|ki|के|की)\s+"
    r"(?:aakhri|akhri|aakhiri|akhiri|last|आखिरी|आख़िरी)\s+(?:din|tarikh|tareekh|दिन|तारीख)"
)
_IN_DAYS: Final = _rule(
    rf"(?:give\s+(?:me|us)|(?:muj?he|मुझे))\s+(?P<given>{_NUMBER})\s+(?P<given_unit>{_DAYS}|{_WEEKS})|"
    rf"(?:exactly\s+)?(?P<from>{_NUMBER})\s+(?P<from_unit>{_DAYS}|{_WEEKS})\s+from\s+(?:today|now)|"
    rf"(?:in|within|after)\s+(?P<before>{_NUMBER})\s+(?P<before_unit>{_DAYS}|{_WEEKS})(?:\s+time)?"
    rf"|(?:(?:aaj|आज)\s+(?:se|से)\s+)?(?P<later>{_NUMBER})\s+(?P<later_unit>{_DAYS}|{_WEEKS})\s*(?:baad|bad|me|mein|ke\s+baad|"
    r"ke\s+andar|later|from\s+now|बाद|में|के\s+बाद|के\s+अंदर)"
)
_DAY_AFTER: Final = _rule(
    r"(?:the\s+)?day\s+after\s+(?:tomorrow|tmrw?|tomo)|parso|parson|parsoo|परसों|परसो"
)
_TOMORROW: Final = _rule(r"tomorrow|tommorow|tomorow|tommorrow|tmrw?|tmw|tomo|2moro|kal|kl|कल")
_TODAY: Final = _rule(r"today|tonight|2day|aaj|aj|आज")
_WRITTEN: Final = _rule(
    r"(?P<y>\d{4})-(?P<m>\d{1,2})-(?P<d>\d{1,2})"
    r"|(?P<d2>\d{1,2})[/.-](?P<m2>\d{1,2})[/.-](?P<y2>\d{4}|\d{2})"
    r"|(?P<d3>\d{1,2})/(?P<m3>\d{1,2})"
)
_WITH_MONTH: Final = _rule(
    rf"(?P<day>{_DAY})\s*{_ORDINAL}?\s*(?:of\s+)?(?P<month>{_ANY_MONTH})(?:,?\s+(?P<year>20\d\d))?"
    rf"|(?P<month2>{_ANY_MONTH})\s+(?P<day2>{_DAY})\s*{_ORDINAL}?(?:,?\s+(?P<year2>20\d\d))?"
)
_DAY_OF_MONTH: Final = _rule(
    rf"(?P<a>{_DAY})\s*{_ORDINAL}|(?P<b>{_DAY}|{'|'.join(_DAY_WORDS)})\s*(?:{_TARIKH})"
    rf"|(?P<c>{_DAY})\s+(?:ko|को)|on\s+(?P<d>{_DAY})(?!\d|[.:]\d|\s*(?:{_CLOCK}|{_ANY_MONTH})(?!\w))"
)
# "May" and "mar" are words too, and "sat" or "sun" can be. A bare short form is not certain.
_WEEKDAY: Final = _rule(
    rf"(?:(?:on|by|this|is|इस)\s+)?(?P<name>{_ANY_WEEKDAY})(?:\s+(?:ko|tak|को|तक))?"
)
_NEGATED: Final = _rule(
    r"not|no|never|can't|cant|cannot|couldn't|won't|wont|don't|dont|didn't|unable|nahi+n?|nhi+|nai|mat|"
    r"na|नहीं|नही|मत|ना"
)
# "Failed on Monday", "kal try kiya tha": a day on which something happened.
_HAPPENED: Final = _rule(
    r"was|were|did|had|been|failed|tried|declined|ordered|placed|bought|got|went|came|sent|paid|said|"
    r"debited|deducted|yesterday|tha|thi|thay|hua|hui|gaya|gya|gayi|gyi|gaye|kiya|kia|kata|kate|"
    r"था|थी|थे|हुआ|हुई|गया|गई|गयी|गए|गये|किया|कटे|कटा"
)
# "If my salary comes on the 1st": the day depends on something. Nobody promised it.
_CONDITION: Final = _rule(r"if|unless|provided|agar|agr|yadi|jab\s+bhi|अगर|यदि|जब\s+भी")
# "Half on Monday": the purchase is not paid on that day.
_ONLY_A_PART: Final = _rule(
    r"half|part|partial|partly|instal?lments?|emi|aadha|adha|aadhi|aadhe|kist|kishton|आधा|आधी|आधे|किस्त|किस्तों"
)
# Said anywhere in the message, these take the certainty from every day in it.
_NOT_SURE: Final = _rule(
    r"around|about|approx(?:imately)?|roughly|or\s+so|maybe|may\s?be|perhaps|probably|hopefully|might|"
    r"not\s+sure|not\s+certain|can'?t\s+(?:say|promise)|cannot\s+(?:say|promise)|any\s?time|"
    r"shayad|lagbhag|kareeb|kabhi\s+bhi|kabhi|pakka\s+(?:nahi+n?|nhi+)|to\s+hi|jab|jaise\s+hi|"
    r"शायद|लगभग|करीब|कभी\s+भी|कभी|पक्का\s+नहीं|तो\s+ही|जब|जैसे\s+ही"
)
# Words in a promise that point at a day named elsewhere.
_POINTS_BACK: Final = _rule(
    r"then|that\s+(?:very\s+)?(?:day|date)|same\s+(?:day|date)|(?:on|by)\s+that|tab|tabhi|tbhi|tb|"
    r"(?:us|usi|ussi)\s+(?:din|date|tarikh)|तब|तभी|(?:उस|उसी)\s+(?:दिन|तारीख)"
)
_CLAUSE_END: Final = re.compile(r"[!?;\n।|]+|,(?!\d)|(?<!\d)[.]|[.](?=\s|$)")


class DateProblem(StrEnum):
    # No word about a day at all.
    NO_DAY = "no_day_named"
    # "Next week", "after the 5th", "in 2 or 3 days".
    NOT_CERTAIN = "no_certain_day"
    # Two days that differ.
    SEVERAL_DAYS = "several_days_named"
    IMPOSSIBLE = "no_such_day"


@dataclass(frozen=True, slots=True)
class NamedDay:
    day: date | None
    problem: DateProblem | None = None

    def __post_init__(self) -> None:
        if (self.day is None) == (self.problem is None):
            raise ValueError("Either one day or the reason why there is none")


@dataclass(frozen=True, slots=True)
class _Mention:
    start: int
    # Where its words end.
    end: int
    # None: these words are about a time, but name no certain day.
    day: date | None
    problem: DateProblem | None = None


def _number(text: str) -> int | None:
    """None: letters that only look like one of our words, such as an "i" without its dot."""
    word = text.casefold()
    return _NUMBERS.get(word) or _DAY_WORDS.get(word) or (int(word) if word.isdecimal() else None)


def _index(names: tuple[str, ...], text: str) -> int:
    return next(
        number for number, name in enumerate(names) if re.fullmatch(name, text, re.IGNORECASE)
    )


def _on(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _next_day_of_month(day: int, today: date) -> date | None:
    """The 5th, said on the 3rd, is in this month, and said on the 20th in the next one."""
    if day == today.day:
        return None  # Today, or a month from now.
    year, month = today.year, today.month
    if day < today.day:
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return _on(year, month, day)


def _written(match: re.Match[str], today: date) -> _Mention:
    part = match.groupdict()
    if part["y"]:
        found = _on(int(part["y"]), int(part["m"]), int(part["d"]))
    else:
        first, second = int(part["d2"] or part["d3"]), int(part["m2"] or part["m3"])
        if first != second and first <= 12 and second <= 12:
            # 5/1 is the 5th of January here and the 1st of May elsewhere.
            return _Mention(match.start(), match.end(), None, DateProblem.NOT_CERTAIN)
        month, day = (second, first) if second <= 12 else (first, second)
        if part["y2"] is None:
            return _without_year(match, month, day, today)
        year = int(part["y2"])
        found = _on(year + 2000 if year < 100 else year, month, day)
    return _Mention(match.start(), match.end(), found, None if found else DateProblem.IMPOSSIBLE)


def _without_year(match: re.Match[str], month: int, day: int, today: date) -> _Mention:
    found = _on(today.year, month, day)
    if found is not None and found < today:
        # Said in December, "5 January" is the next one. Said on the 7th, "5 January" is over.
        later = _on(today.year + 1, month, day)
        found = later if later is not None and (today - found).days > 180 else found
    return _Mention(match.start(), match.end(), found, None if found else DateProblem.IMPOSSIBLE)


def _find(text: str, today: date) -> Iterator[_Mention]:
    """Every mention of a day. Each rule uses its words up, so none is read twice."""
    left = text

    def matches(rule: re.Pattern[str]) -> Iterator[re.Match[str]]:
        nonlocal left
        while match := rule.search(left):
            left = (
                left[: match.start()] + "\x00" * (match.end() - match.start()) + left[match.end() :]
            )
            yield match

    for match in matches(_NEXT_MONTHS_DAY):
        first = (today.replace(day=1) + timedelta(days=32)).replace(day=1)
        found = _on(first.year, first.month, int(match["a"] or match["b"]))
        yield _Mention(match.start(), match.end(), found, None if found else DateProblem.IMPOSSIBLE)
    for match in matches(_LAST_DAY):
        after = (today.replace(day=1) + timedelta(days=32)).replace(day=1)
        yield _Mention(match.start(), match.end(), after - timedelta(days=1))
    for match in matches(_NO_CERTAIN_DAY):
        yield _Mention(match.start(), match.end(), None, DateProblem.NOT_CERTAIN)
    for match in matches(_WRITTEN):
        yield _written(match, today)
    for match in matches(_WITH_MONTH):
        part = match.groupdict()
        month = _index(_MONTHS, part["month"] or part["month2"]) + 1
        day, year = int(part["day"] or part["day2"]), part["year"] or part["year2"]
        if year is None:
            yield _without_year(match, month, day, today)
        else:
            found = _on(int(year), month, day)
            yield _Mention(
                match.start(), match.end(), found, None if found else DateProblem.IMPOSSIBLE
            )
    for match in matches(_IN_DAYS):
        part = match.groupdict()
        way = next(name for name in ("given", "from", "before", "later") if part[name])
        unit = part[f"{way}_unit"]
        each = 7 if re.fullmatch(_WEEKS, unit, re.IGNORECASE) else 1
        count = _number(part[way])
        yield (
            _Mention(match.start(), match.end(), today + timedelta(days=count * each))
            if count is not None
            else _Mention(match.start(), match.end(), None, DateProblem.NOT_CERTAIN)
        )
    for match in matches(_DAY_AFTER):
        yield _Mention(match.start(), match.end(), today + timedelta(days=2))
    # "Kal" is also yesterday. In a promise it can only be tomorrow.
    for match in matches(_TOMORROW):
        yield _Mention(match.start(), match.end(), today + timedelta(days=1))
    for match in matches(_TODAY):
        yield _Mention(match.start(), match.end(), today)
    for match in matches(_DAY_OF_MONTH):
        number = _number(next(item for item in match.groups() if item is not None))
        if number is None:
            yield _Mention(match.start(), match.end(), None, DateProblem.NOT_CERTAIN)
            continue
        found = _next_day_of_month(number, today)
        problem = DateProblem.NOT_CERTAIN if number == today.day else DateProblem.IMPOSSIBLE
        yield _Mention(match.start(), match.end(), found, None if found else problem)
    for match in matches(_WEEKDAY):
        name = match["name"]
        if match[0] == name and name.casefold() in {"sat", "sun"}:
            continue  # The sun, and "sun" is "listen" in Hindi.
        if match[0] == name and name.casefold() in {"mon", "wed"}:
            yield _Mention(match.start(), match.end(), None, DateProblem.NOT_CERTAIN)
            continue
        ahead = (_index(_WEEKDAYS, name) - today.weekday()) % 7
        # Said on a Friday, "Friday" is today or in a week.
        yield (
            _Mention(match.start(), match.end(), today + timedelta(days=ahead))
            if ahead
            else _Mention(match.start(), match.end(), None, DateProblem.NOT_CERTAIN)
        )


# "After the 15th", "5 or 6 January", "Friday or later": the day beside these words is not the day.
_OPEN_BEFORE: Final = re.compile(
    r"(?:\b(?:after|from|post|past|before|since)\s(?:the\s)?|"
    r"(?<!\d)\d{1,2}(?:st|nd|rd|th)?\s?(?:-|–|/|,|&|\bto\b|\bor\b|\band\b|\bya\b|\bse\b|\baur\b|या|से|और)\s?"
    r"(?:the\s)?)$",
    re.IGNORECASE,
)
_OPEN_AFTER: Final = re.compile(
    r"\s?(?:(?:ko|को)\s)?(?:(?:ke|k|के|se|से)\s)?(?:baad|bad|pehle|pahle|बाद|पहले|onwards?|(?:or|ya|या)\s"
    r"(?:later|after|before|baad|uske|बाद|उसके))(?!\w)|\s(?:se|से)\s(?:\d|le|lekar|kabhi|लेकर|कभी|pehle|पहले)",
    re.IGNORECASE,
)


def _mentions(text: str, today: date) -> Iterator[_Mention]:
    for item in _find(text, today):
        open_end = _OPEN_BEFORE.search(text[max(0, item.start - 20) : item.start]) or (
            _OPEN_AFTER.match(text, item.end)
        )
        yield (
            replace(item, day=None, problem=DateProblem.NOT_CERTAIN)
            if item.day is not None and open_end
            else item
        )


def _single_spaces(text: str, *positions: int) -> tuple[str, tuple[int, ...]]:
    """Each gap becomes one character, and the positions move with it.

    The rules allow gaps in many places. In a long run of empty lines they would try every way to
    share it out, and one message could keep a worker busy for a minute.
    """
    parts, moved, last = [], list(positions), 0
    for gap in re.finditer(r"\s+", text):
        parts += [text[last : gap.start()], "\n" if "\n" in gap[0] else " "]
        last = gap.end()
        for index, position in enumerate(positions):
            if position > gap.start():
                moved[index] -= min(position, gap.end()) - gap.start() - 1
    return "".join([*parts, text[last:]]), tuple(moved)


def _one_day(mentions: list[_Mention]) -> NamedDay:
    if not mentions:
        return NamedDay(None, DateProblem.NO_DAY)
    for mention in mentions:
        if mention.problem is not None:
            return NamedDay(None, mention.problem)
    days = {mention.day for mention in mentions}
    return NamedDay(days.pop()) if len(days) == 1 else NamedDay(None, DateProblem.SEVERAL_DAYS)


def _clause(text: str, position: int) -> str:
    start = 0
    for end in _CLAUSE_END.finditer(text):
        if end.start() >= position:
            return text[start : end.start()]
        start = end.end()
    return text[start:]


def local_day(moment: datetime, timezone: str) -> date:
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError("The time must be timezone-aware")
    return moment.astimezone(ZoneInfo(timezone)).date()


def named_day(text: str, *, start: int, end: int, sent_at: datetime, timezone: str) -> NamedDay:
    """The day the promise names: in its own words, or where these words point to.

    ``start`` and ``end`` are the copied words of the promise. Another day that may still come and
    is not ruled out makes the answer uncertain: people correct themselves, and a day can belong to
    something else. A condition anywhere does the same.
    """
    today = local_day(sent_at, timezone)
    text, (start, end) = _single_spaces(text, start, end)
    ahead = [
        mention
        for mention in _mentions(text, today)
        if mention.day is None or mention.day >= today or start <= mention.start < end
    ]
    # The copied words can leave out the "not" before them or the "only half" behind them.
    said = f"{_clause(text, start)} {text[start:end]} {_clause(text, max(start, end - 1))}"
    if ahead and (any(rule.search(text) for rule in (_CONDITION, _NOT_SURE, _ONLY_A_PART))):
        return NamedDay(None, DateProblem.NOT_CERTAIN)
    own = [mention for mention in ahead if start <= mention.start < end]
    if own and _NEGATED.search(said):
        return NamedDay(None, DateProblem.NOT_CERTAIN)
    others = [
        mention
        for mention in ahead
        if mention not in own
        and not _NEGATED.search(around := _clause(text, mention.start))
        and not _HAPPENED.search(around)
    ]
    if not own and not others:
        return NamedDay(None, DateProblem.NO_DAY)
    if own:
        return _one_day([*own, *others])
    beside = _clause(text, start)
    if _POINTS_BACK.search(text[start:end]) or any(
        _clause(text, mention.start) == beside for mention in others
    ):
        return _one_day(others)
    # A day is named, but nothing says that it is the day for paying.
    return NamedDay(None, DateProblem.NOT_CERTAIN)
