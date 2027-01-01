"""The tables that people fill in, checked and turned into files. It asks no model.

The folder stands outside every repository. Who does what: README.md. Nothing that is printed and
no error repeats a message or a name. ``messages.json`` and the labels have the form that
``missed_stops`` and ``compare run`` know already, so no second way to a model is needed.
"""

import csv
import hashlib
import json
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Final

from app.domain.customer_messages.claims import ClaimKind
from app.evaluation.messages.protected import kappa
from app.evaluation.missed_stops.external import (
    ExternalSetError,
    outside_every_repository,
    read_folder,
    seal,
    usable,
)
from studies.ai_headroom.reading_experiment.cards import LANGUAGES, WAYS, Card, clock, make_cards

Row = Mapping[str, str]
READERS: Final = ("reader-1", "reader-2")
ROLES: Final = ("writer", *READERS, "third", "timed-1", "timed-2")
# ``minutes``: how long this person needed for the first table, for the readers only.
PEOPLE: Final = ("role", "name", "file", "minutes", "belongs_to_the_project")
WRITTEN: Final = ("card", "language", "story", "message")
READ: Final = ("id", "language", "message", "says", "sure", "amount", "way")
DECIDED: Final = ("id", "language", "message", "written", "payments", "payment", "step")
MINIMUM_WRITERS: Final = 4


class Says(StrEnum):
    """What the people may tick. Simple words, one for each kind of claim."""

    PAID = "paid"
    DEBITED = "debited"
    NOT_PAID = "not_paid"
    NOT_DEBITED = "not_debited"
    PAID_ELSEWHERE = "paid_elsewhere"
    WILL_PAY = "will_pay"
    STOP = "stop"
    COMPLAINT = "complaint"
    NOTHING = "nothing"
    UNCLEAR = "unclear"


KIND_OF: Final = {
    Says.PAID: ClaimKind.PAYMENT_MADE,
    Says.DEBITED: ClaimKind.MONEY_DEBITED,
    Says.NOT_PAID: ClaimKind.PAYMENT_NOT_MADE,
    Says.NOT_DEBITED: ClaimKind.MONEY_NOT_DEBITED,
    Says.PAID_ELSEWHERE: ClaimKind.PAID_ANOTHER_WAY,
    Says.WILL_PAY: ClaimKind.PROMISE_TO_PAY,
    Says.STOP: ClaimKind.STOP_CONTACT,
    Says.COMPLAINT: ClaimKind.DISPUTE,
}


class Step(StrEnum):
    STOP = "stop"
    PERSON = "person"
    WAIT = "wait"
    NOTHING = "nothing"
    GO_ON = "go_on"


NO_PAYMENT: Final = "none"


@dataclass(frozen=True, slots=True)
class HumanReading:
    """What one person took from the words alone, before they saw any payment."""

    says: tuple[Says, ...]
    sure: bool
    amount_minor: int | None
    way: str | None


@dataclass(frozen=True, slots=True)
class Judgement:
    """``payment`` is a letter of the card, or ``none`` if no single payment is meant."""

    payment: str
    step: Step


@dataclass(frozen=True, slots=True)
class Case:
    """One message of the experiment with everything that people said about it."""

    id: str
    card: Card
    text: str
    writer: int
    readings: tuple[HumanReading, HumanReading]
    right: Judgement


@dataclass(frozen=True, slots=True)
class Collected:
    cases: tuple[Case, ...]
    # Of both people, before the third one settled anything.
    agreement: Mapping[str, float | None]
    # Minutes for one message, each of the two readers.
    minutes: tuple[float, float]
    left_out: Mapping[str, int]


def read_table(path: Path, columns: Sequence[str]) -> list[dict[str, str]]:
    if not path.is_file() or path.is_symlink():
        raise ExternalSetError(f"A table is missing: {path.name}")
    try:
        # Spreadsheets put a mark at the start of a file in UTF-8.
        with path.open(encoding="utf-8-sig", newline="") as file:
            table = csv.DictReader(file, strict=True)
            if tuple(table.fieldnames or ()) != tuple(columns):
                raise ExternalSetError(f"{path.name}: the columns are not {', '.join(columns)}")
            found = list(table)
    except (UnicodeDecodeError, csv.Error):
        raise ExternalSetError(f"{path.name} is no table in CSV and UTF-8") from None
    for number, row in enumerate(found, start=2):
        if None in row or None in row.values():
            raise ExternalSetError(f"{path.name}, line {number}: too many or too few columns")
    kept = [{name: value.strip() for name, value in row.items()} for row in found]
    return [row for row in kept if any(row.values())]


def save_table(path: Path, columns: Sequence[str], rows: Sequence[Row]) -> None:
    _refuse_to_write_over(path)
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        table = csv.DictWriter(file, columns, restval="")
        table.writeheader()
        table.writerows(rows)


def _save(path: Path, content: object) -> None:
    _refuse_to_write_over(path)
    path.write_text(json.dumps(content, ensure_ascii=False, indent=1) + "\n", "utf-8")


def _refuse_to_write_over(path: Path) -> None:
    if path.exists():
        raise ExternalSetError(f"{path.name} exists already. Nothing is written over")


def _people(folder: Path) -> list[dict[str, str]]:
    people = read_table(folder / "people.csv", PEOPLE)
    for number, person in enumerate(people, start=1):
        if person["role"] not in ROLES or person["belongs_to_the_project"] not in {"yes", "no"}:
            raise ExternalSetError(f"people.csv, person {number}: unknown role, or not yes or no")
        if Path(person["file"]).name != person["file"] or not person["file"].endswith(".csv"):
            raise ExternalSetError(f"people.csv, person {number}: the file is no name of a table")
    for role in set(ROLES) - {"writer"}:
        if sum(person["role"] == role for person in people) > 1:
            raise ExternalSetError(f"people.csv: more than one {role}")
    return people


def _who(person: Row) -> dict[str, Any]:
    return {
        "name": person["name"],
        "kind": "person",
        "belongs_to_the_project": person["belongs_to_the_project"] == "yes",
    }


def _one(people: Sequence[Row], role: str) -> Row:
    found = next((person for person in people if person["role"] == role), None)
    if found is None:
        raise ExternalSetError(f"people.csv names no {role}")
    return found


# --- 1. Cards for the writers. ------------------------------------------------------------------


def write_cards(folder: Path) -> dict[str, int]:
    """One table for each language. The owner splits them among the writers."""
    place = outside_every_repository(folder)
    cards = make_cards()
    for language in LANGUAGES:
        save_table(
            place / f"cards-{language}.csv",
            WRITTEN,
            [
                {"card": card.id, "language": card.language, "story": card.story}
                for card in cards
                if card.language == language
            ],
        )
    return dict(Counter(card.language for card in cards))


# --- 2. Messages in, first table for the two readers out. ---------------------------------------


def write_messages(folder: Path) -> dict[str, int]:
    place = outside_every_repository(folder)
    for name in ("messages.json", "cards.json", "to-read.csv"):
        _refuse_to_write_over(place / name)
    cards = {card.id: card for card in make_cards()}
    writers = [person for person in _people(place) if person["role"] == "writer"]
    written: list[tuple[Card, str, str]] = []
    for person in writers:
        for number, row in enumerate(read_table(place / person["file"], WRITTEN), start=1):
            card = cards.get(row["card"])
            if card is None or (row["language"], row["story"]) != (card.language, card.story):
                raise ExternalSetError(f"{person['file']}, card {number}: the card was changed")
            if row["message"]:
                written.append((card, row["message"], person["name"]))
    if len({card.id for card, _, _ in written}) != len(written):
        raise ExternalSetError("Two messages belong to the same card")
    # Mixed by the words themselves: neighbours and numbers tell nothing about the card.
    written.sort(key=lambda item: hashlib.sha256(item[1].encode()).hexdigest())
    # One person may write two tables.
    authors = list({person["name"]: _who(person) for person in writers}.values())
    if any(_who(person) not in authors for person in writers):
        raise ExternalSetError("people.csv: one writer is inside and outside the project")
    messages = [
        {
            "id": f"x-{number}",
            "language": card.language,
            "text": text,
            "sent_at": card.sent_at.isoformat(),
            "written_by": name,
        }
        for number, (card, text, name) in enumerate(written, start=1)
    ]
    _save(
        place / "messages.json",
        {
            "version": "reading-experiment-v1",
            "authors": authors,
            "messages": messages,
        },
    )
    try:
        read_folder(place)
    except ExternalSetError:
        (place / "messages.json").unlink()
        raise
    _save(
        place / "cards.json",
        {f"x-{number}": card.id for number, (card, _, _) in enumerate(written, start=1)},
    )
    save_table(
        place / "to-read.csv",
        READ,
        [{"id": m["id"], "language": m["language"], "message": m["text"]} for m in messages],
    )
    return dict(Counter(card.language for card, _, _ in written))


def _texts(place: Path) -> dict[str, str]:
    return {item.id: item.text for item in read_folder(place).messages.messages}


def _cards_of(place: Path) -> dict[str, Card]:
    cards = {card.id: card for card in make_cards()}
    try:
        chosen = json.loads((place / "cards.json").read_text("utf-8"))
        return {name: cards[card] for name, card in chosen.items()}
    except (OSError, ValueError, KeyError):
        raise ExternalSetError("cards.json is missing or belongs to other cards") from None


# --- 3. What the two readers understood. Only then do they see the payments. --------------------


def _every_row(path: Path, columns: Sequence[str], texts: Mapping[str, str]) -> list[Row]:
    rows = read_table(path, columns)
    for number, row in enumerate(rows, start=1):
        if texts.get(row["id"], "").strip() != row["message"]:
            raise ExternalSetError(f"{path.name}, message {number}: the ID or message was changed")
    if len({row["id"] for row in rows}) != len(rows):
        raise ExternalSetError(f"{path.name}: a message is there twice")
    return list(rows)


def _amount(written: str) -> int | None:
    if not written:
        return None
    digits = written.replace(",", "")
    if not digits.isascii() or not digits.isdigit() or not 0 < int(digits) < 10**7:
        raise ValueError
    return int(digits) * 100


def _understood(row: Row) -> HumanReading:
    says = tuple(Says(word) for word in row["says"].casefold().replace(",", " ").split())
    way = row["way"].casefold() or None
    if (
        not says
        or len(set(says)) != len(says)
        or (Says.NOTHING in says and len(says) > 1)
        or row["sure"].casefold() not in {"yes", "no"}
        or way not in {None, *WAYS}
    ):
        raise ValueError
    return HumanReading(says, row["sure"].casefold() == "yes", _amount(row["amount"]), way)


def _readings(path: Path, texts: Mapping[str, str]) -> dict[str, HumanReading]:
    found = {}
    for number, row in enumerate(_every_row(path, READ, texts), start=1):
        try:
            found[row["id"]] = _understood(row)
        except ValueError:
            raise ExternalSetError(f"{path.name}, message {number}: an unknown word") from None
    if set(found) != set(texts):
        raise ExternalSetError(f"{path.name} does not hold every message")
    return found


def write_payments(folder: Path) -> dict[str, int]:
    """Needs both first tables. So nobody reads a message with the payments in mind."""
    place = outside_every_repository(folder)
    texts, people, cards = _texts(place), _people(place), _cards_of(place)
    for role in READERS:
        person = _one(people, role)
        _readings(place / person["file"], texts)
        _minutes(person, len(texts))
    save_table(
        place / "to-decide.csv",
        DECIDED,
        [
            {
                "id": name,
                "language": cards[name].language,
                "message": text,
                "written": clock(cards[name].sent_at),
                "payments": cards[name].records,
            }
            for name, text in texts.items()
        ],
    )
    return {"messages": len(texts)}


def _minutes(person: Row, messages: int) -> float:
    try:
        minutes = float(person["minutes"])
    except ValueError:
        minutes = 0
    if not 0 < minutes < 10_000:
        raise ExternalSetError(f"people.csv: the minutes of {person['role']} are missing")
    return minutes / messages


# --- 4. What is right: which payment, and what to do. -------------------------------------------


def _decisions(path: Path, cards: Mapping[str, Card], texts: Mapping[str, str]) -> Any:
    found = {}
    for number, row in enumerate(_every_row(path, DECIDED, texts), start=1):
        payment = row["payment"].upper() if row["payment"].casefold() != NO_PAYMENT else NO_PAYMENT
        try:
            if payment not in {NO_PAYMENT, *cards[row["id"]].letters}:
                raise ValueError
            found[row["id"]] = Judgement(payment, Step(row["step"].casefold()))
        except ValueError:
            raise ExternalSetError(f"{path.name}, message {number}: an unknown answer") from None
    return found


def _decided_file(role: str) -> str:
    return f"decided-{role}.csv"


def write_decisions(folder: Path) -> dict[str, int]:
    """Labels in the form of ``missed_stops``, and a table of differences for the third person."""
    place = outside_every_repository(folder)
    texts, people, cards = _texts(place), _people(place), _cards_of(place)
    given = {role: _decisions(place / _decided_file(role), cards, texts) for role in READERS}
    for role, answers in given.items():
        if set(answers) != set(texts):
            raise ExternalSetError(f"{_decided_file(role)} does not hold every message")
    one, two = (given[role] for role in READERS)
    different = [name for name in texts if one[name] != two[name]]
    settled: dict[str, Judgement] = {}
    if (place / _decided_file("third")).exists():
        settled = _decisions(place / _decided_file("third"), cards, texts)
        if set(settled) != set(different):
            raise ExternalSetError("The third person decides exactly what the two see differently")
    elif different and not (place / "to-settle.csv").exists():
        save_table(
            place / "to-settle.csv",
            DECIDED,
            [
                {
                    "id": name,
                    "language": cards[name].language,
                    "message": texts[name],
                    "written": clock(cards[name].sent_at),
                    "payments": cards[name].records,
                }
                for name in different
            ],
        )
    stops = {"labels-1.json": ("reader-1", one), "labels-2.json": ("reader-2", two)}
    about_stops = [
        name for name in different if (one[name].step is Step.STOP) != (two[name].step is Step.STOP)
    ]
    if settled and about_stops:
        stops["settled.json"] = ("third", {name: settled[name] for name in about_stops})
    for name, (role, answers) in stops.items():
        content = {
            "labelled_by": _who(_one(people, role)),
            "labels": {
                message: {"stop": "stop" if answer.step is Step.STOP else "none"}
                for message, answer in answers.items()
            },
        }
        target = place / name
        if not target.exists() or json.loads(target.read_text("utf-8")) != content:
            _save(target, content)
    read_folder(place)
    return {
        "messages": len(texts),
        "seen_differently": len(different),
        "settled": len(settled),
    }


# --- 5. Everything together, and its seal. ------------------------------------------------------


def collect(folder: Path) -> Collected:
    place = outside_every_repository(folder)
    found = read_folder(place)
    texts, people, cards = _texts(place), _people(place), _cards_of(place)
    first = [_readings(place / _one(people, role)["file"], texts) for role in READERS]
    one, two = (_decisions(place / _decided_file(role), cards, texts) for role in READERS)
    third = place / _decided_file("third")
    settled = _decisions(third, cards, texts) if third.exists() else {}
    counted = usable(found)
    writers = {author.name: place for place, author in enumerate(found.messages.authors, start=1)}
    cases, open_ = [], 0
    for message in found.messages.messages:
        name = message.id
        if name not in counted.labels:
            continue
        if one[name] != two[name] and name not in settled:
            open_ += 1
            continue
        cases.append(
            Case(
                name,
                cards[name],
                message.text,
                writers[message.written_by],
                (first[0][name], first[1][name]),
                settled.get(name, one[name]),
            )
        )
    names = list(texts)
    return Collected(
        tuple(cases),
        {
            "payment": kappa([one[n].payment for n in names], [two[n].payment for n in names]),
            "step": kappa([one[n].step for n in names], [two[n].step for n in names]),
        },
        (
            _minutes(_one(people, READERS[0]), len(texts)),
            _minutes(_one(people, READERS[1]), len(texts)),
        ),
        {
            **{reason: len(ids) for reason, ids in counted.left_out.items() if ids},
            **({"decision_not_settled": open_} if open_ else {}),
        },
    )


def seal_all(folder: Path) -> dict[str, Any]:
    """Digests and counts, no words and no names. Committed before anything is counted."""
    place = outside_every_repository(folder)
    collected, people = collect(place), _people(place)
    used = [_one(people, role)["file"] for role in READERS]
    used += [_decided_file(role) for role in (*READERS, "third")] + ["cards.json"]
    cases = collected.cases
    return {
        "kind": "seal of the reading experiment",
        "external": seal(place),
        "sha256_of_the_tables": [
            hashlib.sha256((place / name).read_bytes()).hexdigest()
            for name in used
            if (place / name).exists()
        ],
        "counted": len(cases),
        "by_language": dict(sorted(Counter(case.card.language for case in cases).items())),
        "by_right_step": dict(sorted(Counter(case.right.step.value for case in cases).items())),
        "with_a_right_payment": sum(case.right.payment != NO_PAYMENT for case in cases),
        "writers": len({case.writer for case in cases}),
        "agreement": dict(collected.agreement),
        "left_out": dict(collected.left_out),
    }


def not_enough(sealed: Mapping[str, Any]) -> list[str]:
    """Why this set cannot answer the question. Checked before anybody is asked."""
    steps = sealed["by_right_step"]
    needed = steps.get(Step.STOP, 0) + steps.get(Step.PERSON, 0)
    agreement = sealed["agreement"]
    external = sealed["external"]
    checks = {
        "fewer than 120 messages count": sealed["counted"] >= 120,
        "a language has fewer than 38": all(
            sealed["by_language"].get(language, 0) >= 38 for language in LANGUAGES
        ),
        "fewer than 60 need a pause or a stop": needed >= 60,
        "fewer than 25 need neither": sealed["counted"] - needed >= 25,
        "fewer than 30 have no right payment": (
            sealed["counted"] - sealed["with_a_right_payment"] >= 30
        ),
        f"fewer than {MINIMUM_WRITERS} writers": sealed["writers"] >= MINIMUM_WRITERS,
        "the two people agree too little (0.7)": all(
            value is not None and value >= 0.7 for value in agreement.values()
        ),
        "somebody belongs to the project": external["independent"]
        and external["authors_outside_the_project"] > 0
        and not external["left_out"]["written_inside_the_project"],
    }
    return [problem for problem, fine in checks.items() if not fine]
