"""What a shop said about the end or the amount of a purchase, and the lists that follow from it.

Contract: docs/contracts.md, section 38. Reports are never changed: a trigger in the migration
c3f81a6d2e47 refuses it. What they mean together is worked out from all of them each time.
"""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Identity,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PostgreSQLUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class PurchaseStatusReport(Base):
    """One signed word of a shop. A contradiction is kept beside what it contradicts."""

    __tablename__ = "purchase_status_reports"
    __table_args__ = (
        # Over everything that was said, not over event or sequence: a contradiction has to fit in.
        UniqueConstraint(
            "account_id",
            "purchase_number",
            "event_id",
            "sequence",
            "status",
            "amount_minor",
            "currency",
            "occurred_at",
            name="uq_purchase_status_reports_content",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint(
            "status IN ('cancelled', 'expired', 'amount_changed')",
            name="ck_purchase_status_reports_status",
        ),
        CheckConstraint(
            "(status = 'amount_changed') = (amount_minor IS NOT NULL) "
            "AND (amount_minor IS NULL) = (currency IS NULL) "
            "AND (amount_minor IS NULL OR (amount_minor > 0 AND currency ~ '^[A-Z]{3}$'))",
            name="ck_purchase_status_reports_amount",
        ),
        CheckConstraint(
            "sequence >= 1 AND length(account_id) > 0 AND length(purchase_number) > 0",
            name="ck_purchase_status_reports_names",
        ),
    )

    # In the order of arrival.
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    account_id: Mapped[str] = mapped_column(String(128), nullable=False)
    purchase_number: Mapped[str] = mapped_column(String(256), nullable=False)
    event_id: Mapped[UUID] = mapped_column(PostgreSQLUUID(as_uuid=True), nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    amount_minor: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    contradicts: Mapped[bool] = mapped_column(Boolean, nullable=False)


class LatePaymentRecord(Base):
    """A payment of an ended or changed purchase. It waits until a person says what was done."""

    __tablename__ = "late_payments"
    __table_args__ = (
        # One open row for a payment. A refund that failed after a person had closed it opens it
        # again as a new row, and the old decision stays.
        Index(
            "uq_late_payments_open",
            "account_id",
            "payment_id",
            unique=True,
            postgresql_where=text("resolved_at IS NULL"),
        ),
        Index("ix_late_payments_payment", "account_id", "payment_id"),
        Index("ix_late_payments_open", "noticed_at", postgresql_where=text("resolved_at IS NULL")),
        CheckConstraint(
            "reason IN ('paid_and_cancelled', 'paid_and_expired', 'paid_another_amount', "
            "'paid_while_amount_unclear')",
            name="ck_late_payments_reason",
        ),
        CheckConstraint(
            "payment_state IN ('authorized', 'captured') AND amount_minor > 0 "
            "AND refunded_minor >= 0 AND currency ~ '^[A-Z]{3}$'",
            name="ck_late_payments_payment",
        ),
        CheckConstraint(
            "num_nonnulls(resolved_at, resolved_by, resolution) IN (0, 3)",
            name="ck_late_payments_resolution",
        ),
    )

    id: Mapped[UUID] = mapped_column(PostgreSQLUUID(as_uuid=True), primary_key=True, default=uuid4)
    account_id: Mapped[str] = mapped_column(String(128), nullable=False)
    purchase_number: Mapped[str] = mapped_column(String(256), nullable=False)
    payment_id: Mapped[str] = mapped_column(String(128), nullable=False)
    # As they were when the payment was noticed.
    payment_state: Mapped[str] = mapped_column(String(32), nullable=False)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    refunded_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    reason: Mapped[str] = mapped_column(String(32), nullable=False)
    noticed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    resolution: Mapped[str | None] = mapped_column(String(1000), nullable=True)


class AbandonedCheckoutRecord(Base):
    """A purchase that nobody tried to pay. It has no contact, no permission and no next step."""

    __tablename__ = "abandoned_checkouts"
    __table_args__ = (
        Index("ix_abandoned_checkouts_noticed", "noticed_at"),
        CheckConstraint(
            "amount_minor > 0 AND currency ~ '^[A-Z]{3}$' "
            "AND waited_seconds BETWEEN 300 AND 518400",
            name="ck_abandoned_checkouts_order",
        ),
        CheckConstraint(
            "(later IS NULL) = (later_at IS NULL) "
            "AND (later IS NULL OR later IN ('tried', 'ended', 'paid'))",
            name="ck_abandoned_checkouts_later",
        ),
    )

    account_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    purchase_number: Mapped[str] = mapped_column(String(256), primary_key=True)
    order_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    order_registered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    waited_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    noticed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    later: Mapped[str | None] = mapped_column(String(16), nullable=True)
    later_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
