"""What the outage rule held back, counted for a report (AR-09)."""

from datetime import datetime
from uuid import UUID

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

CLASSES = "('only_outage', 'outage_and_person', 'other_reason')"


class OutageHold(Base):
    """One purchase, one outage, one place. Nothing reads it to decide anything.

    No name, number, address, token, card or account of a customer stands here.
    """

    __tablename__ = "outage_holds"
    __table_args__ = (
        UniqueConstraint("purchase_id", "outage_id", "rule", "place", name="uq_outage_holds_place"),
        CheckConstraint("rule IN ('outage', 'turn')", name="ck_outage_holds_rule"),
        CheckConstraint(
            "place IN ('plan', 'approval', 'offer', 'message', 'reminder', 'page')",
            name="ck_outage_holds_place",
        ),
        CheckConstraint(
            f"first_class IN {CLASSES} AND last_class IN {CLASSES}", name="ck_outage_holds_class"
        ),
        CheckConstraint(
            "refusals >= 1 AND only_outage_refusals BETWEEN 0 AND refusals",
            name="ck_outage_holds_counts",
        ),
        CheckConstraint(
            "last_at >= first_at AND "
            "(only_outage_refusals = 0) = (first_only_outage_at IS NULL) AND "
            "(first_only_outage_at IS NULL) = (last_only_outage_at IS NULL) AND "
            "(left_only_outage_at IS NULL OR first_only_outage_at IS NOT NULL)",
            name="ck_outage_holds_times",
        ),
        Index("ix_outage_holds_shop", "account_id", "first_at"),
    )

    id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    purchase_id: Mapped[UUID] = mapped_column(
        ForeignKey("purchases.id", name="fk_outage_holds_purchase", ondelete="CASCADE"),
        nullable=False,
    )
    account_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # An outage of our own detector, or a notice from Razorpay. ``source`` tells which.
    outage_id: Mapped[UUID] = mapped_column(PostgreSQLUUID(as_uuid=True), nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    # How sure it is that the outage concerns this payment.
    match: Mapped[str] = mapped_column(String(32), nullable=False)
    method: Mapped[str | None] = mapped_column(String(64), nullable=True)
    rule: Mapped[str] = mapped_column(String(16), nullable=False)
    place: Mapped[str] = mapped_column(String(16), nullable=False)
    first_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    refusals: Mapped[int] = mapped_column(Integer, nullable=False)
    first_class: Mapped[str] = mapped_column(String(24), nullable=False)
    last_class: Mapped[str] = mapped_column(String(24), nullable=False)
    only_outage_refusals: Mapped[int] = mapped_column(Integer, nullable=False)
    first_only_outage_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_only_outage_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # When somebody first saw that the outage alone no longer held it. It is seen only when
    # somebody asks, so the time until here is an upper limit.
    left_only_outage_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # What else refused it at the last look.
    other_reasons: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    # For each other way to pay: an outage is known, or none is. Never "healthy".
    other_ways: Mapped[dict[str, str]] = mapped_column(JSONB, nullable=False)
