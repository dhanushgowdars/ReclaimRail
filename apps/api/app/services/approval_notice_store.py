"""Keeps the second opinion about waiting steps, and the notices with their links, in PostgreSQL."""

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from datetime import datetime
from uuid import UUID

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models.approval_notice import ApprovalNoticeRecord, ExceptionShadowAnswer
from app.domain.exceptions.rules import ExceptionReason, ShadowAnswer
from app.services.approval_notice_service import ApprovalNotice, LockedNotice, NoticeState, Use
from app.services.recovery_approval_service import RecoveryApprovalDecision


class StoredShadowAnswers:
    """In the session of the look. An answer changes nothing that anybody decides with."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def save(self, answer: ShadowAnswer) -> bool:
        row = ExceptionShadowAnswer
        new = await self._session.scalar(
            insert(row)
            .values(
                action_id=answer.action_id,
                evidence_sha256=answer.evidence_sha256,
                limit_minor=answer.limit_minor,
                rule_version=answer.rule_version,
                approval_id=answer.approval_id,
                person_decides=answer.person_decides,
                today_reasons=list(answer.today_reasons),
                shadow_reasons=[item.value for item in answer.shadow_reasons],
                amount_minor=answer.amount_minor,
                currency=answer.currency,
                asked_at=answer.asked_at,
                expires_at=answer.expires_at,
                first_looked_at=answer.looked_at,
                looked_at=answer.looked_at,
            )
            .on_conflict_do_nothing()
            .returning(row.action_id)
        )
        if new is not None:
            return True
        await self._session.execute(
            update(row)
            .where(
                row.action_id == answer.action_id,
                row.evidence_sha256 == answer.evidence_sha256,
                row.limit_minor == answer.limit_minor,
                row.rule_version == answer.rule_version,
                row.looked_at < answer.looked_at,
            )
            .values(looked_at=answer.looked_at)
        )
        return False

    async def between(self, start: datetime, end: datetime) -> Sequence[ShadowAnswer]:
        rows = await self._session.scalars(
            select(ExceptionShadowAnswer)
            .where(
                ExceptionShadowAnswer.looked_at >= start,
                ExceptionShadowAnswer.first_looked_at < end,
            )
            .order_by(ExceptionShadowAnswer.looked_at, ExceptionShadowAnswer.action_id)
            .execution_options(populate_existing=True)
        )
        return tuple(
            ShadowAnswer(
                action_id=row.action_id,
                approval_id=row.approval_id,
                person_decides=row.person_decides,
                evidence_sha256=row.evidence_sha256,
                today_reasons=tuple(row.today_reasons),
                shadow_reasons=tuple(ExceptionReason(item) for item in row.shadow_reasons),
                limit_minor=row.limit_minor,
                amount_minor=row.amount_minor,
                currency=row.currency,
                asked_at=row.asked_at,
                expires_at=row.expires_at,
                looked_at=row.looked_at,
                rule_version=row.rule_version,
                first_looked_at=row.first_looked_at,
            )
            for row in rows
        )


def _notice(row: ApprovalNoticeRecord) -> ApprovalNotice:
    use = None
    if row.used_for is not None and row.used_by is not None and row.used_at is not None:
        use = Use(RecoveryApprovalDecision(row.used_for), row.used_by, row.used_at)
    return ApprovalNotice(
        notice_id=row.notice_id,
        approval_id=row.approval_id,
        approval_version=row.approval_version,
        evidence_sha256=row.evidence_sha256,
        token_sha256=row.token_sha256,
        amount_minor=row.amount_minor,
        currency=row.currency,
        reasons=tuple(row.reasons),
        expires_at=row.expires_at,
        created_at=row.created_at,
        state=NoticeState(row.state),
        tries=row.tries,
        next_try_at=row.next_try_at,
        claimed_until=row.claimed_until,
        sent_at=row.sent_at,
        use=use,
    )


def _changes(notice: ApprovalNotice) -> dict[str, object]:
    return {
        "state": notice.state.value,
        "tries": notice.tries,
        "next_try_at": notice.next_try_at,
        "claimed_until": notice.claimed_until,
        "sent_at": notice.sent_at,
        "used_for": notice.use.decision.value if notice.use is not None else None,
        "used_by": notice.use.reviewer_id if notice.use is not None else None,
        "used_at": notice.use.used_at if notice.use is not None else None,
    }


class _Held:
    def __init__(self, notice: ApprovalNotice) -> None:
        self._notice = notice

    @property
    def notice(self) -> ApprovalNotice:
        return self._notice

    def save(self, notice: ApprovalNotice) -> None:
        self._notice = notice


class StoredNotices:
    """Each call is a short transaction of its own, so no lock is held while a notice leaves."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = session_factory

    async def add(self, notice: ApprovalNotice) -> ApprovalNotice:
        row = ApprovalNoticeRecord
        same = (
            row.approval_id == notice.approval_id,
            row.approval_version == notice.approval_version,
            row.evidence_sha256 == notice.evidence_sha256,
            row.state != NoticeState.ENDED.value,
        )
        for _ in range(3):
            async with self._sessions.begin() as session:
                new = await session.scalar(
                    insert(row)
                    .values(
                        notice_id=notice.notice_id,
                        approval_id=notice.approval_id,
                        approval_version=notice.approval_version,
                        evidence_sha256=notice.evidence_sha256,
                        token_sha256=notice.token_sha256,
                        amount_minor=notice.amount_minor,
                        currency=notice.currency,
                        reasons=list(notice.reasons),
                        expires_at=notice.expires_at,
                        created_at=notice.created_at,
                        **_changes(notice),
                    )
                    .on_conflict_do_nothing(
                        index_elements=[row.approval_id, row.approval_version, row.evidence_sha256],
                        index_where=row.state != NoticeState.ENDED.value,
                    )
                    .returning(row.notice_id)
                )
                if new is not None:
                    return notice
                if (known := await session.scalar(select(row).where(*same))) is not None:
                    return _notice(known)
            # The other one ended between the two statements. Now there is room for this one.
        raise RuntimeError("The notices of this approval keep changing")

    async def of_approval(self, approval_id: UUID) -> Sequence[ApprovalNotice]:
        async with self._sessions() as session:
            rows = await session.scalars(
                select(ApprovalNoticeRecord)
                .where(ApprovalNoticeRecord.approval_id == approval_id)
                .order_by(ApprovalNoticeRecord.created_at, ApprovalNoticeRecord.notice_id)
            )
            return tuple(_notice(row) for row in rows)

    async def find(self, token_sha256: str) -> ApprovalNotice | None:
        async with self._sessions() as session:
            row = await session.scalar(
                select(ApprovalNoticeRecord).where(
                    ApprovalNoticeRecord.token_sha256 == token_sha256
                )
            )
            return _notice(row) if row is not None else None

    async def due(self, now: datetime, *, at_most: int) -> Sequence[ApprovalNotice]:
        row = ApprovalNoticeRecord
        async with self._sessions() as session:
            rows = await session.scalars(
                select(row)
                .where(
                    or_(
                        and_(
                            row.state == NoticeState.WAITING.value,
                            or_(row.next_try_at.is_(None), row.next_try_at <= now),
                        ),
                        and_(row.state == NoticeState.SENDING.value, row.claimed_until <= now),
                    )
                )
                .order_by(
                    func.coalesce(row.next_try_at, row.claimed_until, row.created_at),
                    row.notice_id,
                )
                .limit(at_most)
            )
            return tuple(_notice(item) for item in rows)

    @asynccontextmanager
    async def locked(self, notice_id: UUID) -> AsyncIterator[LockedNotice]:
        async with self._sessions.begin() as session:
            row = await session.get_one(ApprovalNoticeRecord, notice_id, with_for_update=True)
            before = _notice(row)
            held = _Held(before)
            yield held
            if held.notice != before:
                for name, value in _changes(held.notice).items():
                    setattr(row, name, value)
