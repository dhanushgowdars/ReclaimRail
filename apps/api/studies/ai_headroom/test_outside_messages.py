"""The way from tables to the measure. The messages are invented here and are no evidence."""

import csv
import json
from pathlib import Path

import pytest

from app.evaluation.missed_stops.external import ExternalSetError, read_folder, seal
from studies.ai_headroom.outside_messages import LABELLED, PEOPLE, WRITTEN, main
from studies.ai_headroom.outside_messages import write_labels as labels
from studies.ai_headroom.outside_messages import write_messages as messages

DAY = "2027-01-04"
SAID = {
    "please leave me alone, no more of these notes": "stop",
    "मुझे अब कोई संदेश मत भेजिए, बस": "stop",
    "paisa kat gaya, par order nahi dikh raha, dekho": "none",
    "=2 baje tak, shaayad pay karunga": "none",
}


def table(path: Path, columns: tuple[str, ...], rows: list[tuple[str, ...]]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        csv.writer(file).writerows([columns, *rows])


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    table(
        tmp_path / "people.csv",
        PEOPLE,
        [
            ("writer", "Asha W", "w1.csv", "no"),
            ("writer", "Ravi W", "w2.csv", "no"),
            ("labeller-1", "Mina L", "l1.csv", "no"),
            ("labeller-2", "Omar L", "l2.csv", "no"),
            ("third", "Tara T", "third.csv", "no"),
        ],
    )
    said = list(SAID)
    table(tmp_path / "w1.csv", WRITTEN, [("English", said[0]), ("hindi", said[1]), ("", "")])
    table(tmp_path / "w2.csv", WRITTEN, [("hinglish", said[2]), ("hinglish", said[3])])
    return tmp_path


def fill(source: Path, target: Path, **changed: str) -> None:
    with source.open(encoding="utf-8-sig", newline="") as file:
        rows = list(csv.DictReader(file))
    for row in rows:
        row["stop"] = changed.get(row["id"].replace("-", ""), SAID[row["message"]])
    table(target, LABELLED, [tuple(row[name] for name in LABELLED) for row in rows])


def test_tables_become_what_the_measure_reads(folder: Path) -> None:
    assert messages(folder, DAY) == {"english": 1, "hindi": 1, "hinglish": 2}
    fill(folder / "to-label.csv", folder / "l1.csv")
    fill(folder / "to-label.csv", folder / "l2.csv", x1="unclear")
    assert labels(folder) == {"messages": 4, "seen_differently": 1, "settled": 0}
    # The third person sees only what differs, and neither of the two answers.
    settle = (folder / "to-settle.csv").read_text("utf-8-sig").splitlines()
    assert len(settle) == 2 and settle[1].endswith(",,,,")
    fill(folder / "to-settle.csv", folder / "third.csv")
    assert labels(folder) == {"messages": 4, "seen_differently": 1, "settled": 1}
    external = read_folder(folder)
    assert {m.text for m in external.messages.messages} == set(SAID)
    assert external.settled is not None and set(external.settled.labels) == {"x-1"}
    assert seal(folder)
    # A second time changes nothing.
    before = {path.name: path.read_bytes() for path in folder.iterdir()}
    labels(folder)
    assert {path.name: path.read_bytes() for path in folder.iterdir()} == before


def test_nothing_is_written_over_and_nothing_enters_the_repository(folder: Path) -> None:
    messages(folder, DAY)
    with pytest.raises(ExternalSetError, match="exists already"):
        messages(folder, DAY)
    fill(folder / "to-label.csv", folder / "l1.csv")
    fill(folder / "to-label.csv", folder / "l2.csv")
    labels(folder)
    fill(folder / "to-label.csv", folder / "l1.csv", x2="unclear")
    with pytest.raises(ExternalSetError, match=r"labels-1\.json exists already"):
        labels(folder)
    with pytest.raises(ExternalSetError, match="outside every repository"):
        messages(Path(__file__).parent, DAY)


@pytest.mark.parametrize("wrong", ["label", "missing", "text", "columns", "language"])
def test_a_wrong_table_is_refused_without_its_words(
    wrong: str, folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    if wrong == "language":
        table(folder / "w1.csv", WRITTEN, [("tamil", "secret words")])
        step = "messages"
    else:
        messages(folder, DAY)
        fill(folder / "to-label.csv", folder / "l2.csv")
        fill(
            folder / "to-label.csv",
            folder / "l1.csv",
            **({"x1": "maybe"} if wrong == "label" else {}),
        )
        with (folder / "l1.csv").open(encoding="utf-8-sig", newline="") as file:
            rows = [tuple(row) for row in csv.reader(file)][1:]
        if wrong == "missing":
            rows = rows[1:]
        if wrong == "text":
            rows[0] = (*rows[0][:2], "secret words", *rows[0][3:])
        table(folder / "l1.csv", LABELLED[::-1] if wrong == "columns" else LABELLED, rows)
        step = "labels"
    with pytest.raises(SystemExit) as refused:
        main([step, str(folder)])
    told = str(refused.value) + capsys.readouterr().out
    assert told and not any(word in told for word in ("secret", "Asha", "Mina", *SAID))
    assert not (folder / "labels-1.json").exists()
    assert (folder / "messages.json").exists() == (wrong != "language")


def test_what_is_printed_holds_only_counts(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    main(["messages", str(folder)])
    assert json.loads(capsys.readouterr().out) == {"english": 1, "hindi": 1, "hinglish": 2}
