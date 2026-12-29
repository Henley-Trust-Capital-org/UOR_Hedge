"""add daily_bars table

Revision ID: a03d8e041de6
Revises: 0001_baseline
Create Date: 2026-12-29 14:16:03.381963

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'a03d8e041de6'
down_revision: Union[str, Sequence[str], None] = '0001_baseline'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    if not sa.inspect(bind).has_table('daily_bars'):
        op.create_table(
            'daily_bars',
            sa.Column('symbol', sa.String(length=16), nullable=False),
            sa.Column('bar_date', sa.Date(), nullable=False),
            sa.Column('close', sa.Numeric(precision=14, scale=4), nullable=False),
            sa.Column('volume', sa.BigInteger(), nullable=False),
            sa.PrimaryKeyConstraint('symbol', 'bar_date'),
        )
        with op.batch_alter_table('daily_bars', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_daily_bars_bar_date'), ['bar_date'], unique=False)
            batch_op.create_index(batch_op.f('ix_daily_bars_symbol'), ['symbol'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('daily_bars', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_daily_bars_symbol'))
        batch_op.drop_index(batch_op.f('ix_daily_bars_bar_date'))

    op.drop_table('daily_bars')
