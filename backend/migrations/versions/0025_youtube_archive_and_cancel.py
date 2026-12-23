"""archive and cancel YouTube jobs instead of deleting them (D-105)

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-23 15:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0025"
down_revision: str | Sequence[str] | None = "0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD = "status IN ('queued','planning','assets_ready','rendering','uploading','completed','failed')"
_NEW = (
    "status IN ('queued','planning','assets_ready','rendering','uploading','completed','failed',"
    "'cancelled')"
)


def upgrade() -> None:
    """Upgrade schema. Existing jobs are not archived."""
    op.add_column(
        "youtube_jobs", sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.drop_constraint("ck_youtube_jobs_status", "youtube_jobs", type_="check")
    op.create_check_constraint("ck_youtube_jobs_status", "youtube_jobs", _NEW)


def downgrade() -> None:
    """Downgrade schema. Cancelled jobs become failed ones, the closest older status."""
    op.execute("UPDATE youtube_jobs SET status = 'failed' WHERE status = 'cancelled'")
    op.drop_constraint("ck_youtube_jobs_status", "youtube_jobs", type_="check")
    op.create_check_constraint("ck_youtube_jobs_status", "youtube_jobs", _OLD)
    op.drop_column("youtube_jobs", "archived_at")
