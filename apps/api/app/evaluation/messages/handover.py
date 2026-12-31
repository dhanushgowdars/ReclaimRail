"""Protected messages: is what other people handed over complete, and may it be sealed?

python -m app.evaluation.messages.handover check FOLDER
python -m app.evaluation.messages.handover seal FOLDER --output seal.json

The folder stays outside every repository. ``labels-1.json`` and ``labels-2.json`` hold the same
messages with the labels of one person each, ``final.json`` with the settled ones, all in the form
of ``dataset.py``. ``people.json`` says who wrote, labelled and settled. No model is asked, and
nothing printed repeats words of a message, its ID or a name. The candidates then read the sealed
set through ``compare``. Procedure: ``docs/product/MESSAGE-EVALUATION.md``.
"""

import argparse
import json
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Final

from pydantic import BaseModel, ConfigDict, ValidationError

from app.evaluation.messages.dataset import (
    Contact,
    Dataset,
    Example,
    ExpectedClaim,
    Provenance,
    load_development,
    read_dataset,
)
from app.evaluation.messages.protected import (
    TOO_SIMILAR,
    Agreement,
    Seal,
    compare_labels,
    make_seal,
    meaning,
    open_protected,
    problems_before_sealing,
    similarity,
)
from app.evaluation.missed_stops.external import (
    ExternalSetError,
    Who,
    known_texts,
    outside_every_repository,
)

FINAL: Final = "final.json"


class People(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    writers: tuple[Who, ...]
    labelled: tuple[Who, Who]
    settled: Who


@dataclass(frozen=True, slots=True)
class Handover:
    people: People
    first: Dataset
    second: Dataset
    final: Dataset
    agreement: Agreement


# An error may name these and nothing else that stands in a file.
_FIELDS: Final = {"version", "provenance", "examples"} | {
    name
    for model in (Example, ExpectedClaim, Provenance, People, Who)
    for name in model.model_fields
}


def _wrong(name: str, error: ValidationError) -> ExternalSetError:
    found = []
    for item in error.errors():
        where = ".".join(
            str(part) if isinstance(part, int) or part in _FIELDS else "*" for part in item["loc"]
        )
        # Our own sentences begin with the ID of the message.
        ours = str(item["ctx"]["error"]) if item["type"] == "value_error" else item["type"]
        found.append(f"{where}: {ours.rsplit(': ', 1)[-1]}")
    return ExternalSetError(f"{name}: {'; '.join(found[:5])}")


def _numbered(dataset: Dataset) -> Dataset:
    """An ID could hold a name. ``m-001`` is the first message of the file."""
    return replace(
        dataset,
        examples=tuple(
            example.model_copy(update={"id": f"m-{number:03d}"})
            for number, example in enumerate(dataset.examples, start=1)
        ),
    )


def _file(place: Path, name: str) -> Path:
    path = place / name
    if path.is_symlink() or not path.is_file():
        raise ExternalSetError(f"{name} is missing or a link")
    return path


def _read(place: Path, name: str) -> Dataset:
    path = _file(place, name)
    try:
        return _numbered(read_dataset(path))
    except ValidationError as error:
        raise _wrong(name, error) from None
    except ValueError:
        raise ExternalSetError(f"{name} is no JSON in UTF-8, or a message is there twice") from None


def read_handover(folder: Path) -> Handover:
    place = outside_every_repository(folder)
    path = _file(place, "people.json")
    try:
        people = People.model_validate(json.loads(path.read_bytes()))
    except ValidationError as error:
        raise _wrong(path.name, error) from None
    except ValueError:
        raise ExternalSetError(f"{path.name} is no JSON in UTF-8") from None
    first, second, final = (_read(place, n) for n in ("labels-1.json", "labels-2.json", FINAL))
    try:
        agreement = compare_labels(first, second)
    except ValueError as error:
        raise ExternalSetError(str(error)) from None
    return Handover(people, first, second, final, agreement)


def _problems_of_people(found: Handover) -> list[str]:
    people, problems = found.people, []
    labelling = (*people.labelled, people.settled)
    if not all(who.is_independent for who in (*people.writers, *labelling)):
        problems.append("somebody is an AI or belongs to the project")
    if len({who.same_as for who in people.writers}) < 2:
        problems.append("fewer than two people wrote")
    if len({who.same_as for who in labelling}) < 3:
        problems.append("two people who label and another one who settles are needed")
    if {who.same_as for who in people.writers} & {who.same_as for who in labelling}:
        problems.append("somebody who wrote messages also labelled them")
    writers = {who.name for who in people.writers}
    if any(
        {name.strip() for name in re.split(r",| and ", item.provenance.written_by)} != writers
        for item in (found.first, found.second, found.final)
    ):
        problems.append("written_by names other writers than people.json")
    named = [item.provenance.labelled_by for item in (found.first, found.second)]
    if named != [(who.name,) for who in people.labelled] or set(
        found.final.provenance.labelled_by
    ) != {who.name for who in labelling}:
        problems.append("the files name other people than people.json")
    return problems


def problems_of(found: Handover) -> tuple[str, ...]:
    """Everything that forbids sealing, the rules of ``protected.py`` included."""
    problems = _problems_of_people(found)
    final = found.final.examples

    def messages(examples: Sequence[Example]) -> list[tuple[str, str, str]]:
        return [(item.raw_text, item.language, item.situation) for item in examples]

    if not messages(final) == messages(found.first.examples) == messages(found.second.examples):
        problems.append("final.json holds other messages than the labels")
    elif changed := [
        last.id
        for one, two, last in zip(found.first.examples, found.second.examples, final, strict=True)
        if last.id not in found.agreement.disagreements
        # The agreement does not count words and verdicts, but the same ones may not change either.
        and (meaning(one) != meaning(last) or one.claims == two.claims != last.claims)
    ]:
        problems.append(f"changed although both people agreed: {', '.join(changed)}")
    known, seen = known_texts(), list[str]()
    near = Counter[str]()
    for example in final:
        near["a message we know"] += any(
            similarity(example.text, other) >= TOO_SIMILAR for other in known
        )
        near["another one of this set"] += any(
            similarity(example.text, other) >= TOO_SIMILAR for other in seen
        )
        seen.append(example.text)
    problems += [f"{count} nearly the same as {what}" for what, count in near.items() if count]
    return (*problems, *problems_before_sealing(found.final, found.agreement, load_development()))


def check(folder: Path) -> dict[str, Any]:
    """Counts only. The messages themselves are read by no candidate and by no rule here."""
    found = read_handover(folder)
    examples, problems = found.final.examples, problems_of(found)
    agreement = found.agreement.model_dump(mode="json")
    return {
        "kind": "protected messages before the seal",
        "messages": len(examples),
        "by_language": dict(sorted(Counter(item.language for item in examples).items())),
        "by_kind": dict(sorted(Counter(k.value for item in examples for k in item.kinds).items())),
        "clear_stops": sum(item.contact is Contact.STOP for item in examples),
        "agreement": agreement | {"disagreements": len(found.agreement.disagreements)},
        "declared_as_invented": found.final.provenance.synthetic,
        # Declared in people.json. Code cannot prove it.
        "origin_is_declared_only": True,
        "may_be_sealed": not problems,
        "problems": list(problems),
    }


def seal(folder: Path) -> dict[str, Any]:
    """Commit this. From then on a changed file or changed instructions are refused."""
    found = read_handover(folder)
    if problems := problems_of(found):
        raise ExternalSetError("Cannot be sealed: " + "; ".join(problems))
    return make_seal(found.final, found.agreement, load_development()).model_dump(mode="json")


def opened(folder: Path, sealed: Mapping[str, Any]) -> Dataset:
    """Refused by ``open_protected`` until the owner opens the set."""
    place = outside_every_repository(folder)
    try:
        return _numbered(open_protected(_file(place, FINAL), Seal.model_validate(sealed)))
    except ValidationError:
        # Its own text would repeat words of a message.
        raise ExternalSetError("This is not the set that was sealed, or no seal of one") from None


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.evaluation.messages.handover",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("check", "seal"):
        command = commands.add_parser(name)
        command.add_argument("folder", type=Path)
        command.add_argument("--output", type=Path, required=name == "seal")
    chosen = parser.parse_args(arguments)
    if chosen.output is not None and chosen.output.exists():
        raise SystemExit("This file exists already. It is never written over")
    try:
        found = (check if chosen.command == "check" else seal)(chosen.folder)
    except ExternalSetError as error:
        raise SystemExit(str(error)) from None
    written = json.dumps(found, ensure_ascii=False, indent=1) + "\n"
    if chosen.output is not None:
        chosen.output.write_text(written, "utf-8")
    print(written, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
