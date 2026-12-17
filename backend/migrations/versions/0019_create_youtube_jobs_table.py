"""create youtube_jobs table for OpenMontage YouTube video pipeline

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-16 12:15:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0019"
down_revision: str | Sequence[str] | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

YOUTUBE_STATUSES = (
    "queued",
    "planning",
    "assets_ready",
    "rendering",
    "uploading",
    "completed",
    "failed",
)

YOUTUBE_TIERS = ("standard", "premium")

YOUTUBE_PIPELINES = (
    "animated-explainer",
    "documentary-montage",
    "cinematic",
)


def upgrade() -> None:
    """Upgrade schema."""
    statuses = ", ".join(f"'{s}'" for s in YOUTUBE_STATUSES)
    tiers = ", ".join(f"'{t}'" for t in YOUTUBE_TIERS)
    pipelines = ", ".join(f"'{p}'" for p in YOUTUBE_PIPELINES)
    op.create_table(
        "youtube_jobs",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="queued"),
        sa.Column("tier", sa.Text(), nullable=False, server_default="standard"),
        sa.Column("pipeline", sa.Text(), nullable=False, server_default="animated-explainer"),
        sa.Column("language", sa.Text(), nullable=False),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("target_duration_seconds", sa.Integer(), nullable=False, server_default="30"),
        sa.Column("worker_id", sa.Text(), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("render_attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("credits_held", sa.Integer(), nullable=False),
        sa.Column("credits_captured", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("estimated_cost_usd", sa.Numeric(10, 4), nullable=False, server_default="0"),
        sa.Column("actual_cost_usd", sa.Numeric(10, 4), nullable=True),
        sa.Column("needs_review", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("plan_json", sa.JSON(), nullable=True),
        sa.Column("output_file", sa.Text(), nullable=True),
        sa.Column("output_key", sa.Text(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(f"status IN ({statuses})", name="ck_youtube_jobs_status"),
        sa.CheckConstraint(f"tier IN ({tiers})", name="ck_youtube_jobs_tier"),
        sa.CheckConstraint(f"pipeline IN ({pipelines})", name="ck_youtube_jobs_pipeline"),
        sa.CheckConstraint("credits_held > 0", name="ck_youtube_jobs_credits_held"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_youtube_jobs_status_created",
        "youtube_jobs",
        ["status", "created_at"],
    )
    op.create_index(
        "ix_youtube_jobs_user_created",
        "youtube_jobs",
        ["user_id", sa.text("created_at DESC")],
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_youtube_jobs_user_created", table_name="youtube_jobs")
    op.drop_index("ix_youtube_jobs_status_created", table_name="youtube_jobs")
    op.drop_table("youtube_jobs")
