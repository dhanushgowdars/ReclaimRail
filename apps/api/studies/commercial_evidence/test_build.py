"""The sheet of E7 says what the saved files say, keeps them apart and changes none of them."""

import json
import re
import shutil
from pathlib import Path
from typing import Any

import pytest

from app.simulation.fingerprints import fingerprint
from studies.commercial_evidence import build
from studies.commercial_evidence.build import (
    API,
    CAUTION,
    EVIDENCE,
    KNOWN_SOURCES,
    LEARNED,
    NOBODY,
    NOT_MEASURED,
    PRODUCT,
    REMINDERS,
    REPOSITORY,
    RIVALS,
    SMALL_SOURCES,
)

SOURCES = (*KNOWN_SOURCES, *SMALL_SOURCES, LEARNED)


def saved() -> dict[str, Any]:
    found: dict[str, Any] = json.loads(EVIDENCE.read_text(encoding="utf-8"))
    return found


@pytest.fixture
def copy(tmp_path: Path) -> Path:
    for source in SOURCES:
        (tmp_path / source).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(API / source, tmp_path / source)
    return tmp_path


def change(root: Path, source: str, *path: str, to: Any) -> None:
    content = json.loads((root / source).read_text(encoding="utf-8"))
    at = content
    for name in path[:-1]:
        at = at[name]
    at[path[-1]] = to
    (root / source).write_text(json.dumps(content), encoding="utf-8")


def test_the_saved_sheet_is_what_the_saved_results_say_today() -> None:
    assert build.build() == saved()


def test_no_source_has_changed_since_the_sheet_was_written() -> None:
    parts = ("ten_known_sets", "small_run", "choice_of_the_step")
    named = {item["file"]: item["sha256"] for part in parts for item in saved()[part]["sources"]}
    assert set(named) == {f"apps/api/{source}" for source in SOURCES}
    for file, known in named.items():
        assert build.content_sha256(REPOSITORY / file) == known, file


def test_windows_line_ends_are_no_change(tmp_path: Path) -> None:
    (tmp_path / "unix").write_bytes(b"{\n}\n")
    (tmp_path / "windows").write_bytes(b"{\r\n}\r\n")
    (tmp_path / "other").write_bytes(b"{ }\n")
    unix, windows, other = (
        build.content_sha256(tmp_path / name) for name in ("unix", "windows", "other")
    )
    assert unix == windows != other


def test_reading_writes_nothing(copy: Path) -> None:
    before = {path: path.read_bytes() for path in copy.rglob("*") if path.is_file()}
    assert build.build(copy) == saved()
    assert {path: path.read_bytes() for path in copy.rglob("*") if path.is_file()} == before


@pytest.mark.parametrize(
    ("source", "path", "part"),
    [
        (
            KNOWN_SOURCES[0],
            ("secondary", "ours_minus_theirs", CAUTION, REMINDERS, "by_set_minor"),
            "ten_known_sets",
        ),
        (SMALL_SOURCES[0], ("comparisons", PRODUCT, "totals", "messages_after_end"), "small_run"),
        (LEARNED, ("value_against_todays_product_minor",), "choice_of_the_step"),
    ],
)
def test_another_number_in_a_file_gives_another_number_on_the_sheet(
    copy: Path, source: str, path: tuple[str, ...], part: str
) -> None:
    """So no number is typed by hand. The other parts stay as they are."""
    new: Any = {
        "ten_known_sets": {f"set {number}": 10 for number in range(10)},
        "small_run": 77,
        "choice_of_the_step": [1, 2, 3],
    }[part]
    change(copy, source, *path, to=new)
    found, known = build.build(copy), saved()
    assert found[part] != known[part]
    if part == "ten_known_sets":
        row = found[part]["difference_of_reclaimrail_against"]["simple_reminders"]
        assert row["average_per_set_minor"] == 10 and row["sets_better"] == 10
    if part == "small_run":
        assert found[part]["against_us"]["messages_after_the_end_of_the_purchase"] == 77
    others = {"ten_known_sets", "small_run", "choice_of_the_step"} - {part}
    assert all(found[other] == known[other] for other in others)


def test_the_ranges_are_those_that_the_runs_saved_or_the_plan_published() -> None:
    small = json.loads((API / SMALL_SOURCES[0]).read_text(encoding="utf-8"))["comparisons"]
    for arm, row in saved()["small_run"]["every_saved_approach_against_doing_nothing"].items():
        range_ = small[arm]["extra_net_range_minor"]
        assert row["average_per_set_minor"] == range_["average_per_set"]
        assert row["range_95_percent_minor"] == [range_["low"], range_["high"]]
    # EFF-08 in the matrix: Rs -12,436 a set, range -27,405 to +2,533. The table value for ten sets
    # has two digits less here, so the last rupee may differ.
    row = saved()["ten_known_sets"]["difference_of_reclaimrail_against"]["simple_reminders"]
    assert row["average_per_set_minor"] // 100 == -12437  # rounded down, -12,436.01
    low, high = (value / 100 for value in row["range_95_percent_minor"])
    assert low == pytest.approx(-27405, abs=2) and high == pytest.approx(2533, abs=2)


def test_what_speaks_against_us_is_on_the_sheet() -> None:
    known, small = saved()["ten_known_sets"], saved()["small_run"]
    against = known["against_us"]
    assert against["less_than_simple_reminders_in_all_sets_minor"] < 0
    assert against["sets_worse_than_simple_reminders"] > known["sets"] / 2
    assert against["tasks_for_a_person"] > against["tasks_for_a_person_with_simple_reminders"]
    assert against["messages_after_a_payment"] > 0
    prices = known["assumptions"]["money_after_costs_at_the_highest_saved_prices_of_harm_minor"]
    assert prices[CAUTION] < prices[REMINDERS]
    assert small["against_us"]["messages_after_the_end_of_the_purchase"] > 0
    assert small["against_us"]["comparisons_whose_range_holds_zero"] == 3
    assert saved()["choice_of_the_step"]["EFF-03"]["met"] is False


def test_the_sheet_claims_no_gain_from_few_sets_and_adds_nothing_up() -> None:
    found = saved()
    rows: list[dict[str, Any]] = []

    def look(value: Any) -> None:
        if isinstance(value, dict):
            if "said" in value:
                rows.append(value)
            for item in value.values():
                look(item)

    look(found)
    assert len(rows) == 7
    for row in rows:
        low, high = row["range_95_percent_minor"]
        if row["sets"] < 10:
            assert row["said"] == "too few sets to decide anything"
        elif low <= 0 <= high:
            assert row["said"] == "no clear difference shown"
    # No number stands outside the part of its own simulation.
    beside = {
        name: value for name, value in found.items() if name not in {"label", "how_to_read_it"}
    }
    for part in ("ten_known_sets", "small_run", "choice_of_the_step"):
        assert beside.pop(part)["kind"].startswith("SIMULATION")
    assert not re.search(r"\d{3,}", json.dumps(beside))


def test_the_sheet_does_not_speak_for_todays_product() -> None:
    now = fingerprint()["whole_product_sha256"]
    for part in ("ten_known_sets", "small_run"):
        version = saved()[part]["version"]
        assert version["is_todays_product"] is False and version["product_sha256"] != now
        assert version["product_sha256"][:12] in saved()["label"]
    assert saved()["label"].endswith("nothing was run")
    assert NOT_MEASURED in saved()["unproven"].values()
    assert saved()["ten_known_sets"]["results"][CAUTION]["gross_recovery_minor"] == NOT_MEASURED


def test_rivals_of_another_run_are_refused(copy: Path) -> None:
    change(copy, RIVALS, "candidates", REMINDERS, "all_sets", "net_minor", to=1)
    with pytest.raises(ValueError, match="do not hold the same run"):
        build.build(copy)
    assert build.small_run(copy)["results"][NOBODY]["gross_recovery_minor"] == 0


def test_the_readme_beside_the_sheet_names_the_same_numbers() -> None:
    text = " ".join(EVIDENCE.with_name("README.md").read_text(encoding="utf-8").split())
    known = saved()["ten_known_sets"]
    minus = known["difference_of_reclaimrail_against"]

    def rupees(minor: int) -> str:
        return f"{round(minor / 100):+,}"

    simple, nothing = minus["simple_reminders"], minus["doing_nothing"]
    assert f"Rs {rupees(-simple['average_per_set_minor'])[1:]} a set **less**" in text
    assert " to ".join(map(rupees, simple["range_95_percent_minor"])) in text
    assert f"worse in {simple['sets_worse']} of {simple['sets']} sets" in text
    assert f"Rs {rupees(nothing['average_per_set_minor'])[1:]} a set more" in text
    range_ = " to ".join(map(rupees, nothing["range_95_percent_minor"])).replace("+", "")
    assert f"range {range_}" in text
    tasks = known["against_us"]
    ours, theirs = (known["results"][name]["customers"] for name in (CAUTION, REMINDERS))
    assert (
        f"{tasks['tasks_for_a_person']} tasks for a person against "
        f"{tasks['tasks_for_a_person_with_simple_reminders']}. "
        f"{ours['messages_after_a_payment']} messages after a payment against "
        f"{theirs['messages_after_a_payment']}."
    ) in text
