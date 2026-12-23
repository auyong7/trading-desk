"""fundamentals_unique_report

Revision ID: c9d0e1f2a3b4
Revises: b8c9d0e1f2a3
Create Date: 2026-09-04 00:00:00.000000

"""
from typing import Sequence, Union
from alembic import op

revision: str = 'c9d0e1f2a3b4'
down_revision: Union[str, None] = 'b8c9d0e1f2a3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Lets ingest/fundamentals.py upsert one row per symbol/report_date/period
    # instead of accumulating duplicates on every re-ingest.
    op.create_unique_constraint(
        "uq_fundamentals_symbol_report_period",
        "fundamentals",
        ["symbol", "report_date", "period"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_fundamentals_symbol_report_period", "fundamentals", type_="unique"
    )
