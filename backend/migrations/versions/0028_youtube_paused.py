"""YouTube videos paused on Claude's usage limit (D-110)

Revision ID: 0028
Revises: 0027
Create Date: 2026-12-30 12:00:00.000000

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0028"
down_revision: str | Sequence[str] | None = "0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_STATUSES = (
    "status IN ('queued','planning','assets_ready','rendering','uploading',"
    "'parts','assembling','completed','failed','cancelled')"
)
# A video waits in `paused` for the customer's Continue, its credits still held (D-110).
_NEW_STATUSES = (
    "status IN ('queued','planning','assets_ready','rendering','uploading',"
    "'parts','assembling','paused','completed','failed','cancelled')"
)


def upgrade() -> None:
    """Upgrade schema. No existing video is paused."""
    op.drop_constraint("ck_youtube_jobs_status", "youtube_jobs", type_="check")
    op.create_check_constraint("ck_youtube_jobs_status", "youtube_jobs", _NEW_STATUSES)


def downgrade() -> None:
    """Downgrade schema. A paused video is marked failed for staff; its held credits are not
    touched here (only the wallet module changes wallets)."""
    op.execute(
        "UPDATE youtube_jobs SET status = 'failed', needs_review = true, "
        "error = 'Stopped by a database downgrade.' "
        "WHERE status = 'paused' AND parent_id IS NULL"
    )
    op.execute("UPDATE youtube_jobs SET status = 'cancelled' WHERE status = 'paused'")
    op.drop_constraint("ck_youtube_jobs_status", "youtube_jobs", type_="check")
    op.create_check_constraint("ck_youtube_jobs_status", "youtube_jobs", _OLD_STATUSES)
