"""add idempotency_key and provider_request_id to cloned_voices (US-042)

- `cloned_voices.idempotency_key` (text, nullable): optional client-supplied Idempotency-Key
  scoped per user via partial unique index `WHERE idempotency_key IS NOT NULL`. Cleared when a
  voice transitions to `failed` so a refunded failure can be retried safely with the same key.
- `cloned_voices.provider_request_id` (text, nullable): provider request reference persisted as
  soon as the provider accepts a clone submission, for safe `needs_review` reconciliation.

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-11 10:15:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0018"
down_revision: str | Sequence[str] | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("cloned_voices", sa.Column("idempotency_key", sa.Text(), nullable=True))
    op.add_column("cloned_voices", sa.Column("provider_request_id", sa.Text(), nullable=True))
    op.create_index(
        "ix_cloned_voices_user_idempotency_key",
        "cloned_voices",
        ["user_id", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_cloned_voices_user_idempotency_key", table_name="cloned_voices")
    op.drop_column("cloned_voices", "provider_request_id")
    op.drop_column("cloned_voices", "idempotency_key")
