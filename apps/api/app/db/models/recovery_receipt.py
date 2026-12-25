"""Receipts of whole recoveries. A receipt that was issued is never written again."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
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


class RecoveryReceipt(Base):
    """One version of the receipt of one case, or of a purchase that needed no case.

    There are no foreign keys on purpose: a receipt stays readable when what it describes is
    gone, and its check then says that the evidence is unavailable.
    """

    __tablename__ = "recovery_receipts"
    __table_args__ = (
        UniqueConstraint("document_sha256", name="uq_recovery_receipts_document"),
        CheckConstraint("receipt_number >= 1", name="ck_recovery_receipts_number"),
        CheckConstraint(
            "recovery_case_id IS NOT NULL OR purchase_id IS NOT NULL",
            name="ck_recovery_receipts_subject",
        ),
        CheckConstraint("stage IN ('in_progress', 'closed')", name="ck_recovery_receipts_stage"),
        CheckConstraint(
            "document_sha256 ~ '^[0-9a-f]{64}$' AND content_sha256 ~ '^[0-9a-f]{64}$'",
            name="ck_recovery_receipts_hashes",
        ),
        Index(
            "uq_recovery_receipts_case_number",
            "recovery_case_id",
            "receipt_number",
            unique=True,
            postgresql_where=text("recovery_case_id IS NOT NULL"),
        ),
        Index(
            "uq_recovery_receipts_purchase_number",
            "purchase_id",
            "receipt_number",
            unique=True,
            postgresql_where=text("recovery_case_id IS NULL"),
        ),
        Index(
            "uq_recovery_receipts_case_newest",
            "recovery_case_id",
            unique=True,
            postgresql_where=text("recovery_case_id IS NOT NULL AND superseded_at IS NULL"),
        ),
        Index(
            "uq_recovery_receipts_purchase_newest",
            "purchase_id",
            unique=True,
            postgresql_where=text("recovery_case_id IS NULL AND superseded_at IS NULL"),
        ),
        Index("ix_recovery_receipts_purchase", "purchase_id"),
        Index("ix_recovery_receipts_account", "account_id", "issued_at"),
    )

    id: Mapped[UUID] = mapped_column(PostgreSQLUUID(as_uuid=True), primary_key=True, default=uuid4)
    account_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    purchase_id: Mapped[UUID | None] = mapped_column(PostgreSQLUUID(as_uuid=True), nullable=True)
    recovery_case_id: Mapped[UUID | None] = mapped_column(
        PostgreSQLUUID(as_uuid=True), nullable=True
    )
    receipt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    schema_version: Mapped[str] = mapped_column(String(64), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    stage: Mapped[str] = mapped_column(String(16), nullable=False)
    missing: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    document: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False)
    document_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    previous_receipt_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # The rest only says when to look again. It is not part of the receipt and proves nothing.
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    seen_case_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    seen_purchase_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    seen_decision_id: Mapped[UUID | None] = mapped_column(
        PostgreSQLUUID(as_uuid=True), nullable=True
    )
    seen_audit_sequence: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # When a newer version took its place.
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
