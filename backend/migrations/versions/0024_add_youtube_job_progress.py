"""add progress (customer-facing step messages) to youtube_jobs (D-101)

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-22 18:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0024"
down_revision: str | Sequence[str] | None = "0023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema. Existing rows have no progress."""
    op.add_column("youtube_jobs", sa.Column("progress", sa.JSON(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("youtube_jobs", "progress")
