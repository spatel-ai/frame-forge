"""create cloned_voices, add jobs.my_voice_id, allow the clone ledger kinds (T-591; D-079)

- `cloned_voices`: a customer's cloned voices ("My voices"). `status` is one of `cloning`,
  `ready`, `failed`, `needs_review`; `deleted_at` set means deleted (the row stays for the ledger
  and for jobs that used it).
- `jobs.my_voice_id` (text, nullable, no foreign key): the cloned voice a job speaks in.
- `ledger_entries.ck_ledger_entries_kind` gains `clone_charge` and `clone_return`. The kind list is
  written out here, not imported, as in 0004. Downgrading fails while clone entries exist, which
  is intended: ledger rows are never deleted.

Revision ID: 0016
Revises: 0015
Create Date: 2026-11-18 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0016'
down_revision: Union[str, Sequence[str], None] = '0015'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OLD_KINDS = (
    'purchase',
    'grant',
    'voice_charge',
    'voice_return',
    'hold',
    'capture',
    'release',
    'adjustment',
    'refund',
)
NEW_KINDS = OLD_KINDS + ('clone_charge', 'clone_return')


def _kind_check(kinds: tuple[str, ...]) -> None:
    op.drop_constraint('ck_ledger_entries_kind', 'ledger_entries', type_='check')
    listed = ', '.join(f"'{k}'" for k in kinds)
    op.create_check_constraint('ck_ledger_entries_kind', 'ledger_entries', f'kind IN ({listed})')


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('cloned_voices',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('status', sa.Text(), nullable=False),
    sa.Column('provider_voice_id', sa.Text(), nullable=True),
    sa.Column('languages', sa.Text(), nullable=False),
    sa.Column('sample_seconds', sa.Double(), nullable=False),
    sa.Column('preview_file', sa.Text(), nullable=True),
    sa.Column('failure_reason', sa.Text(), nullable=True),
    sa.Column('consent_version', sa.Text(), nullable=False),
    sa.Column('consent_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint(
        "status IN ('cloning', 'ready', 'failed', 'needs_review')",
        name='ck_cloned_voices_status',
    ),
    sa.CheckConstraint(
        'char_length(name) BETWEEN 1 AND 40', name='ck_cloned_voices_name_length'
    ),
    sa.ForeignKeyConstraint(['user_id'], ['users.id']),
    sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_cloned_voices_user_id', 'cloned_voices', ['user_id'])
    op.create_index('ix_cloned_voices_status', 'cloned_voices', ['status'])
    op.add_column('jobs', sa.Column('my_voice_id', sa.Text(), nullable=True))
    _kind_check(NEW_KINDS)


def downgrade() -> None:
    """Downgrade schema."""
    _kind_check(OLD_KINDS)
    op.drop_column('jobs', 'my_voice_id')
    op.drop_index('ix_cloned_voices_status', table_name='cloned_voices')
    op.drop_index('ix_cloned_voices_user_id', table_name='cloned_voices')
    op.drop_table('cloned_voices')
