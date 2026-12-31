from datetime import date, datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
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
        CheckConstraint(
            "pause_state IN ('none', 'waiting', 'escalated', 'overdue', 'resolved') "
            "AND (cardinality(review_reasons) = 0) = (pause_state = 'none') "
            "AND (resolved_at IS NOT NULL) = (pause_state = 'resolved') "
            "AND (pause_state NOT IN ('escalated', 'overdue') OR pause_escalated_at IS NOT NULL)",
            name="ck_customer_messages_pause_state",
        ),
        CheckConstraint(
            "ai_review_reasons <@ review_reasons", name="ck_customer_messages_ai_reasons"
        ),
        Index(
            "ix_customer_messages_pause_due",
            "pause_due_at",
            postgresql_where=sql_text(
                "pause_due_at IS NOT NULL AND pause_state IN ('waiting', 'escalated')"
            ),
        ),
        Index("ix_customer_messages_purchase", "purchase_id", "received_at"),
        Index(
            "ix_customer_messages_promise_waits",
            "received_at",
            postgresql_where=sql_text("promise_looked_at IS NULL AND text IS NOT NULL"),
        ),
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
    # Those of them that only an AI reader saw.
    ai_review_reasons: Mapped[list[str]] = mapped_column(
        ARRAY(String(32)), nullable=False, server_default=sql_text("'{}'")
    )
    pause_state: Mapped[str] = mapped_column(
        String(16), nullable=False, default="none", server_default="none"
    )
    # When a pause caused only by language or an AI is looked at again. Empty for any other pause.
    pause_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    pause_escalated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    resolution: Mapped[str | None] = mapped_column(Text, nullable=True)
    # When it was last read for a day the customer named for paying. Empty: it waits for that.
    promise_looked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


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
    # Recorded for comparison only: it changed nothing. False for the rules, and for a model that
    # could add care ("assist"). Who read it stands in ``reader``.
    shadow: Mapped[bool] = mapped_column(Boolean, nullable=False)
    read_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class CustomerMessageAIJob(Base):
    """One message that an AI reader should compare with the rules, from the queue to its receipt.

    The job is written with the message, so a crash loses nothing. Whatever happens to it, the
    rules have acted already and stay in force.
    """

    __tablename__ = "customer_message_ai_jobs"
    __table_args__ = (
        UniqueConstraint("message_id", name="uq_customer_message_ai_jobs_message"),
        CheckConstraint(
            "state IN ('queued', 'running', 'compared', 'fell_back')",
            name="ck_customer_message_ai_jobs_state",
        ),
        CheckConstraint(
            "(state = 'running') = (lease_token IS NOT NULL) "
            "AND (lease_token IS NULL) = (lease_expires_at IS NULL) "
            "AND (state IN ('compared', 'fell_back')) = (finished_at IS NOT NULL) "
            "AND (state <> 'fell_back' OR reason IS NOT NULL) "
            "AND (state = 'compared') = (receipt IS NOT NULL)",
            name="ck_customer_message_ai_jobs_lifecycle",
        ),
        CheckConstraint("attempt_count >= 0", name="ck_customer_message_ai_jobs_attempts"),
        Index(
            "ix_customer_message_ai_jobs_due",
            "next_attempt_at",
            postgresql_where=sql_text("state IN ('queued', 'running')"),
        ),
        Index(
            "ix_customer_message_ai_jobs_holding",
            "give_up_at",
            postgresql_where=sql_text("holds_contact AND state IN ('queued', 'running')"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PostgreSQLUUID(as_uuid=True), primary_key=True, default=uuid4)
    message_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("customer_messages.id", ondelete="CASCADE"),
        nullable=False,
    )
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="queued")
    # Why the rules decided alone, or why the last try failed. Never words of the message.
    reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    give_up_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # Nothing is sent to this customer while the job is open: a model that may add care reads it.
    # It is written with the job, so no change of a mode and no restart ends the wait.
    holds_contact: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=sql_text("false")
    )
    # Only the holder of the lease may finish the job. A late answer is counted and not used.
    lease_token: Mapped[UUID | None] = mapped_column(PostgreSQLUUID(as_uuid=True), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # What rules and AI said, what the AI alone would change, and that nothing was changed.
    receipt: Mapped[dict[str, object] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class CustomerMessageAIAttempt(Base):
    """One request to a provider, written down before it is sent."""

    __tablename__ = "customer_message_ai_attempts"
    __table_args__ = (
        UniqueConstraint("job_id", "number", name="uq_customer_message_ai_attempts_number"),
        CheckConstraint(
            "outcome IN ('started', 'answered', 'failed', 'unknown')",
            name="ck_customer_message_ai_attempts_outcome",
        ),
    )

    id: Mapped[UUID] = mapped_column(PostgreSQLUUID(as_uuid=True), primary_key=True, default=uuid4)
    job_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("customer_message_ai_jobs.id", ondelete="CASCADE"),
        nullable=False,
    )
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    requested_model: Mapped[str] = mapped_column(String(128), nullable=False)
    # As the provider reports it. Empty when it gave no usable answer.
    served_model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # "unknown": the worker disappeared, so nobody knows whether the provider answered.
    outcome: Mapped[str] = mapped_column(String(16), nullable=False)
    failure: Mapped[str | None] = mapped_column(String(200), nullable=True)
    reserved_tokens: Mapped[int] = mapped_column(Integer, nullable=False)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class CustomerMessageUsage(Base):
    """How much of one limit is used on one UTC day. A single statement checks and counts."""

    __tablename__ = "customer_message_usage"
    __table_args__ = (
        CheckConstraint("used >= 0", name="ck_customer_message_usage_used"),
        CheckConstraint(
            "scope IN ('purchase', 'shop', 'provider') "
            "AND what IN ('messages', 'ai_calls', 'ai_tokens', 'guard_questions')",
            name="ck_customer_message_usage_names",
        ),
    )

    scope: Mapped[str] = mapped_column(String(16), primary_key=True)
    # The purchase ID, the shop's account or the provider's name.
    subject: Mapped[str] = mapped_column(String(128), primary_key=True)
    what: Mapped[str] = mapped_column(String(16), primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    used: Mapped[int] = mapped_column(BigInteger, nullable=False)


class AIProviderCircuit(Base):
    """After a provider failed, nobody asks it until ``open_until``. All workers share this row."""

    __tablename__ = "ai_provider_circuits"
    __table_args__ = (
        CheckConstraint("failures >= 0", name="ck_ai_provider_circuits_failures"),
        CheckConstraint(
            "needs_operator = false OR reason IS NOT NULL", name="ck_ai_provider_circuits_reason"
        ),
    )

    provider: Mapped[str] = mapped_column(String(64), primary_key=True)
    failures: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    open_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # A refused key or model does not heal by waiting.
    needs_operator: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
