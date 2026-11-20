"""add the closing-card and portrait columns (D-083 to D-085)

- `users.credit_name`, `users.credit_phone`, `users.credit_tagline` (text, nullable): the account's
  credit line on every closing card ("Created by: <name> · <phone>", tagline above). NULL name:
  no credit footer.
- `jobs.speaker_name` (text, nullable): the name on this video's closing card, chosen at approval.
- `jobs.credit_name`, `jobs.credit_phone`, `jobs.credit_tagline` (text, nullable): the job's own
  copy of the account credit at approval, so editing the credit later never changes a video.
- `jobs.image_reframed` (boolean, default false): the uploaded photo was not portrait and was
  extended to portrait before the video was made (D-084).

Revision ID: 0017
Revises: 0016
Create Date: 2026-11-20 20:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0017'
down_revision: Union[str, Sequence[str], None] = '0016'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

USER_COLUMNS = ('credit_name', 'credit_phone', 'credit_tagline')
JOB_TEXT_COLUMNS = ('speaker_name', 'credit_name', 'credit_phone', 'credit_tagline')


def upgrade() -> None:
    for name in USER_COLUMNS:
        op.add_column('users', sa.Column(name, sa.Text(), nullable=True))
    for name in JOB_TEXT_COLUMNS:
        op.add_column('jobs', sa.Column(name, sa.Text(), nullable=True))
    op.add_column(
        'jobs',
        sa.Column('image_reframed', sa.Boolean(), server_default=sa.false(), nullable=False),
    )


def downgrade() -> None:
    op.drop_column('jobs', 'image_reframed')
    for name in reversed(JOB_TEXT_COLUMNS):
        op.drop_column('jobs', name)
    for name in reversed(USER_COLUMNS):
        op.drop_column('users', name)
