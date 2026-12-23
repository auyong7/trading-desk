"""stock_splits: split events (Polygon /v3/reference/splits) so the journal's
FIFO pairing can restate pre-split lots against post-split sells

Revision ID: 6b2c3d4e5f7a
Revises: 5a1b2c3d4e6f
Create Date: 2026-12-01 00:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = '6b2c3d4e5f7a'
down_revision: Union[str, None] = '5a1b2c3d4e6f'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "stock_splits",
        sa.Column("symbol", sa.String(20), primary_key=True),
        sa.Column("execution_date", sa.Date, primary_key=True),
        sa.Column("split_from", sa.Numeric(18, 6), nullable=False),
        sa.Column("split_to", sa.Numeric(18, 6), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("stock_splits")
