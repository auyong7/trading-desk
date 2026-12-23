"""add_fmp_ratios_cache

Revision ID: b4c5d6e7f8a9
Revises: d5e6f7a8b9c0
Create Date: 2026-09-07 00:00:00.000000

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'b4c5d6e7f8a9'
down_revision: Union[str, None] = 'd5e6f7a8b9c0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "fmp_ratios_cache",
        sa.Column("symbol", sa.String(20), primary_key=True),
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("pe_ratio", sa.Numeric(10, 4), nullable=True),
        sa.Column("ev_ebitda", sa.Numeric(10, 4), nullable=True),
        sa.Column("eps_estimate", sa.Numeric(10, 4), nullable=True),
        sa.Column("eps_actual", sa.Numeric(10, 4), nullable=True),
        sa.Column("eps_beat_pct", sa.Numeric(8, 4), nullable=True),
        sa.Column("report_date", sa.Date(), nullable=True),
        sa.Column("fetched_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("fmp_ratios_cache")
