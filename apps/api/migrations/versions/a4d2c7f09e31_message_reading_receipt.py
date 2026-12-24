"""Which provider and model read a customer message, and what that used

Revision ID: a4d2c7f09e31
Revises: c91e4a7d5b20
Create Date: 2026-12-24 08:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "a4d2c7f09e31"
down_revision: str | Sequence[str] | None = "c91e4a7d5b20"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "customer_message_readings",
        sa.Column("receipt", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("customer_message_readings", "receipt")
