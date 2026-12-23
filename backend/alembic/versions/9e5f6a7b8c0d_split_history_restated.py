"""stock_splits.ohlcv_restated_at

Set once the symbol's stored bars have been fetched again after the split
(external audit 2026-12-22 DQ-1). NULL on every existing row, so the first
run restates all splits already on record.

Revision ID: 9e5f6a7b8c0d
Revises: 8d4e5f6a7b9c
Create Date: 2026-12-22 00:00:01.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = '9e5f6a7b8c0d'
down_revision: Union[str, None] = '8d4e5f6a7b9c'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("stock_splits",
                  sa.Column("ohlcv_restated_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("stock_splits", "ohlcv_restated_at")
