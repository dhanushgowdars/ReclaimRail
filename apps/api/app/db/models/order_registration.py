from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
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


class OrderRegistrationStatus(StrEnum):
    """What is known about the shop's statement, never about a payment."""

    PENDING = "pending"
    VERIFIED = "verified"
    REFUSED = "refused"


class OrderRegistration(Base):
    """A shop's statement that a Razorpay order belongs to one of its purchases.

    It is a claim until Razorpay confirms the order. It never says that anything was paid.
    The same order may be stated by two accounts, so one shop can neither block another nor
    learn from a refusal that an order exists.
    """

    __tablename__ = "merchant_order_registrations"
    __table_args__ = (
        UniqueConstraint(
            "provider",
            "account_id",
            "provider_order_id",
            name="uq_merchant_order_registrations_order",
        ),
        CheckConstraint(
            "status IN ('pending', 'verified', 'refused')",
            name="ck_merchant_order_registrations_status",
        ),
        CheckConstraint("amount_minor > 0", name="ck_merchant_order_registrations_amount"),
        CheckConstraint(
            "attempt_count >= 0 AND consecutive_failures >= 0",
            name="ck_merchant_order_registrations_attempts",
        ),
        CheckConstraint(
            "(status = 'verified') = (verified_at IS NOT NULL) "
            "AND (status <> 'verified' OR purchase_id IS NOT NULL) "
            "AND (status <> 'refused' OR review_reason IS NOT NULL) "
            "AND (payments_checked_at IS NULL OR status = 'verified')",
            name="ck_merchant_order_registrations_lifecycle",
        ),
        CheckConstraint(
            "(review_reason IS NULL) = (review_opened_at IS NULL) "
            "AND (reviewed_at IS NULL) = (reviewed_by IS NULL) "
            "AND (reviewed_at IS NULL OR review_reason IS NOT NULL)",
            name="ck_merchant_order_registrations_review",
        ),
        CheckConstraint(
            "(claim_token IS NULL) = (claim_expires_at IS NULL)",
            name="ck_merchant_order_registrations_claim",
        ),
        Index(
            "ix_merchant_order_registrations_due",
            "next_check_at",
            postgresql_where=text("next_check_at IS NOT NULL"),
        ),
        Index(
            "ix_merchant_order_registrations_number",
            "account_id",
            "merchant_reference",
        ),
        Index("ix_merchant_order_registrations_purchase", "purchase_id"),
        Index(
            "ix_merchant_order_registrations_review",
            "review_opened_at",
            postgresql_where=text("review_reason IS NOT NULL AND reviewed_at IS NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PostgreSQLUUID(as_uuid=True), primary_key=True, default=uuid4)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    account_id: Mapped[str] = mapped_column(String(128), nullable=False)
    provider_order_id: Mapped[str] = mapped_column(String(128), nullable=False)
    merchant_reference: Mapped[str] = mapped_column(String(128), nullable=False)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)

    # What a person has to decide. The first report is kept; differing ones stand beside it.
    review_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    review_opened_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reviewed_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    other_claims: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    # A person said that an order with another amount is still the same purchase.
    other_amount_accepted: Mapped[bool] = mapped_column(
        nullable=False, default=False, server_default=text("false")
    )

    # The order's own purchase row, once Razorpay has confirmed the order.
    purchase_id: Mapped[UUID | None] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("purchases.id", ondelete="RESTRICT"),
        nullable=True,
    )
    registered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # The first complete look at the order's payments. Before it nobody may be asked to pay.
    payments_checked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # The checks end a week after this moment. A person can start them again.
    checking_since: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # Questions to Razorpay. Empty next_check_at means that nothing more will be asked.
    next_check_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    consecutive_failures: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    check_problem: Mapped[str | None] = mapped_column(String(32), nullable=True)
    claim_token: Mapped[UUID | None] = mapped_column(PostgreSQLUUID(as_uuid=True), nullable=True)
    claim_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class OrderRegistrationEvent(Base):
    """The history of one registration. Rows are added, never changed.

    Every row holds the hash of the row before it, so a later change can be noticed.
    """

    __tablename__ = "merchant_order_registration_events"
    __table_args__ = (
        CheckConstraint(
            "sequence_number >= 1 AND (sequence_number = 1) = (previous_event_hash IS NULL)",
            name="ck_merchant_order_registration_events_chain",
        ),
    )

    registration_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey(
            "merchant_order_registrations.id",
            ondelete="CASCADE",
            name="fk_order_registration_events_registration",
        ),
        primary_key=True,
    )
    sequence_number: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    event_data: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    previous_event_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    event_hash: Mapped[str] = mapped_column(String(64), nullable=False)
