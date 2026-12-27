from datetime import datetime
from enum import StrEnum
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
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PostgreSQLUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class PurchaseReferenceType(StrEnum):
    """What identifies the purchase.

    ``merchant`` is the shop's own purchase number, scoped to its account. Several
    Razorpay orders can carry the same one, and all of them join that purchase.
    """

    ORDER = "order"
    PAYMENT = "payment"
    MERCHANT = "merchant"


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
    # On the original order, through an address of ours. Nothing writes it yet.
    RESUMED_ORDER = "resumed_order"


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
            "reference_type IN ('order', 'payment', 'merchant')",
            name="ck_purchases_reference_type",
        ),
        CheckConstraint(
            "status IN ('unpaid', 'paid')",
            name="ck_purchases_status",
        ),
        CheckConstraint(
            "paid_source IS NULL OR paid_source IN "
            "('customer_payment', 'recovery_link', 'resumed_order')",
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
        CheckConstraint(
            (
                "(joined_into_id IS NULL AND joined_at IS NULL) "
                "OR (joined_into_id IS NOT NULL AND joined_into_id <> id)"
            ),
            name="ck_purchases_join",
        ),
        CheckConstraint(
            "paid_recovery_case_id IS NULL OR paid_source IN ('recovery_link', 'resumed_order')",
            name="ck_purchases_paid_recovery_case",
        ),
        Index(
            "ix_purchases_joined_into",
            "joined_into_id",
            postgresql_where=text("joined_into_id IS NOT NULL"),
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
    provider_reference: Mapped[str] = mapped_column(String(300), nullable=False)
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
    # The case whose link was paid. Any other case on the purchase must stop.
    paid_recovery_case_id: Mapped[UUID | None] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey(
            "recovery_cases.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_purchases_paid_recovery_case_id",
        ),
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
    # Set when this row is another reference to a purchase that already exists.
    # Without joined_at the join is agreed but its cases have not been moved yet,
    # and no new link or message may be sent for either purchase.
    joined_into_id: Mapped[UUID | None] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("purchases.id", ondelete="RESTRICT"),
        nullable=True,
    )
    joined_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    # When the shop's purchase number was last read from the Razorpay order.
    merchant_reference_checked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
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
