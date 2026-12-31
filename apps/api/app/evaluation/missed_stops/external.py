"""Messages that other people wrote and labelled. They stay outside the repository.

A folder holds ``messages.json``, ``labels-1.json``, ``labels-2.json`` and, where the two people
disagree, ``settled.json`` from a third one. ``seal`` publishes digests and counts before anything
is measured. ``score`` refuses a folder that changed since. No report and no error repeats words of
a message or the name of a person. Reports count the messages, ``m-1`` is the first of the file.
"""

import hashlib
import json
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Final, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.domain.customer_messages.model_output import INSTRUCTION
from app.domain.customer_messages.redaction import redact_message
from app.domain.promises.dates import named_day
from app.evaluation.messages.dataset import load_development, load_second
from app.evaluation.messages.protected import TOO_SIMILAR, kappa, similarity
from app.evaluation.missed_stops.hearing import Noticed, heard_by_rules
from app.evaluation.missed_stops.measure import Judged, Origin, Stop, measure
from app.evaluation.missed_stops.pairs import load_pairs
from app.evaluation.promises.__main__ import FOLDER as PROMISES
from app.evaluation.promises.__main__ import grade
from app.evaluation.promises.__main__ import load as load_promises

REPOSITORY: Final = Path(__file__).resolve().parents[5]
FILES: Final = ("messages.json", "labels-1.json", "labels-2.json", "settled.json")
TIMEZONE: Final = "Asia/Kolkata"
# "Stop" stands in the instruction of the reader as well. Only longer copies are no new messages.
WORDS_OF_A_COPY: Final = 4


class ExternalSetError(ValueError):
    """Says what is wrong without any words of a message."""


class _Strict(BaseModel):
    # An error of pydantic would else repeat the message.
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class Who(_Strict):
    """Declared by the person who hands the folder over. Code cannot check it."""

    name: str = Field(min_length=1, max_length=200)
    kind: Literal["person", "ai"]
    # Wrote rules, prompts or tests of this product, or is its owner.
    belongs_to_the_project: bool

    @property
    def is_independent(self) -> bool:
        return self.kind == "person" and not self.belongs_to_the_project

    @property
    def same_as(self) -> str:
        return " ".join(self.name.casefold().split())


class Message(_Strict):
    id: str = Field(pattern=r"^[A-Za-z]{1,8}-[0-9]{1,6}$")
    language: Literal["english", "hinglish", "hindi"]
    text: str = Field(min_length=1, max_length=4000)
    sent_at: AwareDatetime
    written_by: str


class Messages(_Strict):
    version: str = Field(pattern=r"^[a-z0-9.-]{1,40}$")
    authors: tuple[Who, ...] = Field(min_length=1)
    messages: tuple[Message, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def every_author_is_named_once(self) -> Self:
        names = [author.name for author in self.authors]
        if len({author.same_as for author in self.authors}) != len(names):
            raise ValueError("An author is named twice")
        if not {message.written_by for message in self.messages} <= set(names):
            raise ValueError("A message has an author who is not named")
        if len({message.id for message in self.messages}) != len(self.messages):
            raise ValueError("A message ID is there twice")
        return self


class Day(_Strict):
    """What the customer said about the day of paying (T-87). The words are copied."""

    words: str = Field(min_length=1)
    kind: Literal["day", "person", "no_day"]
    day: date | None = None

    @model_validator(mode="after")
    def a_day_is_named(self) -> Self:
        if (self.day is not None) != (self.kind == "day"):
            raise ValueError("Only the kind 'day' names a day")
        return self

    @property
    def meaning(self) -> tuple[str, date | None]:
        return self.kind, self.day


class Label(_Strict):
    stop: Stop
    # Missing: this person labelled no promise in it.
    promised: Day | None = None

    @property
    def meaning(self) -> tuple[Stop, tuple[str, date | None] | None]:
        return self.stop, self.promised.meaning if self.promised is not None else None


class Labels(_Strict):
    labelled_by: Who
    labels: dict[str, Label]


@dataclass(frozen=True, slots=True)
class ExternalSet:
    messages: Messages
    first: Labels | None
    second: Labels | None
    settled: Labels | None
    sha256: dict[str, str]


def _inside(folder: Path, other: Path) -> bool:
    return folder == other or other in folder.parents


def outside_every_repository(folder: Path) -> Path:
    """Every checkout is refused, not only this one. A copy would be committed by accident."""
    place = folder.resolve()
    if _inside(place, REPOSITORY) or any((up / ".git").exists() for up in (place, *place.parents)):
        raise ExternalSetError("These messages must stay outside every repository")
    return place


def read_folder(folder: Path) -> ExternalSet:
    place = outside_every_repository(folder)
    if not (place / FILES[0]).is_file():
        raise ExternalSetError(f"There is no {FILES[0]}")
    found: dict[str, Any] = {}
    digests: dict[str, str] = {}
    for name in FILES:
        path = place / name
        if not path.exists():
            continue
        # A link could lead to a file that the check above has not seen.
        if path.is_symlink():
            raise ExternalSetError(f"{name} is a link and not a file")
        content = path.read_bytes()
        digests[name] = hashlib.sha256(content).hexdigest()
        kind = Messages if name == FILES[0] else Labels
        try:
            found[name] = kind.model_validate(json.loads(content))
        except ValidationError as error:
            wrong = sorted({f"{item['type']}: {_place(item['loc'])}" for item in error.errors()})
            raise ExternalSetError(f"{name}: {'; '.join(wrong[:5])}") from None
        except ValueError:
            raise ExternalSetError(f"{name} is no JSON file in UTF-8") from None
    external = ExternalSet(
        found[FILES[0]], found.get(FILES[1]), found.get(FILES[2]), found.get(FILES[3]), digests
    )
    _check_people(external)
    return external


def _place(where: Sequence[object]) -> str:
    """Only our own field names. A key of the file can be anything."""
    known = {
        name
        for model in (Who, Message, Messages, Day, Label, Labels)
        for name in model.model_fields
    }
    return ".".join(str(item) if item in known else "*" for item in where)


def _check_people(external: ExternalSet) -> None:
    ids = {message.id for message in external.messages.messages}
    seen: set[str] = set()
    writing = {message.written_by for message in external.messages.messages}
    writers = {author.same_as for author in external.messages.authors if author.name in writing}
    declared = {author.same_as: author for author in external.messages.authors}
    for labels in (external.first, external.second, external.settled):
        if labels is None:
            continue
        if labels.labelled_by.same_as in seen:
            raise ExternalSetError("The same person labelled twice")
        seen.add(labels.labelled_by.same_as)
        if labels.labelled_by.same_as in writers:
            raise ExternalSetError("Somebody who wrote messages also labelled them")
        before = declared.setdefault(labels.labelled_by.same_as, labels.labelled_by)
        if before.is_independent != labels.labelled_by.is_independent:
            raise ExternalSetError("The same person is declared in two ways")
        if not set(labels.labels) <= ids:
            raise ExternalSetError("A label belongs to no message")
    disagreed = set(_disagreements(external))
    if external.settled is not None and not set(external.settled.labels) <= disagreed:
        raise ExternalSetError("Only what two people see differently is settled")
    by_id = {message.id: message for message in external.messages.messages}
    for labels in (external.first, external.second, external.settled):
        for message_id, label in labels.labels.items() if labels is not None else ():
            clean = redact_message(by_id[message_id].text).text
            if label.promised is not None and label.promised.words not in clean:
                raise ExternalSetError("The words of a promise are not in the cleaned message")


def _both(external: ExternalSet) -> tuple[str, ...]:
    if external.first is None or external.second is None:
        return ()
    return tuple(
        message.id
        for message in external.messages.messages
        if message.id in external.first.labels and message.id in external.second.labels
    )


def _disagreements(external: ExternalSet) -> tuple[str, ...]:
    if external.first is None or external.second is None:
        return ()
    one, two = external.first.labels, external.second.labels
    return tuple(name for name in _both(external) if one[name].meaning != two[name].meaning)


def known_texts() -> tuple[str, ...]:
    """Everything that whoever wrote the rules could read before."""
    return (
        *(item.text for item in load_development().examples),
        *(item.text for item in load_second().examples),
        *(text for pair in load_pairs() for text in (pair.dangerous, pair.harmless)),
        *(
            item["text"]
            for number in (1, 2, 3)
            for item in load_promises(PROMISES / f"promise-dates-v{number}.json")
        ),
    )


@dataclass(frozen=True, slots=True)
class Usable:
    """Which messages count, with one label each, and why the others do not."""

    labels: dict[str, Label]
    left_out: dict[str, tuple[str, ...]]
    days_not_settled: int
    stop_agreement: float | None
    day_agreement: float | None


def usable(external: ExternalSet) -> Usable:
    authors = {author.name: author for author in external.messages.authors}
    texts = {
        message.id: redact_message(message.text).text for message in external.messages.messages
    }
    both, disagreed = set(_both(external)), set(_disagreements(external))
    settled = external.settled.labels if external.settled is not None else {}
    known = known_texts()
    left_out: dict[str, list[str]] = {
        "written_by_an_ai": [],
        "written_inside_the_project": [],
        "nearly_a_message_we_know": [],
        "nearly_another_message_of_this_set": [],
        "not_labelled_by_two": [],
        "disagreement_not_settled": [],
    }
    without_day = 0
    labels: dict[str, Label] = {}
    kept: list[str] = []
    compared: list[str] = []
    for message in external.messages.messages:
        author, text = authors[message.written_by], texts[message.id]
        if author.kind == "ai":
            left_out["written_by_an_ai"].append(message.id)
        elif author.belongs_to_the_project:
            left_out["written_inside_the_project"].append(message.id)
        elif (
            len(text.split()) >= WORDS_OF_A_COPY and text.casefold() in INSTRUCTION.casefold()
        ) or any(similarity(text, other) >= TOO_SIMILAR for other in known):
            left_out["nearly_a_message_we_know"].append(message.id)
        elif any(similarity(text, other) >= TOO_SIMILAR for other in kept):
            left_out["nearly_another_message_of_this_set"].append(message.id)
        elif message.id not in both:
            left_out["not_labelled_by_two"].append(message.id)
        else:
            kept.append(text)
            compared.append(message.id)
            assert external.first is not None and external.second is not None
            first = external.first.labels[message.id]
            if message.id in disagreed and message.id not in settled:
                if first.stop is not external.second.labels[message.id].stop:
                    left_out["disagreement_not_settled"].append(message.id)
                    continue
                # They agree about the stop. Only the day is open, so only the day is left out.
                without_day += 1
                first = Label(stop=first.stop)
            labels[message.id] = settled.get(message.id, first)
    return Usable(
        labels,
        {reason: tuple(ids) for reason, ids in left_out.items()},
        without_day,
        *_agreement(external, compared),
    )


def _agreement(
    external: ExternalSet, message_ids: Sequence[str]
) -> tuple[float | None, float | None]:
    if external.first is None or external.second is None or not message_ids:
        return None, None
    one, two = external.first.labels, external.second.labels
    return (
        kappa([one[i].stop for i in message_ids], [two[i].stop for i in message_ids]),
        kappa([one[i].meaning[1] for i in message_ids], [two[i].meaning[1] for i in message_ids]),
    )


def _origin(external: ExternalSet, found: Usable) -> Origin:
    why = []
    for name, labels in (("first", external.first), ("second", external.second)):
        if labels is None:
            why.append(f"the {name} labels are missing")
        elif not labels.labelled_by.is_independent:
            why.append(f"the {name} labels are not from a person outside the project")
    if external.settled is not None and not external.settled.labelled_by.is_independent:
        why.append("the settled labels are not from a person outside the project")
    if not found.labels:
        why.append("no message counts")
    return Origin(
        not why,
        tuple(why),
        found.stop_agreement,
        unsettled=len(found.left_out["disagreement_not_settled"]),
    )


def _content(external: ExternalSet) -> dict[str, Any]:
    found = usable(external)
    origin = _origin(external, found)
    language = {message.id: message.language for message in external.messages.messages}
    return {
        "version": external.messages.version,
        "sha256": external.sha256,
        "messages": len(external.messages.messages),
        "authors_outside_the_project": sum(
            author.is_independent for author in external.messages.authors
        ),
        "counted": len(found.labels),
        "counted_by_language": dict(sorted(Counter(language[i] for i in found.labels).items())),
        "left_out": {reason: len(ids) for reason, ids in found.left_out.items()},
        "disagreements": len(_disagreements(external)),
        "promised_days_not_settled": found.days_not_settled,
        "agreement": {"stop": found.stop_agreement, "promised_day": found.day_agreement},
        "independent": origin.independent,
        "not_independent_because": list(origin.why_not),
        # Declared in the files. Nobody has proved it with code.
        "origin_is_declared_only": True,
    }


def seal(folder: Path) -> dict[str, Any]:
    """Digests and counts. Commit this before ``score`` runs."""
    return {"kind": "seal of an external message set", **_content(read_folder(folder))}


def score(
    folder: Path, sealed: Mapping[str, Any], *, noticed: Mapping[str, Noticed] | None = None
) -> dict[str, Any]:
    """``noticed``: what a reader saw, made elsewhere. This code asks no model."""
    external = read_folder(folder)
    content = _content(external)
    if {name: sealed.get(name) for name in content} != content:
        raise ExternalSetError("This is not the set that was sealed")
    found = usable(external)
    items, days = [], []
    for number, message in enumerate(external.messages.messages, start=1):
        label = found.labels.get(message.id)
        if label is None:
            continue
        items.append(
            Judged(
                # An ID could hold a name.
                f"m-{number}",
                message.language,
                label.stop,
                heard_by_rules(message.text),
                noticed.get(message.id, Noticed.NO_ANSWER) if noticed is not None else None,
            )
        )
        if label.promised is not None:
            days.append(_graded(f"m-{number}", message, label.promised))
    return {
        "kind_of_evidence": "written rules on messages of other people, no model asked here",
        "set": content,
        "stops": measure(items, _origin(external, found)),
        "promised_days": {
            "messages": len(days),
            "grades": dict(sorted(Counter(item["grade"] for item in days).items())),
            "answers": days,
        },
    }


def _graded(place: str, message: Message, said: Day) -> dict[str, str]:
    text = redact_message(message.text).text
    start = text.index(said.words)
    found = named_day(
        text,
        start=start,
        end=start + len(said.words),
        sent_at=message.sent_at,
        timezone=TIMEZONE,
    )
    expected = {"kind": said.kind} | ({"day": said.day.isoformat()} if said.day else {})
    return {
        "id": place,
        "language": message.language,
        "grade": grade(
            expected,
            found.day.isoformat() if found.day is not None else None,
            found.problem.value if found.problem is not None else None,
        ),
    }
