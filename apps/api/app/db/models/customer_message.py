from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    false,
)
from sqlalchemy import (
    text as sql_text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import UUID as PostgreSQLUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class CustomerMessage(Base):
    """One message a customer sent to the shop about one purchase.

    The text is stored without contact details, card numbers and codes, and only until
    ``text_expires_at``. What was understood and done stays after that.
    """

    __tablename__ = "customer_messages"
    __table_args__ = (
        UniqueConstraint("account_id", "shop_message_id", name="uq_customer_messages_shop_message"),
        CheckConstraint(
            "(text IS NULL) = (text_sha256 IS NULL)", name="ck_customer_messages_text_digest"
        ),
        CheckConstraint("text_expires_at > received_at", name="ck_customer_messages_retention"),
        CheckConstraint(
            "resolved_at IS NULL OR (cardinality(review_reasons) > 0 "
            "AND resolved_by IS NOT NULL AND resolution IS NOT NULL)",
            name="ck_customer_messages_resolution",
        ),
        Index("ix_customer_messages_purchase", "purchase_id", "received_at"),
        Index(
            "ix_customer_messages_open",
            "received_at",
            postgresql_where=sql_text("cardinality(review_reasons) > 0 AND resolved_at IS NULL"),
        ),
        Index(
            "ix_customer_messages_text_expiry",
            "text_expires_at",
            postgresql_where=sql_text("text IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PostgreSQLUUID(as_uuid=True), primary_key=True, default=uuid4)
    # The shop that signed the request, never a value from its body.
    account_id: Mapped[str] = mapped_column(String(128), nullable=False)
    shop_message_id: Mapped[str] = mapped_column(String(128), nullable=False)
    # The order or purchase the shop named. It can be joined to another purchase later.
    purchase_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("purchases.id", ondelete="CASCADE"),
        nullable=False,
    )
    channel: Mapped[str] = mapped_column(String(16), nullable=False)
    text: Mapped[str | None] = mapped_column(Text, nullable=True)
    text_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # How many details of each kind were removed before storing.
    removed_details: Mapped[dict[str, int]] = mapped_column(JSONB, nullable=False)
    text_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    contact_stopped: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    payment_check_requested: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    # Why a person has to read this. New links and messages wait until someone did.
    review_reasons: Mapped[list[str]] = mapped_column(
        ARRAY(String(32)), nullable=False, server_default=sql_text("'{}'")
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    resolution: Mapped[str | None] = mapped_column(Text, nullable=True)


class CustomerMessageReading(Base):
    """What one reader made of a message. Claims hold positions in the text, not the words."""

    __tablename__ = "customer_message_readings"
    __table_args__ = (
        UniqueConstraint(
            "message_id", "reader", "reader_version", name="uq_customer_message_readings_reader"
        ),
        CheckConstraint(
            "outcome IN ('read', 'abstained', 'failed')",
            name="ck_customer_message_readings_outcome",
        ),
    )

    id: Mapped[UUID] = mapped_column(PostgreSQLUUID(as_uuid=True), primary_key=True, default=uuid4)
    message_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("customer_messages.id", ondelete="CASCADE"),
        nullable=False,
    )
    reader: Mapped[str] = mapped_column(String(64), nullable=False)
    reader_version: Mapped[str] = mapped_column(String(64), nullable=False)
    outcome: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    complete: Mapped[bool] = mapped_column(Boolean, nullable=False)
    languages: Mapped[list[str]] = mapped_column(ARRAY(String(16)), nullable=False)
    # Each claim with its verdict and the evidence known at ``read_at``.
    claims: Mapped[list[dict[str, object]]] = mapped_column(JSONB, nullable=False)
    # The provider, the models asked for and served, calls, tokens and time. Empty for rules.
    receipt: Mapped[dict[str, object] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    # Recorded for comparison only. It changed nothing.
    shadow: Mapped[bool] = mapped_column(Boolean, nullable=False)
    read_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
