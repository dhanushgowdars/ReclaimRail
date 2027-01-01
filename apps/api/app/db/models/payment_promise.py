"""Days that customers named for paying, and what each part of the AI may do at each shop.

Contract: docs/contracts.md, section 43. No words of a customer or a model stand here.
"""

from datetime import date, datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    Date,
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
from app.domain.promises.promise import PromiseReason

_REASONS = ", ".join(f"'{item.value}'" for item in PromiseReason)


class PaymentPromiseRecord(Base):
    """One dated promise of one message. It can only hold contact back, never allow it."""

    __tablename__ = "payment_promises"
    __table_args__ = (
        UniqueConstraint("message_id", name="uq_payment_promises_message"),
        Index("ix_payment_promises_purchase", "purchase_id"),
        Index(
            "ix_payment_promises_due",
            "next_look_at",
            postgresql_where=text("state IN ('waiting', 'looking')"),
        ),
        CheckConstraint(
            "state IN ('needs_person', 'waiting', 'looking', 'proposed', 'paid', 'not_paid', "
            "'overruled', 'replaced', 'refused')",
            name="ck_payment_promises_state",
        ),
        CheckConstraint(
            f"reason IN ({_REASONS}) AND (noticed IS NULL OR noticed IN ({_REASONS}))",
            name="ck_payment_promises_reason",
        ),
        CheckConstraint(
            "(state NOT IN ('waiting', 'looking') "
            "OR (day IS NOT NULL AND due_at IS NOT NULL AND next_look_at IS NOT NULL)) "
            "AND (state <> 'looking' OR asked_at IS NOT NULL)",
            name="ck_payment_promises_waiting",
        ),
        CheckConstraint("version >= 1 AND looks >= 0", name="ck_payment_promises_version"),
        # A person confirms every day until the evaluation of AR-14 has passed (DEC-238).
        CheckConstraint(
            "state NOT IN ('waiting', 'looking', 'not_paid') OR decided_by IS NOT NULL",
            name="ck_payment_promises_person",
        ),
    )

    promise_id: Mapped[UUID] = mapped_column(PostgreSQLUUID(as_uuid=True), primary_key=True)
    account_id: Mapped[str] = mapped_column(String(128), nullable=False)
    # The one it was made with. After a join it is found through the purchase of all orders.
    purchase_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("purchases.id", ondelete="CASCADE"),
        nullable=False,
    )
    message_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("customer_messages.id", ondelete="CASCADE"),
        nullable=False,
    )
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str] = mapped_column(String(64), nullable=False)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    day: Mapped[date | None] = mapped_column(Date, nullable=True)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_look_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    looks: Mapped[int] = mapped_column(Integer, nullable=False)
    asked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # What only a reading without effect saw, such as a stop. For the person, for nobody else.
    noticed: Mapped[str | None] = mapped_column(String(64), nullable=True)
    call_ids: Mapped[list[str]] = mapped_column(ARRAY(String(200)), nullable=False)
    rules_version: Mapped[str] = mapped_column(String(32), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)


class AIPartModeRecord(Base):
    """The mode of one part at one shop. ``live`` is refused here: no gate has passed.

    ``assist`` can be kept for the reader of messages only. Whether it has an effect is decided by
    its gates each time.
    """

    __tablename__ = "ai_part_modes"
    __table_args__ = (
        CheckConstraint(
            "part IN ('message_reader', 'promise_reader', 'failure_explanation', "
            "'purchase_investigator', 'recovery_strategist')",
            name="ck_ai_part_modes_part",
        ),
        CheckConstraint(
            "mode IN ('off', 'recorded', 'shadow') "
            "OR (mode = 'assist' AND part = 'message_reader')",
            name="ck_ai_part_modes_not_live",
        ),
        CheckConstraint("version >= 1", name="ck_ai_part_modes_version"),
    )

    account_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    part: Mapped[str] = mapped_column(String(32), primary_key=True)
    mode: Mapped[str] = mapped_column(String(16), nullable=False)
    reader_version: Mapped[str] = mapped_column(String(200), nullable=False)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    changed_by: Mapped[str] = mapped_column(String(128), nullable=False)
    reason: Mapped[str] = mapped_column(String(1000), nullable=False)
    open_notice: Mapped[str | None] = mapped_column(String(64), nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)


class AIPartAnswerRecord(Base):
    """What became of one answer of a model."""

    __tablename__ = "ai_part_answers"
    __table_args__ = (
        Index("ix_ai_part_answers_part", "account_id", "part", "answered_at"),
        CheckConstraint(
            "part IN ('message_reader', 'promise_reader', 'failure_explanation', "
            "'purchase_investigator', 'recovery_strategist') "
            "AND mode IN ('off', 'recorded', 'shadow', 'assist', 'live') "
            "AND fate IN ('used', 'refused', 'no_answer') AND mode_version >= 0",
            name="ck_ai_part_answers_values",
        ),
    )

    call_id: Mapped[str] = mapped_column(String(200), primary_key=True)
    account_id: Mapped[str] = mapped_column(String(128), nullable=False)
    part: Mapped[str] = mapped_column(String(32), nullable=False)
    mode: Mapped[str] = mapped_column(String(16), nullable=False)
    mode_version: Mapped[int] = mapped_column(Integer, nullable=False)
    fate: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    answered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class NoticedStopReview(Base):
    """What a person said about a "stop" that only a reading without effect saw.

    It is the evidence for the open question how many stops the written rules miss (AR-14).
    """

    __tablename__ = "noticed_stop_reviews"
    __table_args__ = (
        CheckConstraint(
            "decision IN ('stop', 'no_stop') AND length(trim(reviewed_by)) > 0 "
            "AND length(trim(note)) >= 3",
            name="ck_noticed_stop_reviews_decision",
        ),
    )

    message_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("customer_messages.id", ondelete="CASCADE"),
        primary_key=True,
    )
    account_id: Mapped[str] = mapped_column(String(128), nullable=False)
    # The readings that saw it, as "reader/version".
    seen_by: Mapped[list[str]] = mapped_column(ARRAY(String(300)), nullable=False)
    decision: Mapped[str] = mapped_column(String(16), nullable=False)
    reviewed_by: Mapped[str] = mapped_column(String(128), nullable=False)
    note: Mapped[str] = mapped_column(String(1000), nullable=False)
    reviewed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
