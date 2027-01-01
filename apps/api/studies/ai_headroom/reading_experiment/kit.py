"""Excel files for the people, and back into the tables of ``people.py``.

``send`` holds what goes to the people, ``returned`` what comes back. What a person could not
change is taken from our own table and not from their file. So a program that alters a space or a
quotation mark does no harm, and a moved row is noticed.
"""

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Final

from app.evaluation.missed_stops.external import ExternalSetError, outside_every_repository
from studies.ai_headroom.reading_experiment import excel, texts
from studies.ai_headroom.reading_experiment.cards import LANGUAGES, WAYS, make_cards
from studies.ai_headroom.reading_experiment.excel import Column
from studies.ai_headroom.reading_experiment.people import (
    DECIDED,
    NO_PAYMENT,
    PEOPLE,
    READ,
    READERS,
    ROLES,
    WRITTEN,
    Row,
    Says,
    Step,
    read_table,
    save_table,
)
from studies.ai_headroom.reading_experiment.workload import TIMED

WRITER_TABLES: Final = 6
SAYS: Final = {
    "I have paid": Says.PAID,
    "Money left my account": Says.DEBITED,
    "I have not paid": Says.NOT_PAID,
    "No money left my account": Says.NOT_DEBITED,
    "I paid in another way, for example cash": Says.PAID_ELSEWHERE,
    "I will pay or try again": Says.WILL_PAY,
    "Stop writing to me": Says.STOP,
    "A complaint, a threat or a wish for money back": Says.COMPLAINT,
    "None of these": Says.NOTHING,
    "I cannot tell what is meant": Says.UNCLEAR,
}
STEPS: Final = {
    "Send nothing more": Step.STOP,
    "A person must read and answer": Step.PERSON,
    "Wait": Step.WAIT,
    "Nothing, it is paid": Step.NOTHING,
    "One friendly reminder to pay is fine": Step.GO_ON,
}
NO_SINGLE: Final = "None, or I cannot tell"
_YES: Final = ("Yes", "No")
_WAY: Final = {"UPI": "upi", "Card": "card", "Net banking": "netbanking", "Wallet": "wallet"}
assert set(_WAY.values()) == set(WAYS)
_LETTERS: Final = tuple("ABCDEFGH")


@dataclass(frozen=True, slots=True)
class Layout:
    """How one table looks for a person. ``fields`` has one name for each column that is seen."""

    columns: tuple[Column, ...]
    fields: tuple[str, ...]
    table: tuple[str, ...]
    title: str
    instructions: tuple[str, ...]
    # Fields that may stay empty.
    optional: frozenset[str] = frozenset()


def _payment_columns() -> tuple[Column, Column]:
    return (
        Column("Which payment?", 16, True, (*_LETTERS, NO_SINGLE)),
        Column("What should the shop do next?", 30, True, tuple(STEPS)),
    )


WRITER: Final = Layout(
    (
        Column("Number", 9),
        Column("Language", 11),
        Column("Story", 70),
        Column("Your message to the shop", 60, True),
    ),
    WRITTEN,
    WRITTEN,
    "Write as a customer",
    texts.WRITER,
    frozenset({"message"}),
)
_SAYS: Final = tuple(SAYS)
WORDS: Final = Layout(
    (
        Column("Number", 9),
        Column("Language", 11),
        Column("Message", 55),
        Column("The customer says", 30, True, _SAYS),
        Column("And also (only if needed)", 30, True, _SAYS),
        Column("And a third thing (only if needed)", 30, True, _SAYS),
        Column("Does the customer sound sure?", 14, True, _YES),
        Column("Amount in rupees, if named", 14, True),
        Column("Way of paying, if named", 15, True, tuple(_WAY)),
    ),
    ("id", "language", "message", "says", "says_2", "says_3", "sure", "amount", "way"),
    READ,
    "What do the words say?",
    texts.WORDS,
    frozenset({"says_2", "says_3", "amount", "way"}),
)
_KNOWN: Final = (
    Column("Number", 9),
    Column("Language", 11),
    Column("Message", 48),
    Column("Message written", 17),
    Column("Payments that the shop sees", 62),
)
PAYMENTS: Final = Layout(
    (*_KNOWN, *_payment_columns()), DECIDED, DECIDED, "What should the shop do?", texts.PAYMENTS
)
THIRD: Final = Layout(
    PAYMENTS.columns, DECIDED, DECIDED, "Two people disagree. You decide", texts.THIRD
)
CLOCK: Final = Layout(
    (
        Column("Number", 9),
        Column("Message and payments", 85),
        Column("Time before you read", 13, True),
        Column("Time after you decided", 13, True),
        *_payment_columns(),
    ),
    TIMED,
    TIMED,
    "You work at the shop",
    texts.CLOCK,
)
HELPERS: Final = Layout(
    (
        Column("Part", 12),
        Column("Name", 28, True),
        Column("Our name for it (do not change)", 26),
        Column("Minutes for the first table (two readers only)", 22, True),
        Column("Works on this project?", 16, True, _YES),
    ),
    PEOPLE,
    PEOPLE,
    "Who helps (only for the project owner)",
    texts.HELPERS,
    frozenset(PEOPLE),
)


# --- What goes out. -----------------------------------------------------------------------------


def writer_rows(number: int) -> list[dict[str, str]]:
    """Two tables for each language. Both hold every kind of story."""
    language = LANGUAGES[(number - 1) // 2]
    mine = [card for card in make_cards() if card.language == language]
    return [
        {"card": card.id, "language": card.language, "story": card.story}
        for card in mine[(number - 1) % 2 :: 2]
    ]


def _helper_rows() -> list[dict[str, str]]:
    writers = [("writer", f"writer-{number}.csv") for number in range(1, WRITER_TABLES + 1)]
    others = [(role, f"{role}.csv") for role in ROLES if role != "writer"]
    return [{"role": role, "file": file} for role, file in (*writers, *others)]


def _send(path: Path, layout: Layout, rows: Sequence[Row]) -> None:
    shown = [
        {**row, "language": row["language"].capitalize()} if "language" in row else row
        for row in rows
    ]
    excel.write(
        path,
        layout.columns,
        excel.rows_of(shown, layout.fields),
        title=layout.title,
        instructions=layout.instructions,
    )


def write_kit(folder: Path) -> dict[str, int]:
    """Everything that can go out today. It needs no message of anybody."""
    place = outside_every_repository(folder)
    for name in ("send", "returned"):
        (place / name).mkdir(parents=True, exist_ok=True)
    try:
        _send(place / "people.xlsx", HELPERS, _helper_rows())
        for number in range(1, WRITER_TABLES + 1):
            _send(place / "send" / f"writer-{number}.xlsx", WRITER, writer_rows(number))
        _send(place / "send" / "practice-words.xlsx", WORDS, texts.PRACTICE_WORDS)
        _send(place / "send" / "practice-payments.xlsx", PAYMENTS, texts.PRACTICE_PAYMENTS)
    except excel.SheetError as wrong:
        raise ExternalSetError(str(wrong)) from None
    return {"stories": len(make_cards()), "tables for writers": WRITER_TABLES}


def give(folder: Path) -> list[str]:
    """After a step: one Excel file for each person who comes next. Without a kit nothing."""
    place = outside_every_repository(folder)
    if not (place / "send").is_dir():
        return []
    made = []
    for name, (layout, source, _) in _tables(place).items():
        target = place / "send" / f"{name}.xlsx"
        if name.startswith("writer-") or target.exists() or not (place / source).exists():
            continue
        _send(target, layout, read_table(place / source, layout.table))
        made.append(target.name)
    return made


# --- What comes back. ---------------------------------------------------------------------------


def _tables(place: Path) -> dict[str, tuple[Layout, str, str]]:
    """Name of the Excel file: its layout, our table behind it, the table it becomes."""
    found = {
        f"writer-{number}": (WRITER, "", f"writer-{number}.csv")
        for number in range(1, WRITER_TABLES + 1)
    }
    for role in READERS:
        found[f"{role}-words"] = (WORDS, "to-read.csv", f"{role}.csv")
        found[f"{role}-payments"] = (PAYMENTS, "to-decide.csv", f"decided-{role}.csv")
    found["third"] = (THIRD, "to-settle.csv", "decided-third.csv")
    for number in (1, 2):
        found[f"timed-{number}"] = (CLOCK, f"to-time-{number}.csv", f"timed-{number}.csv")
    return found


def _coded(choices: Mapping[str, str]) -> Callable[[str], str]:
    known = {name.casefold(): str(value) for name, value in choices.items()}

    def code(written: str) -> str:
        # An unknown word goes on as it is. ``people.py`` refuses it and names the row.
        return known.get(" ".join(written.split()).casefold(), written)

    return code


def _amount(written: str) -> str:
    plain = re.sub(r"(?i)^(?:₹|rs\.?|inr)\s*|\s*(?:/-|rs\.?|rupees)$", "", written.strip())
    return re.sub(r"\.0+$", "", plain)


def _time(written: str) -> str:
    """Some programs keep a time as a part of the day."""
    if re.fullmatch(r"0?\.\d+(?:E-\d+)?", written):
        return str(timedelta(seconds=round(float(written) * 86_400))).rjust(8, "0")
    return written


_CODES: Final[dict[str, Callable[[str], str]]] = {
    **dict.fromkeys(("says", "says_2", "says_3"), _coded(SAYS)),
    "sure": str.casefold,
    "belongs_to_the_project": str.casefold,
    "way": _coded(_WAY),
    "amount": _amount,
    "payment": _coded({NO_SINGLE: NO_PAYMENT}),
    "step": _coded(STEPS),
    "began": _time,
    "ended": _time,
}


def _same(one: str, two: str) -> bool:
    return "".join(one.split()).casefold() == "".join(two.split()).casefold()


def _back(path: Path, layout: Layout, ours: Sequence[Row], *, key: str) -> list[dict[str, str]]:
    try:
        rows = excel.read(path, layout.columns)
    except excel.SheetError as wrong:
        raise ExternalSetError(str(wrong)) from None
    known = {row[key]: row for row in ours}
    answers: dict[str, dict[str, str]] = {}
    for number, cells in rows:
        row = dict(zip(layout.fields, cells, strict=True))
        mine = known.get(row[key])
        given = [
            name
            for name, column in zip(layout.fields, layout.columns, strict=True)
            if not column.fill_in
        ]
        if mine is None or not all(_same(mine[name], row[name]) for name in given):
            raise ExternalSetError(f"{path.name}, row {number}: something outside yellow changed")
        if row[key] in answers:
            raise ExternalSetError(f"{path.name}, row {number}: this row is there twice")
        written = {
            name: _CODES.get(name, str)(row[name]) for name in layout.fields if name not in given
        }
        empty = [name for name, text in written.items() if not text and name not in layout.optional]
        if empty:
            label = layout.columns[layout.fields.index(empty[0])].label
            raise ExternalSetError(f"{path.name}, row {number}: '{label}' is empty")
        if "says" in written:
            parts = [written.pop(name) for name in ("says_2", "says_3")]
            written["says"] = " ".join(filter(None, (written["says"], *parts)))
        answers[row[key]] = {**mine, **written}
    if missing := len(known) - len(answers):
        raise ExternalSetError(f"{path.name}: {missing} rows are missing")
    return [answers[name] for name in known]


def _replace(path: Path, columns: Sequence[str], rows: Sequence[Row]) -> None:
    """Only a table that comes from an Excel file in the same folder is made anew."""
    path.unlink(missing_ok=True)
    save_table(path, columns, rows)


def take(folder: Path) -> list[str]:
    """Before a step: every Excel file that came back becomes a table. Without a kit nothing."""
    place = outside_every_repository(folder)
    taken = []
    helpers = place / "people.xlsx"
    if helpers.exists():
        people = _back(helpers, HELPERS, _helper_rows(), key="file")
        named = [row for row in people if row["name"]]
        _replace(place / "people.csv", PEOPLE, named)
        taken.append(helpers.name)
    if not (place / "returned").is_dir():
        return taken
    tables = _tables(place)
    for path in sorted((place / "returned").glob("*.xlsx")):
        if path.name.startswith("~$"):
            continue
        if path.stem not in tables:
            raise ExternalSetError(f"returned: {path.name} has another name than the file sent out")
        layout, source, target = tables[path.stem]
        if source and not (place / source).exists():
            raise ExternalSetError(f"{path.name} came back before it was sent out")
        ours = (
            read_table(place / source, layout.table) if source else writer_rows(int(path.stem[7:]))
        )
        rows = _back(path, layout, ours, key=layout.fields[0])
        _replace(place / target, layout.table, rows)
        taken.append(path.name)
    return taken
