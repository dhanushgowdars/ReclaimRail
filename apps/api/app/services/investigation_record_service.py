"""Reads complete investigations of one recovery case, for people and later for receipts.

Every accepted and refused part is returned. Nothing is recalculated: an investigation is shown
as it was stored, also when the purchase changed afterwards.
"""

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Protocol, TypeVar
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.investigation import (
    RecoveryInvestigationAdvice,
    RecoveryInvestigationFinding,
    RecoveryInvestigationGap,
    RecoveryInvestigationProviderAttempt,
    RecoveryInvestigationSession,
    RecoveryInvestigationStep,
)
from app.db.models.recovery import RecoveryCase

MAXIMUM_INVESTIGATIONS = 20


class InvestigationCaseNotFoundError(LookupError):
    pass


@dataclass(frozen=True, slots=True)
class InvestigationRecord:
    session: RecoveryInvestigationSession
    lookups: tuple[RecoveryInvestigationStep, ...]
    model_calls: tuple[RecoveryInvestigationProviderAttempt, ...]
    gaps: tuple[RecoveryInvestigationGap, ...]
    findings: tuple[RecoveryInvestigationFinding, ...]
    rules_advice: tuple[RecoveryInvestigationAdvice, ...]
    model_advice: tuple[RecoveryInvestigationAdvice, ...]


class _OfSession(Protocol):
    @property
    def session_id(self) -> UUID: ...


_Row = TypeVar("_Row", bound=_OfSession)


def _by_session(rows: Iterable[_Row]) -> Mapping[UUID, list[_Row]]:
    grouped: dict[UUID, list[_Row]] = defaultdict(list)
    for row in rows:
        grouped[row.session_id].append(row)
    return grouped


async def load_investigations(
    session: AsyncSession, *, recovery_case_id: UUID
) -> tuple[InvestigationRecord, ...]:
    """The newest first."""
    if await session.get(RecoveryCase, recovery_case_id) is None:
        raise InvestigationCaseNotFoundError(str(recovery_case_id))
    records = tuple(
        await session.scalars(
            select(RecoveryInvestigationSession)
            .where(RecoveryInvestigationSession.recovery_case_id == recovery_case_id)
            .order_by(
                RecoveryInvestigationSession.started_at.desc(), RecoveryInvestigationSession.id
            )
            .limit(MAXIMUM_INVESTIGATIONS),
        ),
    )
    ids = [record.id for record in records]
    steps, attempts = RecoveryInvestigationStep, RecoveryInvestigationProviderAttempt
    gaps, findings = RecoveryInvestigationGap, RecoveryInvestigationFinding
    advice = RecoveryInvestigationAdvice
    lookups = _by_session(
        await session.scalars(
            select(steps).where(steps.session_id.in_(ids)).order_by(steps.sequence_number)
        )
    )
    calls = _by_session(
        await session.scalars(
            select(attempts).where(attempts.session_id.in_(ids)).order_by(attempts.sequence_number)
        )
    )
    found_gaps = _by_session(
        await session.scalars(select(gaps).where(gaps.session_id.in_(ids)).order_by(gaps.position))
    )
    checked = _by_session(
        await session.scalars(
            select(findings).where(findings.session_id.in_(ids)).order_by(findings.position)
        )
    )
    advised = _by_session(
        await session.scalars(
            select(advice).where(advice.session_id.in_(ids)).order_by(advice.position)
        )
    )
    return tuple(
        InvestigationRecord(
            session=record,
            lookups=tuple(lookups.get(record.id, ())),
            model_calls=tuple(calls.get(record.id, ())),
            gaps=tuple(found_gaps.get(record.id, ())),
            findings=tuple(checked.get(record.id, ())),
            rules_advice=tuple(a for a in advised.get(record.id, ()) if a.source == "rules"),
            model_advice=tuple(a for a in advised.get(record.id, ()) if a.source == "model"),
        )
        for record in records
    )
