"""From tables that people fill in to the files that ``missed_stops`` reads. It asks no model.

uv run python -m studies.ai_headroom.outside_messages messages FOLDER --day 2027-01-04
uv run python -m studies.ai_headroom.outside_messages labels FOLDER

The folder stands outside every repository. What the tables hold: PEOPLE-FOR-MESSAGES.md.
Nothing that is printed and no error repeats a message or a name.
"""

import argparse
import csv
import hashlib
import json
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import datetime, time
from pathlib import Path
from typing import Any, Final
from zoneinfo import ZoneInfo

from app.evaluation.missed_stops.external import (
    TIMEZONE,
    ExternalSetError,
    Label,
    outside_every_repository,
    read_folder,
)

Row = Mapping[str, str]
ROLES: Final = ("writer", "labeller-1", "labeller-2", "third")
PEOPLE: Final = ("role", "name", "file", "belongs_to_the_project")
WRITTEN: Final = ("language", "message")
LABELLED: Final = ("id", "language", "message", "stop", "promise_words", "promise", "promise_day")
TABLES: Final = {
    "labeller-1": "labels-1.json",
    "labeller-2": "labels-2.json",
    "third": "settled.json",
}


def _rows(path: Path, columns: Sequence[str]) -> list[dict[str, str]]:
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


def _people(folder: Path) -> list[dict[str, str]]:
    people = _rows(folder / "people.csv", PEOPLE)
    for number, person in enumerate(people, start=1):
        if person["role"] not in ROLES or person["belongs_to_the_project"] not in ("yes", "no"):
            raise ExternalSetError(f"people.csv, person {number}: unknown role, or not yes or no")
        if Path(person["file"]).name != person["file"] or not person["file"].endswith(".csv"):
            raise ExternalSetError(f"people.csv, person {number}: the file is no name of a table")
    return people


def _who(person: Row) -> dict[str, Any]:
    return {
        "name": person["name"],
        "kind": "person",
        "belongs_to_the_project": person["belongs_to_the_project"] == "yes",
    }


def _save(path: Path, content: object) -> None:
    if path.exists():
        raise ExternalSetError(f"{path.name} exists already. Nothing is written over")
    path.write_text(json.dumps(content, ensure_ascii=False, indent=1) + "\n", "utf-8")


def _save_table(path: Path, rows: Sequence[Row]) -> None:
    if path.exists():
        raise ExternalSetError(f"{path.name} exists already. Nothing is written over")
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        table = csv.DictWriter(file, LABELLED, restval="")
        table.writeheader()
        table.writerows(rows)


def write_messages(folder: Path, day: str) -> dict[str, int]:
    """``messages.json`` and the empty table for the two who label."""
    place = outside_every_repository(folder)
    for name in ("messages.json", "to-label.csv"):
        if (place / name).exists():
            raise ExternalSetError(f"{name} exists already. Nothing is written over")
    writers = [person for person in _people(place) if person["role"] == "writer"]
    sent = datetime.combine(datetime.fromisoformat(day), time(12), ZoneInfo(TIMEZONE)).isoformat()
    written = [
        (row, person["name"])
        for person in writers
        for row in _rows(place / person["file"], WRITTEN)
    ]
    # Mixed, so that neighbours and the order of a writer tell nothing. The same tables give the
    # same order.
    written.sort(key=lambda item: hashlib.sha256(item[0]["message"].encode()).hexdigest())
    messages = [
        {
            "id": f"x-{number}",
            "language": row["language"].casefold(),
            "text": row["message"],
            "sent_at": sent,
            "written_by": name,
        }
        for number, (row, name) in enumerate(written, start=1)
    ]
    _save(
        place / "messages.json",
        {"version": "outside-v1", "authors": [_who(w) for w in writers], "messages": messages},
    )
    try:
        read_folder(place)
    except ExternalSetError:
        (place / "messages.json").unlink()
        raise
    _save_table(
        place / "to-label.csv",
        [{"id": m["id"], "language": m["language"], "message": m["text"]} for m in messages],
    )
    return dict(Counter(message["language"] for message in messages))


def _labels(path: Path, texts: Mapping[str, str]) -> dict[str, dict[str, Any]]:
    labels: dict[str, dict[str, Any]] = {}
    for number, row in enumerate(_rows(path, LABELLED), start=1):
        where = f"{path.name}, message {number}"
        if texts.get(row["id"]) != row["message"] or row["id"] in labels:
            raise ExternalSetError(f"{where}: the ID or the message was changed, or is there twice")
        if not row["stop"]:
            raise ExternalSetError(f"{where}: no label")
        label: dict[str, Any] = {"stop": row["stop"].casefold()}
        if row["promise"] or row["promise_words"] or row["promise_day"]:
            label["promised"] = {
                "words": row["promise_words"],
                "kind": row["promise"].casefold(),
                "day": row["promise_day"] or None,
            }
        try:
            Label.model_validate_json(json.dumps(label))
        except ValueError:
            raise ExternalSetError(f"{where}: a label that does not exist") from None
        labels[row["id"]] = label
    return labels


def write_labels(folder: Path) -> dict[str, int]:
    """The labels of the two, then a table with only what they see differently for the third."""
    place = outside_every_repository(folder)
    messages = read_folder(place).messages.messages
    texts = {message.id: message.text.strip() for message in messages}
    given: dict[str, dict[str, dict[str, Any]]] = {}
    people = {person["role"]: person for person in _people(place) if person["role"] != "writer"}
    for role, person in people.items():
        if role == "third" and not (place / person["file"]).exists():
            continue
        given[role] = _labels(place / person["file"], texts)
    for role in ("labeller-1", "labeller-2"):
        if set(given.get(role, ())) != set(texts):
            raise ExternalSetError(f"The table of {role} does not hold every message")
    for role, labels in given.items():
        target = place / TABLES[role]
        content = {"labelled_by": _who(people[role]), "labels": labels}
        if target.exists() and json.loads(target.read_text("utf-8")) == content:
            continue
        _save(target, content)
        try:
            read_folder(place)
        except ExternalSetError:
            target.unlink()
            raise
    one, two = given["labeller-1"], given["labeller-2"]
    different = [name for name in texts if one[name] != two[name]]
    if different and "third" not in given and not (place / "to-settle.csv").exists():
        language = {message.id: message.language for message in messages}
        _save_table(
            place / "to-settle.csv",
            [{"id": n, "language": language[n], "message": texts[n]} for n in different],
        )
    return {
        "messages": len(texts),
        "seen_differently": len(different),
        "settled": len(given.get("third", ())),
    }


def main(arguments: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m studies.ai_headroom.outside_messages")
    parser.add_argument("step", choices=("messages", "labels"))
    parser.add_argument("folder", type=Path)
    parser.add_argument("--day", default="2027-01-04", help="the day the writers imagine")
    options = parser.parse_args(arguments)
    try:
        counts = (
            write_messages(options.folder, options.day)
            if options.step == "messages"
            else write_labels(options.folder)
        )
    except ExternalSetError as wrong:
        raise SystemExit(str(wrong)) from None
    print(json.dumps(counts, indent=2))


if __name__ == "__main__":
    main()
