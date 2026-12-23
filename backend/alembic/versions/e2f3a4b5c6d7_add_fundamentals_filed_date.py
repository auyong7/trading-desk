"""add_fundamentals_filed_date

Revision ID: e2f3a4b5c6d7
Revises: d1e2f3a4b5c6
Create Date: 2026-09-05 00:00:00.000000

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'e2f3a4b5c6d7'
down_revision: Union[str, None] = 'd1e2f3a4b5c6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Point-in-time fundamentals used report_date (the fiscal period end)
    # instead of the actual SEC filing date, producing a ~45-day look-ahead
    # bias in every fundamentals-driven backtest (trading-audit 2026-09-05).
    op.add_column("fundamentals", sa.Column("filed_date", sa.Date(), nullable=True))


def downgrade() -> None:
    op.drop_column("fundamentals", "filed_date")
