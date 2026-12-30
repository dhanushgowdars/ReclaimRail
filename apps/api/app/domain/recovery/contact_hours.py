"""At what time of day a shop's customers may be written to.

A provisional product policy, not a measured optimum: 09:00 to 21:00 in the shop's time zone. It
holds for the first message about a payment and for the one reminder. It never delays payment
checks, a customer's stop or a warning to the shop.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta
from typing import Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_TIMEZONE: Final = "Asia/Kolkata"


@dataclass(frozen=True, slots=True)
class ContactHours:
    timezone: str = DEFAULT_TIMEZONE
    # Local hours: from, up to. The end hour itself is outside.
    earliest_hour: int = 9
    latest_hour: int = 21

    def __post_init__(self) -> None:
        if not 0 <= self.earliest_hour < self.latest_hour <= 24:
            raise ValueError("Contact hours must be a range within one day")
        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError, OSError) as error:
            raise ValueError(f"Unknown time zone: {self.timezone!r}") from error

    def is_open(self, moment: datetime) -> bool:
        local = moment.astimezone(ZoneInfo(self.timezone))
        return self.earliest_hour <= local.hour < self.latest_hour

    def closes_at(self, moment: datetime) -> datetime | None:
        """The end of the hours that are open now. None: they never end. The end is outside."""
        if self.earliest_hour == 0 and self.latest_hour == 24:
            return None
        zone = ZoneInfo(self.timezone)
        day = moment.astimezone(zone).date() + timedelta(days=self.latest_hour // 24)
        closing = datetime.combine(day, time(self.latest_hour % 24), tzinfo=zone)
        return closing.astimezone(UTC).astimezone(moment.tzinfo)

    def next_open(self, moment: datetime) -> datetime:
        """The same moment when it is open, otherwise the next opening."""
        if self.is_open(moment):
            return moment
        zone = ZoneInfo(self.timezone)
        local = moment.astimezone(zone)
        # The next day on the calendar. With summer time a day can have 23 or 25 hours.
        day = local.date() + timedelta(days=1 if local.hour >= self.latest_hour else 0)
        opening = datetime.combine(day, time(self.earliest_hour), tzinfo=zone)
        # Through UTC, so that an hour which the clocks skip becomes a real one.
        return opening.astimezone(UTC).astimezone(moment.tzinfo)


@dataclass(frozen=True, slots=True)
class ContactHoursPolicy:
    """The hours for every shop. A shop without its own entry has the default."""

    default: ContactHours = field(default_factory=ContactHours)
    shops: Mapping[str, ContactHours] = field(default_factory=dict)
    # A link that ends sooner after the opening is of no use to the customer.
    minimum_link_time_left: timedelta = timedelta(hours=2)

    def of(self, account_id: str | None) -> ContactHours:
        return self.shops.get(account_id or "", self.default)
