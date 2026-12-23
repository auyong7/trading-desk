"""ai_generations: once-per-ET-day store for click-only AI output

Trade setups and earnings playbooks (per ticker), the daily brief and the
sector rotation report are generated at most once per America/New_York
calendar day per language; the latest row is what the UI shows.

Revision ID: 4e75b9cd2ba5
Revises: 7c4e91d2b8a3
Create Date: 2026-11-13 00:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision: str = '4e75b9cd2ba5'
down_revision: Union[str, None] = '7c4e91d2b8a3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "ai_generations",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("symbol", sa.String(16), nullable=False, server_default=""),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("language", sa.String(8), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("user_email", sa.String(254), nullable=True),
        sa.Column("created_at", postgresql.TIMESTAMP(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("kind", "symbol", "trade_date", "language",
                            name="uq_ai_generations_kind_symbol_date_lang"),
    )
    op.create_index("ix_ai_generations_lookup", "ai_generations",
                    ["kind", "symbol", "language", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_ai_generations_lookup", table_name="ai_generations")
    op.drop_table("ai_generations")
