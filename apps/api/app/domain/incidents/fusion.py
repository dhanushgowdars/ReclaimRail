"""The provider's notice and our own measurement of the same outage, side by side.

A notice knows of an outage before our shop has enough failed payments to see it. Our own detector
sees an outage that nobody announced, and one that goes on after the provider called it over. So
neither replaces the other: every outage says which of the two it comes from.

This is information. It pauses nothing and releases nothing.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from app.domain.incidents.detector import IncidentSeverity
from app.domain.incidents.downtime import (
    DowntimeSeverity,
    DowntimeState,
    DowntimeStatus,
    NoticeOrigin,
    ProviderDowntime,
)
from app.domain.incidents.lifecycle import EvidenceKind


@dataclass(frozen=True, slots=True)
class OwnSignal:
    """An outage that our detector measured and that still counts."""

    incident_id: str
    # None: every method.
    method: str | None
    # None: the whole method.
    bank: str | None
    severity: IncidentSeverity
    evidence_kind: EvidenceKind
    first_seen_at: datetime
    last_seen_at: datetime
    account_id: str | None = None


class OutageBasis(StrEnum):
    PROVIDER_NOTICE = "provider_notice"
    OWN_PAYMENTS = "own_payments"
    BOTH = "both"


@dataclass(frozen=True, slots=True)
class FusedOutage:
    """One outage. The two severities stay apart: they measure different things."""

    basis: OutageBasis
    begins_at: datetime
    notice: ProviderDowntime | None = None
    own: OwnSignal | None = None
    # The provider says that it is over or does not confirm it any more. Our payments still fail.
    notice_over_but_own_continues: bool = False

    def __post_init__(self) -> None:
        both = self.notice is not None and self.own is not None
        expected = {
            OutageBasis.BOTH: both and not self.notice_over_but_own_continues,
            OutageBasis.PROVIDER_NOTICE: self.notice is not None and self.own is None,
            OutageBasis.OWN_PAYMENTS: self.own is not None
            and (self.notice is None or self.notice_over_but_own_continues),
        }
        if not expected[self.basis]:
            raise ValueError("An outage names exactly the sources it comes from")

    @property
    def notice_severity(self) -> DowntimeSeverity | None:
        return self.notice.severity if self.notice is not None else None

    @property
    def own_severity(self) -> IncidentSeverity | None:
        return self.own.severity if self.own is not None else None


def same_outage(notice: ProviderDowntime, own: OwnSignal) -> bool:
    """The same method and the same bank, or the whole method in both.

    A bank that is down does not explain a whole method, and the other way round. Invented
    payments only ever meet a replayed notice, and a real measurement never does.
    """
    if notice.account_id and own.account_id and notice.account_id != own.account_id:
        return False
    if (notice.origin is NoticeOrigin.REPLAY) != (
        own.evidence_kind in {EvidenceKind.SIMULATED_EVENTS, EvidenceKind.DRILL}
    ):
        return False
    if own.method != notice.method or notice.unknown_fields:
        return False
    named = dict(notice.instrument.named)
    bank = named.pop("bank", None) or named.pop("issuer", None)
    # Our detector does not separate networks, apps or card types.
    return not named and bank == own.bank


def _name(notice: ProviderDowntime) -> tuple[str | None, NoticeOrigin, str]:
    return notice.account_id, notice.origin, notice.downtime_id


def _last_known(notice: ProviderDowntime) -> datetime:
    """Until when the provider said that it goes on."""
    if notice.status is DowntimeStatus.RESOLVED:
        return notice.ends_at or notice.updated_at
    return notice.confirmed_at


def fuse(
    notices: Sequence[ProviderDowntime], own: Sequence[OwnSignal], *, now: datetime
) -> tuple[FusedOutage, ...]:
    """Every outage that counts now, each once, oldest first. A planned one is not one yet."""
    active = [item for item in notices if item.state_at(now) is DowntimeState.ACTIVE]
    # The newest first, so that "called over" means the last word of the provider.
    over = sorted(
        (
            item
            for item in notices
            if item.state_at(now) in {DowntimeState.ENDED, DowntimeState.UNCONFIRMED}
            # Of these two the provider never said that they began.
            and item.status not in {DowntimeStatus.SCHEDULED, DowntimeStatus.CANCELLED}
        ),
        key=lambda item: item.updated_at,
        reverse=True,
    )
    fused: list[FusedOutage] = []
    announced: set[tuple[str | None, NoticeOrigin, str]] = set()
    for signal in own:
        matching = [item for item in active if same_outage(item, signal)]
        announced.update(_name(item) for item in matching)
        if matching:
            notice = min(matching, key=lambda item: (item.begins_at, item.downtime_id))
            begins_at = min(notice.begins_at, signal.first_seen_at)
            fused.append(FusedOutage(OutageBasis.BOTH, begins_at, notice, signal))
            continue
        ended = next(
            (
                item
                for item in over
                if same_outage(item, signal)
                and item.begins_at <= signal.last_seen_at
                and signal.first_seen_at <= _last_known(item)
            ),
            None,
        )
        fused.append(
            FusedOutage(
                OutageBasis.OWN_PAYMENTS,
                signal.first_seen_at,
                ended,
                signal,
                notice_over_but_own_continues=ended is not None,
            )
        )
    fused.extend(
        FusedOutage(OutageBasis.PROVIDER_NOTICE, item.begins_at, item)
        for item in active
        if _name(item) not in announced
    )
    return tuple(sorted(fused, key=lambda item: item.begins_at))
