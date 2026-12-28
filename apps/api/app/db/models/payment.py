from datetime import datetime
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
    false,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PostgreSQLUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class PaymentAttempt(Base):
    """Current provider-independent projection of a payment."""

    __tablename__ = "payment_attempts"
    __table_args__ = (
        UniqueConstraint(
            "provider",
            "provider_payment_id",
            name="uq_payment_attempts_provider_payment_id",
        ),
        CheckConstraint(
            (
                "current_state IN "
                "('unknown', 'created', 'failed', 'authorized', "
                "'captured', 'refunded')"
            ),
            name="ck_payment_attempts_current_state",
        ),
        CheckConstraint(
            "amount_minor >= 0",
            name="ck_payment_attempts_amount_minor",
        ),
        CheckConstraint(
            "state_version >= 0",
            name="ck_payment_attempts_state_version",
        ),
        CheckConstraint(
            "NOT recovery_eligible OR current_state = 'failed'",
            name="ck_payment_attempts_recovery_eligible",
        ),
        CheckConstraint(
            "refund_started_minor >= 0 AND refund_unclear_minor >= 0 "
            "AND (refund_unclear_minor > 0) = (refund_unclear_reason IS NOT NULL) "
            "AND (refund_started_minor + refund_unclear_minor = 0 OR amount_refunded_minor "
            "+ refund_started_minor + refund_unclear_minor <= amount_minor)",
            name="ck_payment_attempts_refunds",
        ),
        Index(
            "ix_payment_attempts_state_updated",
            "current_state",
            "updated_at",
        ),
        Index(
            "ix_payment_attempts_refund_changed",
            "refund_changed_at",
            postgresql_where=text("refund_changed_at IS NOT NULL"),
        ),
        Index(
            "ix_payment_attempts_recovery_queue",
            "recovery_eligible",
            "updated_at",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )
    provider: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="razorpay",
        server_default="razorpay",
    )
    provider_payment_id: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
    )
    # Set by the purchase service in the same transaction as every projection.
    purchase_id: Mapped[UUID | None] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey(
            "purchases.id",
            ondelete="RESTRICT",
        ),
        nullable=True,
        index=True,
    )
    account_id: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
    )
    # The shop's purchase number and our own recovery action, when the payment names
    # them. Both only ever group payments together; neither can authorize anything.
    merchant_reference: Mapped[str | None] = mapped_column(String(128), nullable=True)
    recovery_action_id: Mapped[UUID | None] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        nullable=True,
    )
    amount_refunded_minor: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        default=0,
        server_default="0",
    )
    # The rest of the picture of its refunds (domain/payments/refunds.py). "Returned" above is
    # only what was processed and did not fail.
    refund_started_minor: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    refund_unclear_minor: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    refund_unclear_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # The newest total on the payment itself, and from when it is.
    refund_said_minor: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    refund_said_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # When we last heard something new about a refund. Empty: never, or before this was kept.
    refund_changed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    provider_order_id: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
        index=True,
    )
    amount_minor: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )
    currency: Mapped[str] = mapped_column(
        String(3),
        nullable=False,
    )
    method: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )
    payment_created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    current_state: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="unknown",
        server_default="unknown",
    )
    state_version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )
    state_provider_event_id: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
    )
    state_webhook_event_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey(
            "webhook_events.id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    state_event_created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    error_code: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
    )
    error_description: Mapped[str | None] = mapped_column(
        String(1000),
        nullable=True,
    )
    error_source: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
    )
    error_step: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
    )
    error_reason: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
    )

    recovery_eligible: Mapped[bool] = mapped_column(
        nullable=False,
        default=False,
        server_default=false(),
    )
    recovery_stopped_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    recovery_stop_reason: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
    )
    late_authorization_detected_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class PaymentStateTransition(Base):
    """Immutable audit record for one processed payment lifecycle event."""

    __tablename__ = "payment_state_transitions"
    __table_args__ = (
        UniqueConstraint(
            "webhook_event_id",
            name="uq_payment_state_transitions_webhook_event_id",
        ),
        CheckConstraint(
            (
                "previous_state IN "
                "('unknown', 'created', 'failed', 'authorized', "
                "'captured', 'refunded')"
            ),
            name="ck_payment_state_transitions_previous_state",
        ),
        CheckConstraint(
            (
                "incoming_state IN "
                "('unknown', 'created', 'failed', 'authorized', "
                "'captured', 'refunded')"
            ),
            name="ck_payment_state_transitions_incoming_state",
        ),
        CheckConstraint(
            (
                "resulting_state IN "
                "('unknown', 'created', 'failed', 'authorized', "
                "'captured', 'refunded')"
            ),
            name="ck_payment_state_transitions_resulting_state",
        ),
        CheckConstraint(
            "outcome IN ('applied', 'ignored')",
            name="ck_payment_state_transitions_outcome",
        ),
        CheckConstraint(
            "resulting_version >= 0",
            name="ck_payment_state_transitions_resulting_version",
        ),
        CheckConstraint(
            (
                "evidence_source IN ('provider_payment_api', 'provider_order_api', "
                "'verified_webhook', 'merchant_database', 'recovery_state', "
                "'reconciliation', 'payment_lab', 'recovery_link')"
            ),
            name="ck_payment_state_transitions_evidence_source",
        ),
        CheckConstraint(
            (
                "delivery_classification IN "
                "('on_time', 'delayed', 'reordered', 'provider_reconciled', 'stale')"
            ),
            name="ck_payment_state_transitions_delivery_classification",
        ),
        CheckConstraint(
            "delivery_latency_ms >= 0",
            name="ck_payment_state_transitions_delivery_latency_ms",
        ),
        Index(
            "ix_payment_state_transitions_attempt_processed",
            "payment_attempt_id",
            "processed_at",
        ),
        Index(
            "ix_payment_state_transitions_event_created",
            "event_created_at",
        ),
        Index(
            "ix_payment_state_transitions_outcome_processed",
            "outcome",
            "processed_at",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )
    payment_attempt_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey(
            "payment_attempts.id",
            ondelete="CASCADE",
        ),
        nullable=False,
        index=True,
    )
    webhook_event_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey(
            "webhook_events.id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    provider_event_id: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
    )
    event_type: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
    )

    previous_state: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
    )
    incoming_state: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
    )
    resulting_state: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
    )
    resulting_version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )
    outcome: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
    )
    reason: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )
    evidence_source: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="verified_webhook",
        server_default="verified_webhook",
    )
    delivery_classification: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="on_time",
        server_default="on_time",
    )
    delivery_latency_ms: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        default=0,
        server_default="0",
    )
    late_authorization: Mapped[bool] = mapped_column(
        nullable=False,
        default=False,
        server_default=false(),
    )
    stop_recovery: Mapped[bool] = mapped_column(
        nullable=False,
        default=False,
        server_default=false(),
    )
    event_created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    processed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
