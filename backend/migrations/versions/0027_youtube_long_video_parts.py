"""long YouTube videos made in parts (D-108)

Revision ID: 0027
Revises: 0026
Create Date: 2026-12-28 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0027"
down_revision: str | Sequence[str] | None = "0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_STATUSES = (
    "status IN ('queued','planning','assets_ready',"
    "'rendering','uploading','completed','failed','cancelled')"
)
# A long video waits in `parts` while its parts are made, then `assembling` while one worker
# joins them (D-108).
_NEW_STATUSES = (
    "status IN ('queued','planning','assets_ready','rendering','uploading',"
    "'parts','assembling','completed','failed','cancelled')"
)
_OLD_CREDITS = "credits_held > 0 OR (edited_from_id IS NOT NULL AND credits_held = 0)"
# A part holds nothing: its long video holds the credits (D-108). An edit is free (D-106).
_NEW_CREDITS = (
    "credits_held > 0 OR "
    "((edited_from_id IS NOT NULL OR parent_id IS NOT NULL) AND credits_held = 0)"
)


def upgrade() -> None:
    """Upgrade schema. Existing videos are neither long videos nor parts."""
    op.add_column(
        "youtube_jobs",
        sa.Column(
            "parent_id",
            sa.Text(),
            sa.ForeignKey("youtube_jobs.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    op.add_column("youtube_jobs", sa.Column("part_index", sa.Integer(), nullable=True))
    op.add_column("youtube_jobs", sa.Column("part_count", sa.Integer(), nullable=True))
    op.add_column("youtube_jobs", sa.Column("part_plan", sa.JSON(), nullable=True))
    op.create_index("ix_youtube_jobs_parent", "youtube_jobs", ["parent_id"])
    op.drop_constraint("ck_youtube_jobs_status", "youtube_jobs", type_="check")
    op.create_check_constraint("ck_youtube_jobs_status", "youtube_jobs", _NEW_STATUSES)
    op.drop_constraint("ck_youtube_jobs_credits_held", "youtube_jobs", type_="check")
    op.create_check_constraint("ck_youtube_jobs_credits_held", "youtube_jobs", _NEW_CREDITS)


def downgrade() -> None:
    """Downgrade schema. Parts go; a long video still being made is marked failed for staff (its
    held credits are not touched here: only the wallet module changes wallets)."""
    op.execute("DELETE FROM youtube_jobs WHERE parent_id IS NOT NULL")
    op.execute(
        "UPDATE youtube_jobs SET status = 'failed', worker_id = NULL, lease_expires_at = NULL, "
        "needs_review = true, error = 'Stopped by a database downgrade.' "
        "WHERE status IN ('parts', 'assembling')"
    )
    op.drop_constraint("ck_youtube_jobs_credits_held", "youtube_jobs", type_="check")
    op.create_check_constraint("ck_youtube_jobs_credits_held", "youtube_jobs", _OLD_CREDITS)
    op.drop_constraint("ck_youtube_jobs_status", "youtube_jobs", type_="check")
    op.create_check_constraint("ck_youtube_jobs_status", "youtube_jobs", _OLD_STATUSES)
    op.drop_index("ix_youtube_jobs_parent", table_name="youtube_jobs")
    op.drop_column("youtube_jobs", "part_plan")
    op.drop_column("youtube_jobs", "part_count")
    op.drop_column("youtube_jobs", "part_index")
    op.drop_column("youtube_jobs", "parent_id")
