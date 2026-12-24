from datetime import datetime
from enum import StrEnum
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PostgreSQLUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class ContactPermissionSource(StrEnum):
    SHOP_ORDER = "shop_order"
    OPERATOR = "operator"
    CUSTOMER_MESSAGE = "customer_message"


class ContactPermission(Base):
    """One recorded yes or no to being contacted. Rows are added, never changed.

    A yes from the shop covers one purchase. A no can also cover a person, who is known
    only by a keyed fingerprint. No phone number or email address is stored.
    """

    __tablename__ = "contact_permissions"
    __table_args__ = (
        CheckConstraint(
            "(purchase_id IS NOT NULL AND contact_fingerprint IS NULL) "
            "OR (purchase_id IS NULL AND contact_fingerprint IS NOT NULL)",
            name="ck_contact_permissions_subject",
        ),
        CheckConstraint(
            "(contact_fingerprint IS NULL) = (fingerprint_key_id IS NULL)",
            name="ck_contact_permissions_fingerprint_key",
        ),
        CheckConstraint(
            "channel IS NULL OR channel IN ('email', 'sms')",
            name="ck_contact_permissions_channel",
        ),
        CheckConstraint(
            "decision IN ('granted', 'withdrawn')",
            name="ck_contact_permissions_decision",
        ),
        CheckConstraint(
            "source IN ('shop_order', 'operator', 'customer_message')",
            name="ck_contact_permissions_source",
        ),
        CheckConstraint(
            "source <> 'customer_message' OR decision = 'withdrawn'",
            name="ck_contact_permissions_message_only_stops",
        ),
        Index("ix_contact_permissions_purchase", "purchase_id", "sequence"),
        Index("ix_contact_permissions_person", "contact_fingerprint", "sequence"),
        Index(
            "uq_contact_permissions_shop_order",
            "purchase_id",
            "channel",
            unique=True,
            postgresql_where=text("source = 'shop_order'"),
        ),
    )

    # The order in which answers were recorded. The latest one counts.
    sequence: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    account_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    purchase_id: Mapped[UUID | None] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("purchases.id", ondelete="CASCADE"),
        nullable=True,
    )
    contact_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    fingerprint_key_id: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # Empty means every channel.
    channel: Mapped[str | None] = mapped_column(String(16), nullable=True)
    decision: Mapped[str] = mapped_column(String(16), nullable=False)
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    evidence: Mapped[str] = mapped_column(Text, nullable=False)
    recorded_by: Mapped[str] = mapped_column(String(128), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
