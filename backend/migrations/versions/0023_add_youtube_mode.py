"""add mode (standard, studio, cinematic) to youtube_jobs and youtube_schedules (D-098)

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-22 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0023"
down_revision: str | Sequence[str] | None = "0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES = ("youtube_jobs", "youtube_schedules")


def upgrade() -> None:
    """Upgrade schema. Existing rows become 'standard', the way they were made."""
    for table in _TABLES:
        op.add_column(
            table, sa.Column("mode", sa.Text(), nullable=False, server_default="standard")
        )
        op.create_check_constraint(
            f"ck_{table}_mode", table, "mode IN ('standard','studio','cinematic')"
        )


def downgrade() -> None:
    """Downgrade schema."""
    for table in _TABLES:
        op.drop_constraint(f"ck_{table}_mode", table, type_="check")
        op.drop_column(table, "mode")
