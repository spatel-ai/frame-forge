"""scene-by-scene edits of YouTube videos (D-106)

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-23 20:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0026"
down_revision: str | Sequence[str] | None = "0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_CREDITS = "credits_held > 0"
# An edit is free (D-106): it holds 0 credits, and only an edit may.
_NEW_CREDITS = "credits_held > 0 OR (edited_from_id IS NOT NULL AND credits_held = 0)"


def upgrade() -> None:
    """Upgrade schema. Existing videos are not edits and keep no recipe."""
    op.add_column(
        "youtube_jobs",
        sa.Column(
            "edited_from_id",
            sa.Text(),
            sa.ForeignKey("youtube_jobs.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.add_column("youtube_jobs", sa.Column("edit_request", sa.JSON(), nullable=True))
    op.add_column(
        "youtube_jobs", sa.Column("recipe_expires_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_index("ix_youtube_jobs_edited_from", "youtube_jobs", ["edited_from_id"])
    op.drop_constraint("ck_youtube_jobs_credits_held", "youtube_jobs", type_="check")
    op.create_check_constraint("ck_youtube_jobs_credits_held", "youtube_jobs", _NEW_CREDITS)


def downgrade() -> None:
    """Downgrade schema. Edit rows hold no credits, which the old rule forbids, so they go."""
    op.execute("DELETE FROM youtube_jobs WHERE edited_from_id IS NOT NULL AND credits_held = 0")
    op.drop_constraint("ck_youtube_jobs_credits_held", "youtube_jobs", type_="check")
    op.create_check_constraint("ck_youtube_jobs_credits_held", "youtube_jobs", _OLD_CREDITS)
    op.drop_index("ix_youtube_jobs_edited_from", table_name="youtube_jobs")
    op.drop_column("youtube_jobs", "recipe_expires_at")
    op.drop_column("youtube_jobs", "edit_request")
    op.drop_column("youtube_jobs", "edited_from_id")
