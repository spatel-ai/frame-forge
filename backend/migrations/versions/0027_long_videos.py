"""long videos: a parent job with planning, segment and merge tasks (D-111)

Revision ID: 0027
Revises: 0026
Create Date: 2026-12-29 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0027"
down_revision: str | Sequence[str] | None = "0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema. Every existing video is a `single` one and gets no tasks."""
    op.add_column(
        "youtube_jobs", sa.Column("kind", sa.Text(), server_default="single", nullable=False)
    )
    op.create_check_constraint("ck_youtube_jobs_kind", "youtube_jobs", "kind IN ('single','long')")
    op.create_table(
        "youtube_tasks",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column(
            "job_id",
            sa.Text(),
            sa.ForeignKey("youtube_jobs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("segment_index", sa.Integer(), nullable=True),
        sa.Column("status", sa.Text(), server_default="queued", nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("max_attempts", sa.Integer(), server_default="2", nullable=False),
        sa.Column("worker_id", sa.Text(), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("output_path", sa.Text(), nullable=True),
        sa.Column("checksum", sa.Text(), nullable=True),
        sa.Column("result_json", sa.JSON(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("cost_usd", sa.Numeric(10, 4), server_default="0", nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("kind IN ('plan','segment','merge')", name="ck_youtube_tasks_kind"),
        sa.CheckConstraint(
            "status IN ('queued','running','completed','failed','cancelled')",
            name="ck_youtube_tasks_status",
        ),
        sa.CheckConstraint(
            "(kind = 'segment') = (segment_index IS NOT NULL) "
            "AND (segment_index IS NULL OR segment_index >= 1)",
            name="ck_youtube_tasks_segment_index",
        ),
        sa.CheckConstraint(
            "status <> 'running' OR (worker_id IS NOT NULL AND lease_expires_at IS NOT NULL)",
            name="ck_youtube_tasks_running_has_owner",
        ),
        sa.CheckConstraint(
            "status <> 'completed' OR kind <> 'segment' "
            "OR (output_path IS NOT NULL AND checksum IS NOT NULL)",
            name="ck_youtube_tasks_segment_has_output",
        ),
    )
    op.create_index(
        "ix_youtube_tasks_one_per_segment",
        "youtube_tasks",
        ["job_id", "kind", sa.text("coalesce(segment_index, 0)")],
        unique=True,
    )
    op.create_index(
        "ix_youtube_tasks_queued",
        "youtube_tasks",
        ["created_at", "segment_index", "id"],
        postgresql_where=sa.text("status = 'queued'"),
    )
    op.create_index(
        "ix_youtube_tasks_lease",
        "youtube_tasks",
        ["lease_expires_at"],
        postgresql_where=sa.text("status = 'running'"),
    )


def downgrade() -> None:
    """Downgrade schema. Refuses while a long video is unfinished: older code would take its row
    for a single video. Finished long videos stay as ordinary finished rows."""
    unfinished = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT count(*) FROM youtube_jobs WHERE kind = 'long' "
                "AND status NOT IN ('completed','failed','cancelled')"
            )
        )
        .scalar_one()
    )
    if unfinished:
        raise RuntimeError(
            f"{unfinished} long video(s) are unfinished; finish or cancel them before downgrading"
        )
    op.drop_table("youtube_tasks")
    op.drop_constraint("ck_youtube_jobs_kind", "youtube_jobs", type_="check")
    op.drop_column("youtube_jobs", "kind")
