"""Finishing a purchase on its original order: addresses, credits and messages to the shop.

Contract: docs/contracts.md, section 36. Checks that compare the old with the new row, or look
at another table, are triggers in the migrations 5b2e7c9a4d13, 8e41d0b7c2f6, f7c2b9e4a815 and
e4a91c7d52b8.
"""

from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PostgreSQLUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

LIVE_ADDRESS_STATES = ("ready", "opened", "payment_reported")
LIVE_STATES = f"state IN {LIVE_ADDRESS_STATES}"


class CreditRoute(StrEnum):
    ORIGINAL_ORDER = "original_order"
    PAYMENT_LINK = "payment_link"


class DeliveryKind(StrEnum):
    INTENT = "recovery.intent"
    RESULT = "purchase.result"


class DeliveryStatus(StrEnum):
    WAITING = "waiting"
    SENDING = "sending"  # A worker holds it until claim_expires_at. The shop may have it already.
    CONFIRMED = "confirmed"
    NEEDS_PERSON = "needs_person"
    CANCELLED = "cancelled"


class ResumeSession(Base):
    """One address for one purchase and its original order.

    Its end says only that the address can no longer be used. It says nothing about the purchase,
    the order at Razorpay or the waiting time after a failed payment.
    """

    __tablename__ = "resume_sessions"
    __table_args__ = (
        # The action must belong to the case.
        ForeignKeyConstraint(
            ["recovery_action_id", "recovery_case_id"],
            ["recovery_actions.id", "recovery_actions.recovery_case_id"],
            name="fk_resume_sessions_action",
            ondelete="RESTRICT",
        ),
        # Only an order that this shop itself reported.
        ForeignKeyConstraint(
            ["provider", "account_id", "provider_order_id"],
            [
                "merchant_order_registrations.provider",
                "merchant_order_registrations.account_id",
                "merchant_order_registrations.provider_order_id",
            ],
            name="fk_resume_sessions_reported_order",
            ondelete="RESTRICT",
        ),
        # A worker that starts again finds its session instead of making a second one.
        UniqueConstraint("recovery_action_id", name="uq_resume_sessions_action"),
        UniqueConstraint("token_sha256", name="uq_resume_sessions_token"),
        UniqueConstraint("id", "recovery_action_id", name="uq_resume_sessions_id_action"),
        Index(
            "uq_resume_sessions_live_purchase",
            "purchase_id",
            unique=True,
            postgresql_where=text(LIVE_STATES),
        ),
        # Two purchases can turn out to be one, so the order is guarded as well.
        Index(
            "uq_resume_sessions_live_order",
            "provider",
            "account_id",
            "provider_order_id",
            unique=True,
            postgresql_where=text(LIVE_STATES),
        ),
        Index(
            "ix_resume_sessions_expiry",
            "expires_at",
            postgresql_where=text("state IN ('ready', 'opened')"),
        ),
        Index("ix_resume_sessions_purchase", "purchase_id"),
        CheckConstraint("token_sha256 ~ '^[0-9a-f]{64}$'", name="ck_resume_sessions_token"),
        CheckConstraint(
            "amount_minor > 0 AND currency ~ '^[A-Z]{3}$'", name="ck_resume_sessions_amount"
        ),
        CheckConstraint(
            "state IN ('ready', 'opened', 'payment_reported', 'paid', 'closed', 'expired')",
            name="ck_resume_sessions_state",
        ),
        CheckConstraint(
            "close_reason IS NULL OR close_reason IN ('purchase_paid', 'customer_stopped', "
            "'dispute', 'newer_order', 'purchase_joined', 'needs_person', 'recovery_ended', "
            "'purchase_ended', 'amount_changed', 'too_little_time', 'not_written')",
            name="ck_resume_sessions_close_reason",
        ),
        CheckConstraint(
            "(hint IS NULL) = (hint_diagnosis_id IS NULL) "
            "AND (hint IS NULL OR hint IN ('other_method', 'correct_details'))",
            name="ck_resume_sessions_hint",
        ),
        CheckConstraint(
            "expires_at > created_at AND expires_at <= created_at + INTERVAL '1 day'",
            name="ck_resume_sessions_lifetime",
        ),
        CheckConstraint(
            "opened_at IS NULL OR (opened_at >= created_at AND opened_at < expires_at)",
            name="ck_resume_sessions_opened_in_time",
        ),
        CheckConstraint(
            "(state <> 'ready' OR opened_at IS NULL) "
            "AND (state NOT IN ('opened', 'payment_reported', 'paid') OR opened_at IS NOT NULL) "
            "AND (payment_reported_at IS NULL) = (reported_payment_id IS NULL) "
            "AND (payment_reported_at IS NULL OR opened_at IS NOT NULL) "
            "AND (state <> 'payment_reported' OR payment_reported_at IS NOT NULL) "
            "AND (state <> 'opened' OR payment_reported_at IS NULL) "
            "AND (state = 'paid') = (paid_at IS NOT NULL) "
            "AND (paid_at IS NULL) = (paid_payment_id IS NULL)",
            name="ck_resume_sessions_progress",
        ),
        # "Paid" may follow an end, so an end can stay visible on it.
        CheckConstraint(
            "(state IN ('closed', 'expired', 'paid') OR ended_at IS NULL) "
            "AND (state NOT IN ('closed', 'expired') OR ended_at IS NOT NULL) "
            "AND (state <> 'closed' OR close_reason IS NOT NULL) "
            "AND (state <> 'expired' OR (close_reason IS NULL AND ended_at >= expires_at)) "
            "AND (close_reason IS NULL OR ended_at IS NOT NULL)",
            name="ck_resume_sessions_end",
        ),
        CheckConstraint(
            "provider_check_count >= 0 "
            "AND (provider_check_count = 0) = (last_provider_check_at IS NULL)",
            name="ck_resume_sessions_checks",
        ),
    )

    # The secret part of the address is worked out from this ID and a key. Only its hash is kept.
    id: Mapped[UUID] = mapped_column(PostgreSQLUUID(as_uuid=True), primary_key=True, default=uuid4)
    token_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    purchase_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("purchases.id", ondelete="RESTRICT"),
        nullable=False,
    )
    recovery_case_id: Mapped[UUID] = mapped_column(PostgreSQLUUID(as_uuid=True), nullable=False)
    recovery_action_id: Mapped[UUID] = mapped_column(PostgreSQLUUID(as_uuid=True), nullable=False)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    account_id: Mapped[str] = mapped_column(String(128), nullable=False)
    provider_order_id: Mapped[str] = mapped_column(String(128), nullable=False)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)

    # The sentence that our page may add, and the diagnosis it rests on. Written once. No foreign
    # key: the diagnoses stand beside the product and are never held by it.
    hint: Mapped[str | None] = mapped_column(String(24), nullable=True)
    hint_diagnosis_id: Mapped[UUID | None] = mapped_column(
        PostgreSQLUUID(as_uuid=True), nullable=True
    )

    state: Mapped[str] = mapped_column(
        String(24), nullable=False, default="ready", server_default="ready"
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # What the browser said, with a valid signature of Razorpay. A hint, never a payment.
    payment_reported_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    reported_payment_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # What Razorpay confirmed.
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    paid_payment_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # When the address was closed or expired.
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    close_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # Reads of the order at Razorpay are limited for each address.
    provider_check_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    last_provider_check_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class ResumeSessionHint(Base):
    """One sentence that an open page gave about the newest failure. Never changed afterwards.

    The address keeps the hint it was made with. This stands beside it: one row for each diagnosis,
    however often the page is opened.
    """

    __tablename__ = "resume_session_hints"
    __table_args__ = (
        UniqueConstraint(
            "resume_session_id", "diagnosis_id", name="uq_resume_session_hints_diagnosis"
        ),
        CheckConstraint(
            "hint IN ('other_method', 'correct_details')", name="ck_resume_session_hints_hint"
        ),
    )

    id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    resume_session_id: Mapped[UUID] = mapped_column(
        ForeignKey(
            "resume_sessions.id", name="fk_resume_session_hints_address", ondelete="RESTRICT"
        ),
        nullable=False,
    )
    diagnosis_id: Mapped[UUID] = mapped_column(
        ForeignKey(
            "failure_diagnoses.id", name="fk_resume_session_hints_diagnosis", ondelete="RESTRICT"
        ),
        nullable=False,
    )
    hint: Mapped[str] = mapped_column(String(24), nullable=False)
    given_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class RecoveryCredit(Base):
    """One confirmed payment that came back by one of our routes. At most one per purchase.

    It says by which route the customer paid. It does not say that the customer would not have
    paid without us: extra money is only ever estimated with a control group (DEC-203). Amounts
    given back later stand in the ledger, not here.
    """

    __tablename__ = "recovery_credits"
    __table_args__ = (
        ForeignKeyConstraint(
            ["provider", "provider_payment_id"],
            ["payment_attempts.provider", "payment_attempts.provider_payment_id"],
            name="fk_recovery_credits_payment",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["recovery_action_id", "recovery_case_id"],
            ["recovery_actions.id", "recovery_actions.recovery_case_id"],
            name="fk_recovery_credits_action",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["resume_session_id", "recovery_action_id"],
            ["resume_sessions.id", "resume_sessions.recovery_action_id"],
            name="fk_recovery_credits_session",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("purchase_id", name="uq_recovery_credits_purchase"),
        UniqueConstraint("provider", "provider_payment_id", name="uq_recovery_credits_payment"),
        UniqueConstraint("recovery_action_id", name="uq_recovery_credits_action"),
        CheckConstraint(
            "amount_minor > 0 AND currency ~ '^[A-Z]{3}$'", name="ck_recovery_credits_amount"
        ),
        CheckConstraint(
            "(route = 'original_order' AND resume_session_id IS NOT NULL "
            "AND payment_link_id IS NULL "
            "AND basis IN ('reported_by_address', 'paid_while_address_open')) "
            "OR (route = 'payment_link' AND resume_session_id IS NULL "
            "AND payment_link_id IS NOT NULL AND basis = 'paid_on_link')",
            name="ck_recovery_credits_route",
        ),
    )

    id: Mapped[UUID] = mapped_column(PostgreSQLUUID(as_uuid=True), primary_key=True, default=uuid4)
    purchase_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("purchases.id", ondelete="RESTRICT"),
        nullable=False,
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_payment_id: Mapped[str] = mapped_column(String(128), nullable=False)
    recovery_case_id: Mapped[UUID] = mapped_column(PostgreSQLUUID(as_uuid=True), nullable=False)
    recovery_action_id: Mapped[UUID] = mapped_column(PostgreSQLUUID(as_uuid=True), nullable=False)
    route: Mapped[str] = mapped_column(String(24), nullable=False)
    basis: Mapped[str] = mapped_column(String(32), nullable=False)
    resume_session_id: Mapped[UUID | None] = mapped_column(
        PostgreSQLUUID(as_uuid=True), nullable=True
    )
    payment_link_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    credited_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class MerchantDelivery(Base):
    """One signed message to a shop, kept until the shop confirms it or a person takes over.

    The message is stored without the address of the customer, because the address holds the
    secret. It is put back from the session before each try, and ``body_sha256`` proves that the
    bytes are the same every time. Signatures belong to one try and are not stored.
    """

    __tablename__ = "merchant_deliveries"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_merchant_deliveries_key"),
        UniqueConstraint("purchase_id", "sequence", name="uq_merchant_deliveries_sequence"),
        Index(
            "uq_merchant_deliveries_intent",
            "resume_session_id",
            unique=True,
            postgresql_where=text("kind = 'recovery.intent'"),
        ),
        Index(
            "ix_merchant_deliveries_due",
            "next_attempt_at",
            postgresql_where=text("status = 'waiting'"),
        ),
        Index(
            "ix_merchant_deliveries_claimed",
            "claim_expires_at",
            postgresql_where=text("status = 'sending'"),
        ),
        CheckConstraint(
            "kind IN ('recovery.intent', 'purchase.result') "
            "AND (kind <> 'recovery.intent' OR resume_session_id IS NOT NULL)",
            name="ck_merchant_deliveries_kind",
        ),
        CheckConstraint("sequence >= 1", name="ck_merchant_deliveries_sequence"),
        CheckConstraint("body_sha256 ~ '^[0-9a-f]{64}$'", name="ck_merchant_deliveries_body"),
        # A comparison with something missing must refuse, so no plain "=" here.
        CheckConstraint(
            "message ->> 'type' IS NOT DISTINCT FROM kind "
            "AND message ->> 'event_id' IS NOT DISTINCT FROM id::text "
            "AND message ->> 'sequence' IS NOT DISTINCT FROM sequence::text",
            name="ck_merchant_deliveries_message",
        ),
        CheckConstraint(
            "NOT jsonb_exists(message, 'pay_url') "
            "AND (message - 'purchase_number')::text !~ '/r/[A-Za-z0-9_-]{43}'",
            name="ck_merchant_deliveries_no_address",
        ),
        CheckConstraint(
            "status IN ('waiting', 'sending', 'confirmed', 'needs_person', 'cancelled')",
            name="ck_merchant_deliveries_status",
        ),
        CheckConstraint(
            "(status = 'waiting') = (next_attempt_at IS NOT NULL) "
            "AND (status = 'sending') = (claim_token IS NOT NULL) "
            "AND (claim_token IS NULL) = (claim_expires_at IS NULL) "
            "AND (status = 'confirmed') = (confirmed_at IS NOT NULL) "
            "AND (status NOT IN ('needs_person', 'cancelled') OR problem IS NOT NULL)",
            name="ck_merchant_deliveries_lifecycle",
        ),
        CheckConstraint(
            "attempt_count >= 0 AND (attempt_count = 0) = (last_attempt_at IS NULL) "
            "AND (status NOT IN ('sending', 'confirmed') OR attempt_count >= 1)",
            name="ck_merchant_deliveries_attempts",
        ),
        CheckConstraint(
            "outcome IS NULL OR (outcome IN ('written', 'not_written', 'unclear') "
            "AND kind = 'recovery.intent' AND attempt_count >= 1)",
            name="ck_merchant_deliveries_outcome",
        ),
        CheckConstraint(
            "(outcome IS NULL) = (outcome_at IS NULL) "
            "AND (outcome IS NOT DISTINCT FROM 'not_written') = (outcome_reason IS NOT NULL) "
            "AND (outcome_conflict_at IS NULL OR outcome IS NOT NULL)",
            name="ck_merchant_deliveries_outcome_parts",
        ),
        # Only a letter that was certainly never written gives the contact back.
        CheckConstraint(
            "returned_contact_at IS NULL "
            "OR (outcome IS NOT DISTINCT FROM 'not_written' AND outcome_conflict_at IS NULL)",
            name="ck_merchant_deliveries_returned_contact",
        ),
    )

    # The event_id of the message. The same for every try.
    id: Mapped[UUID] = mapped_column(PostgreSQLUUID(as_uuid=True), primary_key=True, default=uuid4)
    # Worked out from what the message is about, so a repeated step finds this row.
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    account_id: Mapped[str] = mapped_column(String(128), nullable=False)
    purchase_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("purchases.id", ondelete="RESTRICT"),
        nullable=False,
    )
    resume_session_id: Mapped[UUID | None] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("resume_sessions.id", ondelete="RESTRICT"),
        nullable=True,
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    message: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    body_sha256: Mapped[str] = mapped_column(String(64), nullable=False)

    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="waiting", server_default="waiting"
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Counted before the request leaves, so a crash cannot hide a try.
    attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    claim_token: Mapped[UUID | None] = mapped_column(PostgreSQLUUID(as_uuid=True), nullable=True)
    claim_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # A short word of ours, never the answer of the shop.
    problem: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # What the shop said about its letter for this message. The first word stays. Another one later
    # only marks the contradiction. No word at all counts like a letter that may have arrived.
    outcome: Mapped[str | None] = mapped_column(String(16), nullable=True)
    outcome_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    outcome_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    outcome_conflict_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # When the contact was counted that does not count any more. Empty: it counts.
    returned_contact_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
