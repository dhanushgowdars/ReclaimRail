"""The saved numbers follow from the saved logs, and reading them opens and changes nothing."""

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from app.simulation.final import T_95
from studies.effectiveness_readiness import build
from studies.effectiveness_readiness.build import (
    API,
    NOTHING,
    PRODUCT,
    REMINDERS,
    SAVED,
    SOURCES,
    chances,
    sets_needed,
)

README = SAVED.with_name("README.md")


@pytest.fixture(scope="module")
def saved() -> dict[str, Any]:
    found: dict[str, Any] = json.loads(SAVED.read_text(encoding="utf-8"))
    return found


@pytest.fixture(scope="module")
def arms() -> build.Arms:
    return build.ten_sets()


def test_the_numbers_follow_from_a_copy_and_reading_writes_nothing(
    saved: dict[str, Any], tmp_path: Path
) -> None:
    for source in SOURCES:
        (tmp_path / source).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(API / source, tmp_path / source)
    before = {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    assert build.build(tmp_path) == saved
    assert {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()} == before


def test_the_final_evaluation_is_no_source_and_still_has_no_result() -> None:
    assert not [source for source in SOURCES if "/final/" in source]
    assert [path.name for path in (API / "app/simulation/results/final").iterdir()] == ["lock.json"]


def test_clear_and_unclear_failures_add_up_to_everything(arms: build.Arms) -> None:
    whole, first, second = (
        build.per_set(arms[PRODUCT], arms[REMINDERS], keep)
        for keep in (build._everything, build.clear, build.unclear)
    )
    assert whole == pytest.approx([a + b for a, b in zip(first, second, strict=True)])


def test_the_whole_difference_is_the_published_one(saved: dict[str, Any]) -> None:
    """EFF-08 in the matrix: Rs -12,436 and Rs +24,020 a set. The ranges there were rounded."""
    known = json.loads(
        (API / "app/simulation/results/classification/results.json").read_text(encoding="utf-8")
    )["secondary"]["ours_minus_theirs"][PRODUCT]
    for rival, row in (
        (REMINDERS, saved["ten_sets_against_reminders"]["the product of the lock (24 December)"]),
        (NOTHING, saved["against_doing_nothing"]),
    ):
        assert row["all"]["average"] == round(known[rival]["total_minor"] / 1000)


def test_the_tasks_are_the_published_ones(saved: dict[str, Any]) -> None:
    work = saved["work"]
    assert (work["tasks"]["all"], work["minutes"]["all"]) == (499, 1328)
    assert work["approvals"]["the customer had left"] == 360
    assert saved["safety_and_work"]["tasks_for_a_person"]["product"] == 499


def test_without_an_effect_the_evaluation_seldom_says_there_is_one() -> None:
    """Else the chances of 2.6 would be worked out with a wrong range."""
    found = chances(0, 1000, 10, T_95, known=True)
    assert found["no clear difference"] in range(94, 97)
    assert abs(found["better"] - found["worse"]) <= 1


def test_an_effect_against_us_has_no_number_of_sets() -> None:
    assert sets_needed(-5, 10) is None
    assert sets_needed(10, 10) == 8


def test_two_approaches_with_other_sets_are_not_compared(arms: build.Arms) -> None:
    fewer = dict(list(arms[REMINDERS].items())[:9])
    with pytest.raises(ValueError, match="same sets"):
        build.per_set(arms[PRODUCT], fewer)


def test_the_page_shows_the_saved_numbers(saved: dict[str, Any]) -> None:
    page = README.read_text(encoding="utf-8")
    rows = [
        row[part]
        for row in saved["ten_sets_against_reminders"].values()
        for part in ("all", "clear", "unclear")
    ]
    rows += [row["all"] for row in saved["five_older_sets_against_reminders"].values()]
    rows += [*saved["after_a_clear_failure"].values(), saved["put_together_never_played"]]
    rows.append(saved["against_doing_nothing"]["all"])
    missing = [f"{row['average']:+,}" for row in rows if f"{row['average']:+,}" not in page]
    assert missing == []
