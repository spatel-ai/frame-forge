"""create youtube_schedules table (scheduled prompt execution, D-088)

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-17 12:00:00.000000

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
    op.create_table(
        "youtube_schedules",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="active"),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("language", sa.Text(), nullable=False),
        sa.Column("pipeline", sa.Text(), nullable=False),
        sa.Column("tier", sa.Text(), nullable=False),
        sa.Column("target_duration_seconds", sa.Integer(), nullable=False),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("repeat_every_minutes", sa.Integer(), nullable=True),
        sa.Column("runs_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_job_id", sa.Text(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('active','completed','failed')", name="ck_youtube_schedules_status"
        ),
        sa.CheckConstraint("tier IN ('standard','premium')", name="ck_youtube_schedules_tier"),
        sa.CheckConstraint(
            "pipeline IN ('animated-explainer','documentary-montage','cinematic')",
            name="ck_youtube_schedules_pipeline",
        ),
        sa.CheckConstraint(
            "repeat_every_minutes IS NULL OR repeat_every_minutes >= 15",
            name="ck_youtube_schedules_repeat",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_youtube_schedules_due", "youtube_schedules", ["status", "next_run_at"])
    op.create_index(
        "ix_youtube_schedules_user_created", "youtube_schedules", ["user_id", "created_at"]
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_youtube_schedules_user_created", table_name="youtube_schedules")
    op.drop_index("ix_youtube_schedules_due", table_name="youtube_schedules")
    op.drop_table("youtube_schedules")
