"""add_earnings_calendar

Revision ID: d5e6f7a8b9c0
Revises: c4d5e6f7a8b9
Create Date: 2026-09-06 00:00:00.000000

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'd5e6f7a8b9c0'
down_revision: Union[str, None] = 'c4d5e6f7a8b9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "earnings_calendar",
        sa.Column("symbol", sa.String(20), primary_key=True),
        sa.Column("report_date", sa.Date(), primary_key=True),
        sa.Column("company", sa.String(255), nullable=True),
        sa.Column("eps_estimate", sa.Numeric(12, 4), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
    )
    op.create_index("ix_earnings_calendar_report_date", "earnings_calendar",
                    ["report_date"])


def downgrade() -> None:
    op.drop_index("ix_earnings_calendar_report_date", table_name="earnings_calendar")
    op.drop_table("earnings_calendar")
