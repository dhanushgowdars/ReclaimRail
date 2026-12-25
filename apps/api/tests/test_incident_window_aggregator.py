from datetime import UTC, datetime, timedelta

import pytest

from app.services.incident_window_aggregator import (
    plan_windows,
    resolve_latest_closed_window_end,
)

WINDOW_END = datetime(
    2026,
    8,
    24,
    10,
    0,
    tzinfo=UTC,
)


def test_resolves_latest_closed_five_minute_window() -> None:
    reference_time = datetime(
        2026,
        8,
        24,
        10,
        7,
        59,
        tzinfo=UTC,
    )

    result = resolve_latest_closed_window_end(
        reference_time,
    )

    assert result == datetime(
        2026,
        8,
        24,
        10,
        5,
        tzinfo=UTC,
    )


def test_rejects_naive_reference_time() -> None:
    with pytest.raises(
        ValueError,
        match="timezone-aware",
    ):
        resolve_latest_closed_window_end(
            datetime(2026, 8, 24, 10, 7),
        )


def test_windows_touch_but_do_not_overlap() -> None:
    plan = plan_windows(WINDOW_END + timedelta(seconds=59), baseline_window_count=2)

    assert plan.start == WINDOW_END - timedelta(minutes=15)
    assert plan.index(plan.start) == 0
    assert plan.index(WINDOW_END - timedelta(minutes=5)) == plan.current == 2
    assert plan.index(WINDOW_END - timedelta(microseconds=1)) == 2
    assert plan.index(WINDOW_END) is None
    assert plan.index(plan.start - timedelta(microseconds=1)) is None


@pytest.mark.parametrize(
    ("size", "windows"),
    [(timedelta(0), 2), (timedelta(seconds=1.5), 2), (timedelta(minutes=5), 0)],
)
def test_rejects_a_plan_that_cannot_be_cut_into_windows(size: timedelta, windows: int) -> None:
    with pytest.raises(ValueError):
        plan_windows(WINDOW_END, window_size=size, baseline_window_count=windows)
