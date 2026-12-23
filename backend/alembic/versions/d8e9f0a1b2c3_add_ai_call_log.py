"""add_ai_call_log

Revision ID: d8e9f0a1b2c3
Revises: c7d8e9f0a1b2
Create Date: 2026-09-23 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import TIMESTAMP


revision: str = 'd8e9f0a1b2c3'
down_revision: Union[str, None] = 'c7d8e9f0a1b2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'ai_call_logs',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('timestamp', TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('method', sa.String(length=64), nullable=False),
        sa.Column('model', sa.String(length=128), nullable=False),
        sa.Column('request_data', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('response_data', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('user_email', sa.String(length=254), nullable=True),
        sa.Column('source', sa.String(length=16), nullable=False),
        sa.PrimaryKeyConstraint('id', name='ai_call_logs_pkey'),
    )
    op.create_index('ix_ai_call_logs_timestamp', 'ai_call_logs', ['timestamp'], unique=False)
    op.create_index('ix_ai_call_logs_user_email', 'ai_call_logs', ['user_email'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_ai_call_logs_user_email', table_name='ai_call_logs')
    op.drop_index('ix_ai_call_logs_timestamp', table_name='ai_call_logs')
    op.drop_table('ai_call_logs')
