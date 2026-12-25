"""When a shop's customers may be written to: time zones, date lines, summer time, settings."""

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from app.core.config import Settings, get_settings
from app.domain.recovery import (
    DEFAULT_REMINDER_POLICY,
    ContactHours,
    ContactHoursPolicy,
    first_reminder_time,
)

INDIA = ContactHours()
BERLIN = ContactHours("Europe/Berlin")
NEW_YORK = ContactHours("America/New_York")


def utc(day: int, hour: int, minute: int = 0, month: int = 12) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=UTC)


@pytest.mark.parametrize(
    ("moment", "opens"),
    [
        (utc(25, 3, 29), utc(25, 3, 30)),  # 08:59 in India
        (utc(25, 3, 30), utc(25, 3, 30)),  # 09:00, open
        (utc(25, 15, 29), utc(25, 15, 29)),  # 20:59, still open
        (utc(25, 15, 30), utc(26, 3, 30)),  # 21:00, tomorrow
        (utc(25, 18, 29), utc(26, 3, 30)),  # 23:59, still the 25th there
        (utc(25, 18, 30), utc(26, 3, 30)),  # 00:00 on the 26th: the same morning
        (utc(31, 20, 0), utc(1, 3, 30, month=1).replace(year=2027)),  # a new year
    ],
)
def test_the_default_hours_in_india(moment: datetime, opens: datetime) -> None:
    assert INDIA.next_open(moment) == opens
    assert INDIA.is_open(moment) == (moment == opens)
    assert INDIA.next_open(moment).tzinfo is UTC


def test_the_same_moment_is_day_for_one_shop_and_night_for_another() -> None:
    policy = ContactHoursPolicy(shops={"acc_ny": NEW_YORK})
    moment = utc(25, 15)  # 20:30 in India and 10:00 in New York.
    assert (policy.of("acc_other").is_open(moment), policy.of("acc_ny").is_open(moment)) == (
        True,
        True,
    )
    assert not policy.of("acc_other").is_open(moment + timedelta(hours=1))
    assert policy.of("acc_ny").is_open(moment + timedelta(hours=1))
    assert policy.of(None) == INDIA


@pytest.mark.parametrize(
    ("evening", "opens"),
    [
        # Clocks go forward on 29 March 2026 and back on 25 October 2026.
        (datetime(2026, 3, 28, 21, 0, tzinfo=UTC), datetime(2026, 3, 29, 7, 0, tzinfo=UTC)),
        (datetime(2026, 10, 24, 20, 0, tzinfo=UTC), datetime(2026, 10, 25, 8, 0, tzinfo=UTC)),
    ],
)
def test_nine_in_the_morning_stays_nine_when_the_clocks_change(
    evening: datetime, opens: datetime
) -> None:
    assert BERLIN.next_open(evening) == opens


def test_an_opening_hour_that_the_clocks_skip_becomes_a_real_moment() -> None:
    hours = ContactHours("Europe/Berlin", 2, 21)
    opens = hours.next_open(datetime(2026, 3, 29, 0, 30, tzinfo=UTC))
    assert opens == datetime(2026, 3, 29, 1, 0, tzinfo=UTC)
    assert hours.is_open(opens)


@pytest.mark.parametrize("hours", [(21, 9), (9, 9), (-1, 9), (9, 25)])
def test_impossible_hours_are_refused(hours: tuple[int, int]) -> None:
    with pytest.raises(ValueError, match="range"):
        ContactHours("Asia/Kolkata", *hours)


@pytest.mark.parametrize("name", ["", "Mars/Base", "../etc/passwd", "+05:30"])
def test_an_unknown_time_zone_is_refused(name: str) -> None:
    with pytest.raises(ValueError, match="time zone"):
        ContactHours(name)


def test_the_reminder_keeps_the_hours_of_its_shop() -> None:
    sent = utc(25, 14)  # The reminder is due at 20:00 UTC, 15:00 in New York and night in India.
    assert first_reminder_time(sent) == utc(26, 3, 30)
    assert first_reminder_time(sent, DEFAULT_REMINDER_POLICY.within(NEW_YORK)) == utc(25, 20)


def settings(**changes: object) -> Settings:
    return Settings.model_validate(get_settings().model_dump() | changes)


def test_a_shop_overrides_only_what_it_names() -> None:
    policy = settings(
        contact_hours_start=8, merchant_contact_hours={"acc_1": {"timezone": "Asia/Dubai"}}
    ).contact_hours
    assert policy.of("acc_1") == ContactHours("Asia/Dubai", 8, 21)
    assert policy.of("acc_2") == ContactHours("Asia/Kolkata", 8, 21)


@pytest.mark.parametrize(
    "changes",
    [
        {"contact_hours_timezone": "Nowhere/City"},
        {"contact_hours_start": 21},
        {"merchant_contact_hours": {"acc_1": {"timezone": "Nowhere/City"}}},
        {"merchant_contact_hours": {"acc_1": {"latest_hour": 9}}},
        {"merchant_contact_hours": {"acc_1": {"always": True}}},
        {"merchant_contact_hours": {" ": {}}},
    ],
)
def test_wrong_hours_stop_the_start_of_the_product(changes: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        settings(**changes)
