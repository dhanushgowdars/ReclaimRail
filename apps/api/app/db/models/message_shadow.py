"""Which payment a reading means, and what a person said about the message (AR-14, AR-17).

A record for comparing readers. Nothing reads it to decide anything. No words of a customer, no
name, number or amount stands here. Columns: ``studies/ai_headroom/SHADOW-TABLES.md``.
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    SmallInteger,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PostgreSQLUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

STEPS = "('stop', 'person', 'wait', 'nothing', 'go_on')"
KINDS = (
    "'money_debited', 'money_not_debited', 'payment_made', 'payment_not_made', "
    "'paid_another_way', 'stop_contact', 'promise_to_pay', 'dispute'"
)
MONEY = (
    "('kept', 'returned', 'partly_returned', 'may_still_arrive', 'did_not_arrive', "
    "'sources_disagree')"
)


class MessagePaymentLink(Base):
    """One claim of one reading, tied to one, several or no payment. Never changed."""

    __tablename__ = "message_payment_links"
    __table_args__ = (
        UniqueConstraint(
            "message_id",
            "reader",
            "reader_version",
            "links_version",
            "claim_number",
            name="uq_message_payment_links_claim",
        ),
        ForeignKeyConstraint(
            ["message_id", "reader", "reader_version"],
            [
                "customer_message_readings.message_id",
                "customer_message_readings.reader",
                "customer_message_readings.reader_version",
            ],
            name="fk_message_payment_links_reading",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "(fits = 'one' AND cardinality(payment_ids) = 1) "
            "OR (fits = 'several' AND cardinality(payment_ids) >= 2) "
            "OR (fits = 'none' AND cardinality(payment_ids) = 0)",
            name="ck_message_payment_links_payments",
        ),
        CheckConstraint(
            f"(money IS NOT NULL) = (fits = 'one') AND (money IS NULL OR money IN {MONEY})",
            name="ck_message_payment_links_money",
        ),
        CheckConstraint(
            "claim_number >= 0 AND (claim_number = 0) = (claim_kind IS NULL) "
            "AND (claim_number > 0 OR (fits = 'none' AND why = 'about_no_payment')) "
            f"AND (claim_kind IS NULL OR claim_kind IN ({KINDS}))",
            name="ck_message_payment_links_claim",
        ),
        CheckConstraint(
            "said_way IS NULL OR said_way IN ('upi', 'card', 'netbanking', 'wallet')",
            name="ck_message_payment_links_way",
        ),
        CheckConstraint(f"step IN {STEPS}", name="ck_message_payment_links_step"),
        Index("ix_message_payment_links_shop", "account_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    account_id: Mapped[str] = mapped_column(String(128), nullable=False)
    message_id: Mapped[UUID] = mapped_column(PostgreSQLUUID(as_uuid=True), nullable=False)
    reader: Mapped[str] = mapped_column(String(64), nullable=False)
    reader_version: Mapped[str] = mapped_column(String(64), nullable=False)
    links_version: Mapped[str] = mapped_column(String(64), nullable=False)
    # From 1. 0: this reading holds no claim.
    claim_number: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    claim_kind: Mapped[str | None] = mapped_column(String(32), nullable=True)
    said_way: Mapped[str | None] = mapped_column(String(16), nullable=True)
    fits: Mapped[str] = mapped_column(String(8), nullable=False)
    why: Mapped[str] = mapped_column(String(40), nullable=False)
    doubts: Mapped[list[str]] = mapped_column(ARRAY(String(40)), nullable=False)
    payment_ids: Mapped[list[str]] = mapped_column(ARRAY(String(64)), nullable=False)
    money: Mapped[str | None] = mapped_column(String(24), nullable=True)
    # Where the whole reading leads, the same in all its rows. A record and no command.
    step: Mapped[str] = mapped_column(String(8), nullable=False)
    facts_as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class MessageReviewRequest(Base):
    """A person was asked about this message. It holds nothing back by itself."""

    __tablename__ = "message_review_requests"
    __table_args__ = (
        CheckConstraint("because IN ('marked', 'sample')", name="ck_message_review_requests_why"),
        CheckConstraint(
            "(opened_at IS NULL) = (opened_by IS NULL) "
            "AND (opened_at IS NULL) = (model_was_visible IS NULL) "
            "AND (opened_at IS NULL OR opened_at >= asked_at)",
            name="ck_message_review_requests_opening",
        ),
        Index("ix_message_review_requests_shop", "account_id", "asked_at"),
    )

    message_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("customer_messages.id", ondelete="CASCADE"),
        primary_key=True,
    )
    account_id: Mapped[str] = mapped_column(String(128), nullable=False)
    because: Mapped[str] = mapped_column(String(8), nullable=False)
    sample_rule: Mapped[str] = mapped_column(String(32), nullable=False)
    asked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    opened_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # Set by the server with the opening, never by the person.
    model_was_visible: Mapped[bool | None] = mapped_column(Boolean, nullable=True)


class MessageDecision(Base):
    """What a person said. Number 1 is measured, a correction gets the next number."""

    __tablename__ = "message_decisions"
    __table_args__ = (
        UniqueConstraint("message_id", "number", name="uq_message_decisions_number"),
        CheckConstraint("number >= 1", name="ck_message_decisions_number"),
        CheckConstraint(f"meant <@ ARRAY[{KINDS}]::varchar[]", name="ck_message_decisions_meant"),
        CheckConstraint(
            "payment_answer IN ('one', 'none', 'cannot_be_told') "
            "AND (payment_answer = 'one') = (payment_id IS NOT NULL)",
            name="ck_message_decisions_payment",
        ),
        CheckConstraint(f"step IN {STEPS}", name="ck_message_decisions_step"),
    )

    id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    message_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("message_review_requests.message_id", ondelete="CASCADE"),
        nullable=False,
    )
    number: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    meant: Mapped[list[str]] = mapped_column(ARRAY(String(32)), nullable=False)
    payment_answer: Mapped[str] = mapped_column(String(16), nullable=False)
    payment_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    step: Mapped[str] = mapped_column(String(8), nullable=False)
    saw_the_model_first: Mapped[bool] = mapped_column(Boolean, nullable=False)
    decided_by: Mapped[str] = mapped_column(String(128), nullable=False)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
