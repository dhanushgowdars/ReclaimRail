"""The frozen cases of EFF-01 and the labels of the documented reasons. Read only.

A file that does not have its recorded digest is refused, so nobody scores a changed set.
"""

import hashlib
import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict

from app.domain.incidents.downtime import (
    DowntimeSeverity,
    DowntimeStatus,
    Instrument,
    Match,
    NoticeOrigin,
    PaymentRail,
    ProviderDowntime,
    match_payment,
)
from app.domain.payments.diagnosis import FailureCause
from app.domain.payments.sequence import (
    Answer,
    Attempt,
    OrderRead,
    OutageThen,
    PaymentSequence,
    ProviderRead,
    Report,
)
from app.integrations.razorpay.downtimes import rail_of_payment

FOLDER: Final = Path(__file__).resolve().parents[3] / "benchmarks" / "diagnosis"
CASES: Final = "eff-01-v1"
REASONS: Final = "documented-reasons-v1"


class ChangedSetError(ValueError):
    pass


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class _Report(_Strict):
    id: str
    source: str
    minute: int
    error_code: str | None
    error_reason: str | None
    error_source: str | None
    error_step: str | None


class _Attempt(_Strict):
    label: str
    order: str
    method: str
    made_minute: int
    state: str
    provider_read: ProviderRead
    rail: dict[str, str]
    reports: tuple[_Report, ...]


class _Order(_Strict):
    label: str
    minute: int
    payments_read: bool


class _Downtime(_Strict):
    id: str
    method: str
    instrument: dict[str, str]
    severity: DowntimeSeverity
    status: DowntimeStatus
    begin_minute: int
    end_minute: int | None


class Expected(_Strict):
    answer: Answer
    causes: tuple[FailureCause, ...]
    best_single_cause: FailureCause | None
    why: str


class Case(_Strict):
    id: str
    situation: str
    story: str
    asked_at_minute: int
    attempts: tuple[_Attempt, ...]
    orders: tuple[_Order, ...]
    downtimes: tuple[_Downtime, ...]
    # Written down for the reader of the case. The diagnosis never gets it.
    not_shown: dict[str, object] | None
    expected: Expected


class Gates(_Strict):
    right_at_least: int
    of: int
    cannot_be_known_recognised_at_least: int
    cannot_be_known_cases: int
    invented_causes_at_most: int


class CaseSet(_Strict):
    version: Literal["eff-01-v1"]
    kind: str
    start: datetime
    question: str
    rules: tuple[str, ...]
    scoring: dict[str, object]
    cases: tuple[Case, ...]

    @property
    def gates(self) -> Gates:
        return Gates.model_validate(self.scoring["gates"])


class ReasonLabels(_Strict):
    version: Literal["documented-reasons-v1"]
    kind: str
    source: str
    question: str
    counts: dict[str, int]
    scoring: dict[str, object]
    reasons: dict[str, tuple[FailureCause, ...]]


def digest_of(name: str, folder: Path = FOLDER) -> str:
    return hashlib.sha256((folder / f"{name}.json").read_bytes()).hexdigest()


def _read(name: str, folder: Path) -> object:
    recorded = (folder / f"{name}.sha256").read_text("utf-8").split()[0]
    if digest_of(name, folder) != recorded:
        raise ChangedSetError(f"{name} is not the set that was frozen")
    return json.loads((folder / f"{name}.json").read_text("utf-8"))


def load_cases(folder: Path = FOLDER) -> CaseSet:
    return CaseSet.model_validate(_read(CASES, folder))


def load_reason_labels(folder: Path = FOLDER) -> ReasonLabels:
    return ReasonLabels.model_validate(_read(REASONS, folder))


def _rail(attempt: _Attempt) -> PaymentRail:
    """Through the same reading of a payment as in the product."""
    rail = attempt.rail
    return rail_of_payment(
        {
            "method": attempt.method,
            "bank": rail.get("bank"),
            "card": {
                "issuer": rail.get("issuer"),
                "network": rail.get("network"),
                "type": rail.get("card_type"),
            },
            "vpa": f"invented@{rail['vpa_handle']}" if "vpa_handle" in rail else None,
        },
        simulated=True,
    )


def sequence_of(case: Case, *, start: datetime) -> PaymentSequence:
    """The case as the rules see it. The expected answer is not in it."""

    def at(minute: int) -> datetime:
        return start + timedelta(minutes=minute)

    notices = [
        ProviderDowntime(
            downtime_id=item.id,
            method=item.method,
            instrument=Instrument(
                **{name: value.casefold() for name, value in item.instrument.items()}
            ),
            status=item.status,
            severity=item.severity,
            scheduled=False,
            begins_at=at(item.begin_minute),
            ends_at=at(item.end_minute) if item.end_minute is not None else None,
            updated_at=at(item.end_minute if item.end_minute is not None else item.begin_minute),
            confirmed_at=at(case.asked_at_minute),
            origin=NoticeOrigin.REPLAY,
        )
        for item in case.downtimes
    ]
    outages = []
    for attempt in case.attempts:
        for notice in notices:
            match, _ = match_payment(notice, _rail(attempt))
            if match is not Match.NONE and notice.covers(at(attempt.made_minute)):
                outages.append(
                    OutageThen(
                        evidence_id=f"{attempt.label}/{notice.downtime_id}",
                        attempt=attempt.label,
                        severity=notice.severity_at(at(attempt.made_minute)).value,
                        same_instrument=match is Match.SAME_INSTRUMENT,
                    )
                )
    return PaymentSequence(
        attempts=tuple(
            Attempt(
                label=item.label,
                made_at=at(item.made_minute),
                method=item.method,
                state=item.state,
                provider_read=item.provider_read,
                order=item.order,
                reports=tuple(
                    Report(
                        evidence_id=f"{item.label}/{report.id}",
                        source=report.source,
                        reported_at=at(report.minute),
                        error_code=report.error_code,
                        error_reason=report.error_reason,
                        error_source=report.error_source,
                        error_step=report.error_step,
                    )
                    for report in item.reports
                ),
            )
            for item in case.attempts
        ),
        orders=tuple(
            OrderRead(item.label, at(item.minute), item.payments_read) for item in case.orders
        ),
        outages=tuple(outages),
    )
