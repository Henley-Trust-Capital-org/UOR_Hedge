"""add stock_ratings and stock_rating_votes tables

Revision ID: b1c2d3e4f5a6
Revises: a03d8e041de6
Create Date: 2026-12-31 17:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'b1c2d3e4f5a6'
down_revision: Union[str, Sequence[str], None] = 'a03d8e041de6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if not inspector.has_table('stock_ratings'):
        op.create_table(
            'stock_ratings',
            sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
            sa.Column('user_id', sa.String(), nullable=False),
            sa.Column('symbol', sa.String(length=16), nullable=False),
            sa.Column('company_name', sa.String(length=120), nullable=False),
            sa.Column('sector', sa.String(length=64), nullable=False),
            sa.Column('recommendation', sa.String(length=10), nullable=False),
            sa.Column('horizon', sa.String(length=24), nullable=False),
            sa.Column('comment', sa.String(length=280), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('(CURRENT_TIMESTAMP)'), nullable=False),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('(CURRENT_TIMESTAMP)'), nullable=False),
            sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
            sa.PrimaryKeyConstraint('id'),
            sa.UniqueConstraint('user_id', 'symbol', name='uq_stock_rating_user_symbol'),
        )
        with op.batch_alter_table('stock_ratings', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_stock_ratings_symbol'), ['symbol'], unique=False)
            batch_op.create_index(batch_op.f('ix_stock_ratings_user_id'), ['user_id'], unique=False)

    if not inspector.has_table('stock_rating_votes'):
        op.create_table(
            'stock_rating_votes',
            sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
            sa.Column('rating_id', sa.Integer(), nullable=False),
            sa.Column('user_id', sa.String(), nullable=False),
            sa.Column('value', sa.SmallInteger(), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('(CURRENT_TIMESTAMP)'), nullable=False),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('(CURRENT_TIMESTAMP)'), nullable=False),
            sa.CheckConstraint('value IN (-1, 1)', name='ck_rating_vote_value'),
            sa.ForeignKeyConstraint(['rating_id'], ['stock_ratings.id'], ondelete='CASCADE'),
            sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
            sa.PrimaryKeyConstraint('id'),
            sa.UniqueConstraint('rating_id', 'user_id', name='uq_rating_vote_rating_user'),
        )
        with op.batch_alter_table('stock_rating_votes', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_stock_rating_votes_rating_id'), ['rating_id'], unique=False)
            batch_op.create_index(batch_op.f('ix_stock_rating_votes_user_id'), ['user_id'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('stock_rating_votes', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_stock_rating_votes_user_id'))
        batch_op.drop_index(batch_op.f('ix_stock_rating_votes_rating_id'))

    op.drop_table('stock_rating_votes')

    with op.batch_alter_table('stock_ratings', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_stock_ratings_user_id'))
        batch_op.drop_index(batch_op.f('ix_stock_ratings_symbol'))

    op.drop_table('stock_ratings')
