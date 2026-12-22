from datetime import datetime
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, DateTime, Index, String, Text, text
from sqlalchemy.dialects.postgresql import UUID as PostgreSQLUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class RecoveryStopScope(StrEnum):
    GLOBAL = "global"
    ACCOUNT = "account"


class RecoveryStop(Base):
    """An operator's emergency stop. The row is also its permanent record.

    While it is active no link is created and no customer is contacted. Links that
    must be withdrawn are still withdrawn, and lost answers are still looked up.
    """

    __tablename__ = "recovery_stops"
    __table_args__ = (
        CheckConstraint(
            "(scope = 'global' AND account_id IS NULL) "
            "OR (scope = 'account' AND account_id IS NOT NULL)",
            name="ck_recovery_stops_scope",
        ),
        CheckConstraint(
            "(released_at IS NULL AND released_by IS NULL AND release_reason IS NULL) "
            "OR (released_at IS NOT NULL AND released_by IS NOT NULL "
            "AND release_reason IS NOT NULL)",
            name="ck_recovery_stops_release",
        ),
        Index(
            "uq_recovery_stops_active",
            text("COALESCE(account_id, '')"),
            unique=True,
            postgresql_where=text("released_at IS NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )
    scope: Mapped[str] = mapped_column(String(16), nullable=False)
    account_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    activated_by: Mapped[str] = mapped_column(String(128), nullable=False)
    activated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    release_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    released_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    released_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
