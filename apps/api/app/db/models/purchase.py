from datetime import datetime
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import UUID as PostgreSQLUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class PurchaseReferenceType(StrEnum):
    ORDER = "order"
    PAYMENT = "payment"


class PurchaseStatus(StrEnum):
    """Whether any payment for the purchase has succeeded.

    ``paid`` includes an authorized payment. Money may not be captured yet, but
    asking the customer to pay again would already be unsafe.
    """

    UNPAID = "unpaid"
    PAID = "paid"


class PurchasePaidSource(StrEnum):
    CUSTOMER_PAYMENT = "customer_payment"
    RECOVERY_LINK = "recovery_link"


class Purchase(Base):
    """One thing the customer is buying, across every payment attempt for it."""

    __tablename__ = "purchases"
    __table_args__ = (
        UniqueConstraint(
            "provider",
            "provider_reference",
            name="uq_purchases_provider_reference",
        ),
        CheckConstraint(
            "reference_type IN ('order', 'payment')",
            name="ck_purchases_reference_type",
        ),
        CheckConstraint(
            "status IN ('unpaid', 'paid')",
            name="ck_purchases_status",
        ),
        CheckConstraint(
            "paid_source IS NULL OR paid_source IN ('customer_payment', 'recovery_link')",
            name="ck_purchases_paid_source",
        ),
        CheckConstraint(
            (
                "(status = 'unpaid' AND paid_at IS NULL AND paid_source IS NULL "
                "AND paid_provider_payment_id IS NULL "
                "AND possible_double_payment_at IS NULL) "
                "OR (status = 'paid' AND paid_at IS NOT NULL AND paid_source IS NOT NULL)"
            ),
            name="ck_purchases_lifecycle",
        ),
        CheckConstraint(
            "amount_minor >= 0",
            name="ck_purchases_amount_minor",
        ),
        CheckConstraint(
            "version >= 0",
            name="ck_purchases_version",
        ),
        Index(
            "ix_purchases_status_updated",
            "status",
            "updated_at",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    reference_type: Mapped[str] = mapped_column(String(16), nullable=False)
    provider_reference: Mapped[str] = mapped_column(String(128), nullable=False)
    account_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)

    status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default=PurchaseStatus.UNPAID.value,
        server_default=PurchaseStatus.UNPAID.value,
    )
    paid_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    paid_source: Mapped[str | None] = mapped_column(String(32), nullable=True)
    paid_provider_payment_id: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
    )
    possible_double_payment_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    possible_double_payment_id: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
    )
    version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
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
