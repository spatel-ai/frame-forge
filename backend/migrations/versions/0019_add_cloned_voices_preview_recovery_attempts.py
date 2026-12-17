"""add preview_recovery_attempts to cloned_voices (clone live readiness)

- `cloned_voices.preview_recovery_attempts` (integer, not null, default 0): how many paid preview
  speech calls the needs_review reconciler has started for the voice. The reconciler stops at
  `clone_preview_recovery_max_attempts`, so a failing call is not repeated every 30 seconds.

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-11 20:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0019"
down_revision: str | Sequence[str] | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "cloned_voices",
        sa.Column(
            "preview_recovery_attempts",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("cloned_voices", "preview_recovery_attempts")
