"""add idempotency_key column and unique index to youtube_jobs

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-16 13:55:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0021"
down_revision: str | Sequence[str] | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("youtube_jobs", sa.Column("idempotency_key", sa.Text(), nullable=True))
    op.create_index(
        "ix_youtube_jobs_user_idempotency_key",
        "youtube_jobs",
        ["user_id", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_youtube_jobs_user_idempotency_key", table_name="youtube_jobs")
    op.drop_column("youtube_jobs", "idempotency_key")
