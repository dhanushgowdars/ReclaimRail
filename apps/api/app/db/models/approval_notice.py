"""The second opinion about waiting steps, and the notices that an approval waits.

Contract: docs/contracts.md, sections 39 and 40. Neither table decides anything.
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PostgreSQLUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class ExceptionShadowAnswer(Base):
    """What today's rule and the exception rule said about one step with one state of its facts."""

    __tablename__ = "exception_shadow_answers"
    __table_args__ = (
        Index("ix_exception_shadow_answers_looked", "looked_at"),
        CheckConstraint(
            "evidence_sha256 ~ '^[0-9a-f]{64}$' AND amount_minor > 0 AND limit_minor > 0 "
            "AND currency ~ '^[A-Z]{3}$'",
            name="ck_exception_shadow_answers_step",
        ),
        CheckConstraint(
            "approval_id IS NULL OR person_decides", name="ck_exception_shadow_answers_asked"
        ),
        CheckConstraint("first_looked_at <= looked_at", name="ck_exception_shadow_answers_looked"),
    )

    action_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("recovery_actions.id", ondelete="CASCADE"),
        primary_key=True,
    )
    evidence_sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    limit_minor: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    rule_version: Mapped[str] = mapped_column(String(32), primary_key=True)
    approval_id: Mapped[UUID | None] = mapped_column(PostgreSQLUUID(as_uuid=True), nullable=True)
    person_decides: Mapped[bool] = mapped_column(Boolean, nullable=False)
    today_reasons: Mapped[list[str]] = mapped_column(ARRAY(String(64)), nullable=False)
    shadow_reasons: Mapped[list[str]] = mapped_column(ARRAY(String(64)), nullable=False)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    asked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    first_looked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    looked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ApprovalNoticeRecord(Base):
    """One notice for one state of one approval. Its link opens the question and decides nothing.

    What it is about never changes: a trigger in the migration c3f81a6d2e47 refuses it.
    """

    __tablename__ = "approval_notices"
    __table_args__ = (
        UniqueConstraint("token_sha256", name="uq_approval_notices_token"),
        Index(
            "uq_approval_notices_question",
            "approval_id",
            "approval_version",
            "evidence_sha256",
            unique=True,
            postgresql_where=text("state <> 'ended'"),
        ),
        Index("ix_approval_notices_due", "state", "next_try_at", "claimed_until"),
        CheckConstraint(
            "state IN ('waiting', 'sending', 'sent', 'unclear', 'failed', 'used', 'ended')",
            name="ck_approval_notices_state",
        ),
        CheckConstraint(
            "token_sha256 ~ '^[0-9a-f]{64}$' AND evidence_sha256 ~ '^[0-9a-f]{64}$' "
            "AND amount_minor > 0 AND currency ~ '^[A-Z]{3}$' AND approval_version >= 0 "
            "AND tries >= 0",
            name="ck_approval_notices_question",
        ),
        CheckConstraint(
            "num_nonnulls(used_for, used_by, used_at) IN (0, 3) "
            "AND (state = 'used') = (used_at IS NOT NULL) "
            "AND (used_for IS NULL OR used_for IN ('approve', 'reject'))",
            name="ck_approval_notices_use",
        ),
        CheckConstraint(
            "(state = 'sending') = (claimed_until IS NOT NULL) "
            "AND (next_try_at IS NULL OR state = 'waiting') "
            "AND (state <> 'sent' OR sent_at IS NOT NULL)",
            name="ck_approval_notices_sending",
        ),
    )

    notice_id: Mapped[UUID] = mapped_column(PostgreSQLUUID(as_uuid=True), primary_key=True)
    approval_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("recovery_approvals.id", ondelete="CASCADE"),
        nullable=False,
    )
    approval_version: Mapped[int] = mapped_column(Integer, nullable=False)
    evidence_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    # The link itself is worked out from the ID and a key. Only its hash is kept.
    token_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    reasons: Mapped[list[str]] = mapped_column(ARRAY(String(64)), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    tries: Mapped[int] = mapped_column(Integer, nullable=False)
    next_try_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    claimed_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    used_for: Mapped[str | None] = mapped_column(String(16), nullable=True)
    used_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
