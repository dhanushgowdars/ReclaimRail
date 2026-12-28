"""Invented purchases with a failed payment. The customer's doings are drawn beforehand.

Every number here is an assumption of ours. None was measured at a shop.
"""

import random
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from enum import StrEnum
from typing import Final
from zoneinfo import ZoneInfo

START: Final = datetime(2026, 12, 7, tzinfo=UTC)
WATCHED: Final = timedelta(days=7)
KOLKATA: Final = ZoneInfo("Asia/Kolkata")
STEPS: Final = 6


class Place(StrEnum):
    KNOWN_ORDER = "known_order"
    # A second order that the shop never told us about.
    UNKNOWN_ORDER = "unknown_order"
    # Cash, or money sent to the shop directly.
    OUTSIDE = "outside_razorpay"


@dataclass(frozen=True, slots=True)
class Paid:
    at: datetime
    place: Place
    # When our records show it. None: never.
    known_at: datetime | None


@dataclass(frozen=True, slots=True)
class PromisedDay:
    said_at: datetime
    # From when on the pause has a day. Before that a person has to look.
    agreed_at: datetime
    # Opening of contact hours on the day.
    due_at: datetime


@dataclass(frozen=True, slots=True)
class InventedPurchase:
    number: int
    failed_at: datetime
    may_be_contacted: bool
    # What happens without any contact.
    pays_alone_at: datetime | None
    place: Place
    notice_after: timedelta | None
    pending_for: timedelta
    stops_at: datetime | None
    disputes_at: datetime | None
    promise: PromisedDay | None
    # Our checks at Razorpay fail in this time.
    checks_fail: tuple[datetime, datetime] | None
    # For the first, second, ... message: when the customer pays or says stop after it.
    pays_after_message: tuple[timedelta | None, ...]
    stops_after_message: tuple[timedelta | None, ...]
    says_paid_after: timedelta | None
    charge_works: tuple[bool, ...]
    acts_after: tuple[timedelta, ...]
    guard_is_down: tuple[bool, ...]
    # The product reads stops, disputes and days from words. It misses some of them.
    words_are_missed: bool = False

    @property
    def order_id(self) -> str:
        return f"order_invented_{self.number}"


def _hours(draw: random.Random, mean: float) -> timedelta:
    return timedelta(hours=draw.expovariate(1 / mean))


def _in_kolkata(day: datetime, hour: float) -> datetime:
    opening = datetime.combine(day.astimezone(KOLKATA).date(), time(0), KOLKATA)
    return (opening + timedelta(hours=hour)).astimezone(UTC)


def invent(seed: int, number: int) -> InventedPurchase:
    draw = random.Random(f"collect-guard-v1:{seed}:{number}")
    failed_at = START + timedelta(hours=draw.uniform(0, 24))
    pays_alone_at = failed_at + _hours(draw, 8) if draw.random() < 0.35 else None
    place = draw.choices(list(Place), weights=[85, 8, 7])[0]
    # Three of a hundred notices never arrive. The next check finds the payment then.
    notice_after = None if draw.random() < 0.03 else timedelta(seconds=draw.expovariate(1 / 20))
    pending_for = timedelta(minutes=draw.uniform(1, 30)) if draw.random() < 0.1 else timedelta(0)
    stops_at = failed_at + _hours(draw, 24) if draw.random() < 0.04 else None
    disputes_at = failed_at + _hours(draw, 24) if draw.random() < 0.02 else None
    promise = None
    promised, pays_on_day = draw.random() < 0.12, draw.random() < 0.6
    said_at = failed_at + _hours(draw, 6)
    days, hour = draw.randint(1, 4), draw.uniform(8, 22)
    agreed = said_at + (
        timedelta(0) if draw.random() < 0.7 else timedelta(hours=draw.uniform(1, 12))
    )
    if promised and (pays_alone_at is None or pays_alone_at > said_at):
        day = said_at + timedelta(days=days)
        promise = PromisedDay(said_at, agreed, _in_kolkata(day, 9))
        pays_alone_at = _in_kolkata(day, hour) if pays_on_day else None
    checks_fail = None
    if draw.random() < 0.1:
        begins = failed_at + timedelta(hours=draw.uniform(0, 72))
        checks_fail = (begins, begins + timedelta(hours=draw.uniform(1, 6)))
    return InventedPurchase(
        number=number,
        failed_at=failed_at,
        may_be_contacted=draw.random() < 0.85,
        pays_alone_at=pays_alone_at,
        place=place,
        notice_after=notice_after,
        pending_for=pending_for,
        stops_at=stops_at,
        disputes_at=disputes_at,
        promise=promise,
        checks_fail=checks_fail,
        pays_after_message=tuple(
            _hours(draw, 2) if draw.random() < 0.15 else None for _ in range(STEPS)
        ),
        stops_after_message=tuple(
            timedelta(minutes=draw.uniform(1, 60)) if draw.random() < 0.03 else None
            for _ in range(STEPS)
        ),
        says_paid_after=timedelta(minutes=draw.uniform(1, 60)) if draw.random() < 0.5 else None,
        charge_works=tuple(draw.random() < 0.4 for _ in range(STEPS)),
        acts_after=tuple(
            timedelta(
                seconds=draw.uniform(150, 600) if draw.random() < 0.05 else draw.uniform(1, 60)
            )
            for _ in range(200)
        ),
        guard_is_down=tuple(draw.random() < 0.01 for _ in range(200)),
        # Drawn apart, so that every other draw stays the one of the first run.
        words_are_missed=random.Random(f"collect-guard-v2:{seed}:{number}").random() < 0.1,
    )
