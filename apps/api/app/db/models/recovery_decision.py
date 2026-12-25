"""Why a purchase was recovered, held, handed to a person or left alone. Evidence only."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PostgreSQLUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class RecoveryDecisionRecord(Base):
    """One decision for one recovery case. The same decision for the same reasons is one row.

    Nothing that plans, approves or executes reads this table to allow an action.
    """

    __tablename__ = "recovery_decisions"
    __table_args__ = (
        UniqueConstraint("recovery_case_id", "sequence_number", name="uq_recovery_decision_number"),
        CheckConstraint("sequence_number > 0", name="ck_recovery_decision_number"),
        CheckConstraint("confirmed_count > 0", name="ck_recovery_decision_confirmed"),
        CheckConstraint(
            "last_confirmed_at >= decided_at AND (ended_at IS NULL OR ended_at >= decided_at)",
            name="ck_recovery_decision_times",
        ),
        # Only an allowed intervention names an action.
        CheckConstraint(
            "(recovery_action IS NOT NULL) = "
            "(intervention IN ('suggest_recovery_link', 'suggest_message'))",
            name="ck_recovery_decision_action",
        ),
        Index(
            "uq_recovery_decision_current",
            "recovery_case_id",
            unique=True,
            postgresql_where=text("ended_at IS NULL"),
        ),
        Index("ix_recovery_decisions_decided", "decided_at"),
    )

    id: Mapped[UUID] = mapped_column(PostgreSQLUUID(as_uuid=True), primary_key=True, default=uuid4)
    recovery_case_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("recovery_cases.id", ondelete="CASCADE"),
        nullable=False,
    )
    purchase_id: Mapped[UUID | None] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("purchases.id", ondelete="SET NULL"),
        nullable=True,
    )
    # The plan that was made with it. None when no plan was needed.
    agent_run_id: Mapped[UUID | None] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("recovery_agent_runs.id", ondelete="SET NULL"),
        nullable=True,
    )
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    # planning, recheck or case_changed.
    noticed_by: Mapped[str] = mapped_column(String(24), nullable=False)
    intervention: Mapped[str] = mapped_column(String(40), nullable=False)
    reasons: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    evidence_ids: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    # The strongest reason to wait, and all of them.
    hold: Mapped[str | None] = mapped_column(String(24), nullable=True)
    holds: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    alternatives: Mapped[list[dict[str, object]]] = mapped_column(JSONB, nullable=False)
    uncertainty: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    required_approval: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    recovery_action: Mapped[str | None] = mapped_column(String(40), nullable=True)
    reconsider_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reconsider_when: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    # Four sources, never mixed.
    verified_facts: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False)
    customer_claims: Mapped[list[dict[str, object]]] = mapped_column(JSONB, nullable=False)
    ai_advice: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False)
    # What several records mean together, found by rules. See ``evidence-connections-v1``.
    evidence_connections: Mapped[list[dict[str, object]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )
    policy_answers: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False)
    evidence_version: Mapped[str] = mapped_column(String(64), nullable=False)
    basis_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    rules_version: Mapped[str] = mapped_column(String(40), nullable=False)
    case_version: Mapped[int] = mapped_column(Integer, nullable=False)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # Looked at again with the same result: when last, and how often.
    last_confirmed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    confirmed_count: Mapped[int] = mapped_column(Integer, nullable=False)
    # Of these, how often a due plan and its model calls were left out, because nothing changed.
    plans_avoided: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # When another decision took its place.
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
