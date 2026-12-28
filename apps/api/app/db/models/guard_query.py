"""Questions of other agents of a shop whether they may collect, with our answers.

Contract: docs/contracts.md, section 42. A row changes nothing in the product by itself. An
"allow" counts for our own steps as well, because the other agent may have acted on it.
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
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


class GuardQuery(Base):
    __tablename__ = "guard_queries"
    __table_args__ = (
        # Two questions at the same moment cannot both be allowed.
        UniqueConstraint("purchase_id", "allow_number", name="uq_guard_queries_allow"),
        UniqueConstraint("account_id", "agent", "question_id", name="uq_guard_queries_question"),
        Index(
            "ix_guard_queries_not_allowed",
            "answered_at",
            postgresql_where=text("verdict <> 'allow'"),
        ),
        Index(
            "ix_guard_queries_allowed_charge",
            "valid_until",
            postgresql_where=text("verdict = 'allow' AND intended_action = 'charge'"),
        ),
        CheckConstraint(
            "num_nonnulls(asked_order_id, asked_purchase_number) = 1 "
            "AND intended_action IN ('charge', 'send_payment_link', 'send_reminder') "
            "AND (channel IS NULL OR channel IN ('email', 'sms', 'whatsapp')) "
            "AND (intended_action = 'charge' OR channel IS NOT NULL)",
            name="ck_guard_queries_asked",
        ),
        CheckConstraint(
            "verdict IN ('allow', 'wait', 'deny') "
            "AND (verdict = 'allow') = (allow_number IS NOT NULL) "
            "AND (verdict = 'allow') = (route_order_id IS NOT NULL) "
            "AND (verdict <> 'allow' OR (purchase_id IS NOT NULL AND truth_version IS NOT NULL "
            "AND evidence_digest IS NOT NULL AND allow_number >= 1))",
            name="ck_guard_queries_allow",
        ),
    )

    record_id: Mapped[UUID] = mapped_column(PostgreSQLUUID(as_uuid=True), primary_key=True)
    # The shop whose key was used. The name of the agent is its own word.
    account_id: Mapped[str] = mapped_column(String(128), nullable=False)
    agent: Mapped[str] = mapped_column(String(64), nullable=False)
    question_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    asked_order_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    asked_purchase_number: Mapped[str | None] = mapped_column(String(256), nullable=True)
    intended_action: Mapped[str] = mapped_column(String(32), nullable=False)
    channel: Mapped[str | None] = mapped_column(String(16), nullable=True)
    verdict: Mapped[str] = mapped_column(String(8), nullable=False)
    reason: Mapped[str] = mapped_column(String(64), nullable=False)
    details: Mapped[list[str]] = mapped_column(ARRAY(String(200)), nullable=False)
    truth_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    evidence_digest: Mapped[str | None] = mapped_column(String(64), nullable=True)
    answered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    valid_until: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    try_again_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    route_order_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # Without a foreign key: a question may be about a purchase that we do not know.
    purchase_id: Mapped[UUID | None] = mapped_column(PostgreSQLUUID(as_uuid=True), nullable=True)
    allow_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rules_version: Mapped[str] = mapped_column(String(32), nullable=False)
    visibility: Mapped[str] = mapped_column(String(32), nullable=False)
