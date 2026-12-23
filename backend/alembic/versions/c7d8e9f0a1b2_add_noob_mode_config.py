"""add_noob_mode_config

Revision ID: c7d8e9f0a1b2
Revises: b1c2d3e4f5a6
Create Date: 2026-09-22 16:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import TIMESTAMP


revision: str = 'c7d8e9f0a1b2'
down_revision: Union[str, None] = 'b1c2d3e4f5a6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'noob_mode_configs',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('enabled', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('amount_usd', sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column('risk_tier', sa.String(length=16), nullable=False),
        sa.Column('horizon', sa.String(length=16), nullable=False),
        sa.Column('paused_until', TIMESTAMP(timezone=True), nullable=True),
        sa.Column('created_at', TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('updated_at', TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], name='noob_mode_configs_user_id_fkey', ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name='noob_mode_configs_pkey'),
        sa.UniqueConstraint('user_id', name='uq_noob_mode_configs_user_id'),
    )
    op.create_index('ix_noob_mode_configs_user_id', 'noob_mode_configs', ['user_id'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_noob_mode_configs_user_id', table_name='noob_mode_configs')
    op.drop_table('noob_mode_configs')
