"""add the voice-choice columns to jobs (T-572; R-89, R-91, R-92; D-071 to D-073)

- `jobs.voice_kind` (text, nullable): `preset` or `spoken`; NULL is today's default voice.
- `jobs.voice_preset_id` (text, nullable): the chosen preset's id when `voice_kind` is `preset`.
- `jobs.voice_consent_version` (text, nullable) and `jobs.voice_consent_at` (timestamptz,
  nullable): what the customer agreed to for a spoken script, and when.

Existing jobs keep NULL in all four columns, so nothing about them changes.

Revision ID: 0015
Revises: 0014
Create Date: 2026-11-17 23:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0015'
down_revision: Union[str, Sequence[str], None] = '0014'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('jobs', sa.Column('voice_kind', sa.Text(), nullable=True))
    op.add_column('jobs', sa.Column('voice_preset_id', sa.Text(), nullable=True))
    op.add_column('jobs', sa.Column('voice_consent_version', sa.Text(), nullable=True))
    op.add_column(
        'jobs', sa.Column('voice_consent_at', sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('jobs', 'voice_consent_at')
    op.drop_column('jobs', 'voice_consent_version')
    op.drop_column('jobs', 'voice_preset_id')
    op.drop_column('jobs', 'voice_kind')
