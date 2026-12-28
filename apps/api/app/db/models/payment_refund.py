from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID as PostgreSQLUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class PaymentRefundNotice(Base):
    """One signed word of Razorpay about one refund. A guard of the database keeps it as it is.

    A refund that fails after it was processed adds a second row, and the first one stays.
    """

    __tablename__ = "payment_refund_notices"
    __table_args__ = (
        UniqueConstraint("webhook_event_id", name="uq_payment_refund_notices_webhook_event_id"),
        CheckConstraint(
            "kind IN ('created', 'processed', 'failed')", name="ck_payment_refund_notices_kind"
        ),
        CheckConstraint(
            "amount_minor > 0 AND char_length(currency) = 3",
            name="ck_payment_refund_notices_amount",
        ),
        Index(
            "ix_payment_refund_notices_payment", "payment_attempt_id", "refund_id", "happened_at"
        ),
    )

    id: Mapped[UUID] = mapped_column(PostgreSQLUUID(as_uuid=True), primary_key=True, default=uuid4)
    payment_attempt_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("payment_attempts.id", ondelete="CASCADE"),
        nullable=False,
    )
    webhook_event_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("webhook_events.id", ondelete="RESTRICT"),
        nullable=False,
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    refund_id: Mapped[str] = mapped_column(String(128), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    # As Razorpay said them, also when they do not fit the payment.
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    contradicts_itself: Mapped[bool] = mapped_column(nullable=False)
    refund_created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    happened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
