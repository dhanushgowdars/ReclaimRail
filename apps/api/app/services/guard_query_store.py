"""Keeps the questions of other agents with our answers in PostgreSQL (AR-13)."""

from datetime import datetime, timedelta
from typing import Final
from uuid import UUID

from sqlalchemy import delete, exists, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models.guard_query import GuardQuery
from app.db.models.recovery import RecoveryAction, RecoveryCase
from app.domain.guard.verdict import (
    EarlierAllow,
    GuardAnswer,
    GuardReason,
    IntendedAction,
    SafeRoute,
    Verdict,
)
from app.domain.recovery.models import RecoveryChannel
from app.services.collect_guard_service import (
    OPEN_STEP,
    OWN_STEPS,
    AskedQuestion,
    PurchaseName,
    Question,
)
from app.services.outside_collection import lock_against_other_agents

# "Wait" and "deny" have no effect later. An agent decides how often it asks, so they go.
KEEP_WITHOUT_ALLOW: Final = timedelta(days=7)


def _asked(row: GuardQuery) -> AskedQuestion:
    return AskedQuestion(
        record_id=row.record_id,
        question=Question(
            account_id=row.account_id,
            agent=row.agent,
            purchase=PurchaseName(
                order_id=row.asked_order_id, purchase_number=row.asked_purchase_number
            ),
            action=IntendedAction(row.intended_action),
            channel=RecoveryChannel(row.channel) if row.channel is not None else None,
            question_id=row.question_id,
        ),
        answer=GuardAnswer(
            verdict=Verdict(row.verdict),
            reason=GuardReason(row.reason),
            answered_at=row.answered_at,
            truth_version=row.truth_version,
            evidence_digest=row.evidence_digest,
            details=tuple(row.details),
            try_again_at=row.try_again_at,
            route=SafeRoute(row.route_order_id) if row.route_order_id is not None else None,
            purchase_id=row.purchase_id,
            rules_version=row.rules_version,
            visibility=row.visibility,
        ),
        allow_number=row.allow_number,
    )


class StoredQuestions:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = session_factory

    async def find(self, account_id: str, agent: str, question_id: str) -> AskedQuestion | None:
        async with self._sessions() as session:
            row = await session.scalar(
                select(GuardQuery).where(
                    GuardQuery.account_id == account_id,
                    GuardQuery.agent == agent,
                    GuardQuery.question_id == question_id,
                )
            )
            return _asked(row) if row is not None else None

    async def allows(self, purchase_ids: frozenset[UUID]) -> tuple[EarlierAllow, ...]:
        async with self._sessions() as session:
            rows = await session.execute(
                select(GuardQuery.intended_action, GuardQuery.answered_at)
                .where(
                    GuardQuery.purchase_id.in_(purchase_ids),
                    GuardQuery.verdict == Verdict.ALLOW.value,
                )
                .order_by(GuardQuery.answered_at, GuardQuery.record_id)
            )
            return tuple(EarlierAllow(IntendedAction(action), at) for action, at in rows.tuples())

    async def add(self, asked: AskedQuestion) -> bool:
        async with self._sessions.begin() as session:
            answer = asked.answer
            if answer.verdict is Verdict.ALLOW:
                assert answer.purchase_id is not None
                await lock_against_other_agents(session, answer.purchase_id)
                if await _own_step_is_open(session, answer.purchase_id):
                    # Our own worker began while this question was judged. It is judged again.
                    return False
            elif asked.question.question_id is None and await _said_already(session, asked):
                return True
            new = await session.scalar(
                insert(GuardQuery)
                .values(**_values(asked))
                .on_conflict_do_nothing()
                .returning(GuardQuery.record_id)
            )
            return new is not None


async def _own_step_is_open(session: AsyncSession, purchase_id: UUID) -> bool:
    return bool(
        await session.scalar(
            select(
                exists().where(
                    RecoveryAction.recovery_case_id == RecoveryCase.id,
                    RecoveryCase.purchase_id == purchase_id,
                    RecoveryAction.action_type.in_(OWN_STEPS),
                    RecoveryAction.status.in_(OPEN_STEP),
                )
            )
        )
    )


async def _said_already(session: AsyncSession, asked: AskedQuestion) -> bool:
    """The same "no" for the same question a moment ago. An impatient agent fills no table."""
    question, answer = asked.question, asked.answer
    return bool(
        await session.scalar(
            select(
                exists().where(
                    GuardQuery.account_id == question.account_id,
                    GuardQuery.agent == question.agent,
                    or_(
                        GuardQuery.asked_order_id == question.purchase.order_id,
                        GuardQuery.asked_purchase_number == question.purchase.purchase_number,
                    ),
                    GuardQuery.intended_action == question.action.value,
                    GuardQuery.channel.is_not_distinct_from(
                        question.channel.value if question.channel is not None else None
                    ),
                    GuardQuery.verdict == answer.verdict.value,
                    GuardQuery.reason == answer.reason.value,
                    GuardQuery.evidence_digest.is_not_distinct_from(answer.evidence_digest),
                    GuardQuery.answered_at <= answer.answered_at,
                    GuardQuery.valid_until > answer.answered_at,
                )
            )
        )
    )


def _values(asked: AskedQuestion) -> dict[str, object]:
    question, answer = asked.question, asked.answer
    return {
        "record_id": asked.record_id,
        "account_id": question.account_id,
        "agent": question.agent,
        "question_id": question.question_id,
        "asked_order_id": question.purchase.order_id,
        "asked_purchase_number": question.purchase.purchase_number,
        "intended_action": question.action.value,
        "channel": question.channel.value if question.channel is not None else None,
        "verdict": answer.verdict.value,
        "reason": answer.reason.value,
        "details": list(answer.details),
        "truth_version": answer.truth_version,
        "evidence_digest": answer.evidence_digest,
        "answered_at": answer.answered_at,
        "valid_until": answer.valid_until,
        "try_again_at": answer.try_again_at,
        "route_order_id": answer.route.order_id if answer.route is not None else None,
        "purchase_id": answer.purchase_id,
        "allow_number": asked.allow_number,
        "rules_version": answer.rules_version,
        "visibility": answer.visibility,
    }


async def forget_old_questions(session: AsyncSession, *, now: datetime) -> int:
    gone = await session.scalars(
        delete(GuardQuery)
        .where(
            GuardQuery.verdict != Verdict.ALLOW.value,
            GuardQuery.answered_at < now - KEEP_WITHOUT_ALLOW,
        )
        .returning(GuardQuery.record_id)
    )
    return len(gone.all())
