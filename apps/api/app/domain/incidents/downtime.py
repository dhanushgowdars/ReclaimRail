"""What the payment provider itself says about an outage, and which payments it concerns.

A notice is a fact about a bank, a card network or a UPI app. That one payment failed because of
it stays a conclusion of ours. Nothing here says whether money moved, and nothing here pauses or
releases a recovery.

Notices arrive late, twice, in the wrong order, or never. So the record of one downtime is the same
whatever the order of the notices was, and silence never keeps an outage alive for ever: a notice
that was not confirmed for a while is shown as unconfirmed and no longer counts.
"""

from collections.abc import Mapping
from dataclasses import dataclass, fields, replace
from datetime import datetime, timedelta
from enum import StrEnum
from types import MappingProxyType
from typing import Final

# Three reads at the normal pace. A start value, not measured.
CONFIRMED_FOR: Final = timedelta(minutes=15)
EVERY: Final = "all"


class DowntimeStatus(StrEnum):
    SCHEDULED = "scheduled"
    STARTED = "started"
    UPDATED = "updated"
    RESOLVED = "resolved"
    CANCELLED = "cancelled"


class DowntimeSeverity(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class NoticeOrigin(StrEnum):
    """Never mixed up in a record, a log or on a page."""

    PROVIDER_LIVE = "provider_live"
    # From the provider's own simulator or with a test key. No statement about a real bank.
    PROVIDER_TEST_MODE = "provider_test_mode"
    # A documented payload that we played ourselves.
    REPLAY = "replay"


NOTICE_LABELS: Final[Mapping[NoticeOrigin, str]] = MappingProxyType(
    {
        NoticeOrigin.PROVIDER_LIVE: "Razorpay's own notice of an outage",
        NoticeOrigin.PROVIDER_TEST_MODE: "TEST MODE: a notice that says nothing about a real bank",
        NoticeOrigin.REPLAY: "REPLAY: a documented notice that we played ourselves",
    }
)


class DowntimeState(StrEnum):
    PLANNED = "planned"
    ACTIVE = "active"
    # Nobody confirmed it lately. It counts for nothing, and it is not called over either.
    UNCONFIRMED = "unconfirmed"
    ENDED = "ended"


_TERMINAL: Final = frozenset({DowntimeStatus.RESOLVED, DowntimeStatus.CANCELLED})
_STATUS_ORDER: Final = tuple(DowntimeStatus)
_SEVERITY_ORDER: Final = tuple(DowntimeSeverity)


@dataclass(frozen=True, slots=True)
class Instrument:
    """What is affected inside a method. All words are lower case. ``None``: not named."""

    bank: str | None = None
    issuer: str | None = None
    network: str | None = None
    card_type: str | None = None
    # Only the part behind the @. The part before it belongs to a customer.
    vpa_handle: str | None = None
    psp: str | None = None
    flow: str | None = None

    @property
    def named(self) -> Mapping[str, str]:
        found = {item.name: getattr(self, item.name) for item in fields(self)}
        return {name: value for name, value in found.items() if value not in {None, EVERY}}

    @property
    def bank_code(self) -> str | None:
        return self.bank or self.issuer


@dataclass(frozen=True, slots=True)
class ProviderDowntime:
    downtime_id: str
    method: str
    instrument: Instrument
    status: DowntimeStatus
    severity: DowntimeSeverity
    scheduled: bool
    begins_at: datetime
    # Unknown while an unplanned downtime goes on.
    ends_at: datetime | None
    # The provider's own clock. It decides which notice is newer.
    updated_at: datetime
    # When the provider last told us that this is so.
    confirmed_at: datetime
    origin: NoticeOrigin
    account_id: str | None = None
    # Fields of the notice that we do not know. They narrow it in a way we cannot check.
    unknown_fields: tuple[str, ...] = ()
    # The provider answered, and it neither lists the downtime nor knows its ID any more. The
    # exact end is unknown. We only know that it was there at ``confirmed_at``.
    gone_at: datetime | None = None
    # Every severity that we heard of, with the provider's time of it. A later change must not
    # rewrite how bad it was when a payment was made.
    severities: tuple[tuple[datetime, DowntimeSeverity], ...] = ()

    def __post_init__(self) -> None:
        if not self.severities:
            object.__setattr__(self, "severities", ((self.updated_at, self.severity),))
        for moment in (
            self.begins_at,
            self.ends_at,
            self.updated_at,
            self.confirmed_at,
            self.gone_at,
        ):
            if moment is not None and moment.utcoffset() is None:
                raise ValueError("A downtime needs times with a time zone")
        if not self.downtime_id or not self.method:
            raise ValueError("A downtime has an ID and a method")

    @property
    def ended(self) -> bool:
        return self.status in _TERMINAL or self.gone_at is not None

    @property
    def evidence_id(self) -> str:
        return f"downtime:{self.downtime_id}:{int(self.updated_at.timestamp())}"

    def _confirmed_until(self) -> datetime:
        return self.confirmed_at + CONFIRMED_FOR

    def state_at(self, now: datetime) -> DowntimeState:
        """For decisions about now."""
        if self.ended:
            return DowntimeState.ENDED
        if self.status is DowntimeStatus.SCHEDULED:
            # Its start was never confirmed. A planned time is no proof that it began.
            return DowntimeState.PLANNED if now < self.begins_at else DowntimeState.UNCONFIRMED
        if now > self._confirmed_until():
            return DowntimeState.UNCONFIRMED
        if self.ends_at is not None and now >= self.ends_at > self.confirmed_at:
            return DowntimeState.UNCONFIRMED
        return DowntimeState.ACTIVE

    def covers(self, moment: datetime) -> bool:
        """For questions about the past: was it going on then, as far as the provider said?"""
        if self.status in {DowntimeStatus.SCHEDULED, DowntimeStatus.CANCELLED}:
            return False
        if self.status is DowntimeStatus.RESOLVED:
            last = self.ends_at or self.updated_at
        elif self.gone_at is not None:
            last = self.confirmed_at
        else:
            last = self._confirmed_until()
            if self.ends_at is not None and self.ends_at > self.confirmed_at:
                last = min(last, self.ends_at)
        return self.begins_at <= moment <= last

    def severity_at(self, moment: datetime) -> DowntimeSeverity:
        """As it was then. Before the first notice that we have, the first one counts."""
        until_then = [item for item in self.severities if item[0] <= moment]
        return (until_then or self.severities[:1])[-1][1]


class NoticeEffect(StrEnum):
    NEW = "new"
    CHANGED = "changed"
    # The same again. Only the time of the last confirmation moved.
    CONFIRMED = "confirmed"
    # It holds nothing that we did not know.
    IGNORED = "ignored"


def _order(item: ProviderDowntime) -> tuple[bool, datetime, int, int, str, str]:
    """Which of two notices counts. It does not depend on which one came first."""
    return (
        item.status in _TERMINAL,
        item.updated_at,
        _STATUS_ORDER.index(item.status),
        _SEVERITY_ORDER.index(item.severity),
        item.ends_at.isoformat() if item.ends_at is not None else "",
        # Only so that two notices never tie: then the one that came last would win.
        repr((item.begins_at, item.method, item.instrument, item.unknown_fields, item.scheduled)),
    )


def apply_notice(
    known: ProviderDowntime | None, heard: ProviderDowntime
) -> tuple[ProviderDowntime, NoticeEffect]:
    """The record after one more notice. The caller holds the lock of the downtime."""
    if known is None:
        return heard, NoticeEffect.NEW
    if (known.downtime_id, known.account_id, known.origin) != (
        heard.downtime_id,
        heard.account_id,
        heard.origin,
    ):
        raise ValueError("A notice belongs to one downtime, one shop and one origin")
    # Every part below is a largest value or a union, so the order of the notices never matters.
    newest = max(known, heard, key=_order)
    confirmed_at = max(known.confirmed_at, heard.confirmed_at)
    gone_at = max(filter(None, (known.gone_at, heard.gone_at)), default=None)
    if newest.status in _TERMINAL or (gone_at is not None and confirmed_at > gone_at):
        # The provider named an end, or it confirmed the downtime again after it was missing.
        gone_at = None
    severities = tuple(
        sorted(
            {*known.severities, *heard.severities},
            key=lambda item: (item[0], _SEVERITY_ORDER.index(item[1])),
        )
    )
    new = replace(newest, confirmed_at=confirmed_at, gone_at=gone_at, severities=severities)
    if new == known:
        return known, NoticeEffect.IGNORED
    same = replace(new, confirmed_at=known.confirmed_at) == known
    return new, NoticeEffect.CONFIRMED if same else NoticeEffect.CHANGED


def not_known_any_more(known: ProviderDowntime, *, asked_at: datetime) -> ProviderDowntime:
    """Only after an answer of the provider. Silence is never a reason for this."""
    return known if known.ended else replace(known, gone_at=asked_at)


@dataclass(frozen=True, slots=True)
class PaymentRail:
    """Which way one payment took. The same words as in ``Instrument``."""

    method: str | None = None
    instrument: Instrument = Instrument()
    account_id: str | None = None
    # Made up by our own tests or by a replay.
    simulated: bool = False


# Only what the provider documents. Another app's handles are not listed there.
HANDLES_OF_APP: Final[Mapping[str, frozenset[str]]] = MappingProxyType(
    {"google_pay": frozenset({"oksbi", "okhdfcbank", "okicici", "okaxis"})}
)


class Match(StrEnum):
    SAME_INSTRUMENT = "same_instrument"
    # The method fits and nothing contradicts, but the payment does not tell enough.
    NOT_SURE = "not_sure"
    NONE = "none"


def _app_of(handle: str) -> str | None:
    return next((app for app, handles in HANDLES_OF_APP.items() if handle in handles), None)


def match_payment(downtime: ProviderDowntime, rail: PaymentRail) -> tuple[Match, tuple[str, ...]]:
    """Whether a downtime concerns this way to pay, and which fields we could not compare.

    The time is not looked at here. One shop's notice never reaches another shop, and a replayed
    notice never reaches a real payment.
    """
    if not rail.method or rail.method.strip().casefold() != downtime.method:
        return Match.NONE, ()
    if downtime.account_id and rail.account_id and downtime.account_id != rail.account_id:
        return Match.NONE, ()
    if downtime.origin is NoticeOrigin.REPLAY and not rail.simulated:
        return Match.NONE, ()
    paid_with = rail.instrument
    missing = list(downtime.unknown_fields)
    for name, down in downtime.instrument.named.items():
        used = getattr(paid_with, name)
        if name == "psp":
            app = _app_of(paid_with.vpa_handle) if paid_with.vpa_handle else None
            used = used or app
            if used is None and down in HANDLES_OF_APP and paid_with.vpa_handle:
                # All handles of this app are documented, and this is none of them.
                return Match.NONE, ()
        if used is None:
            missing.append(name)
        elif used != down:
            return Match.NONE, ()
    return (Match.NOT_SURE if missing else Match.SAME_INSTRUMENT), tuple(sorted(missing))
