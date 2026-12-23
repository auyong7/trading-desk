"""add_equity_snapshots

Revision ID: c3d4e5f6a7b8
Revises: b2c3d4e5f6a7
Create Date: 2026-07-10 00:00:00.000000

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'c3d4e5f6a7b8'
down_revision: Union[str, None] = 'b2c3d4e5f6a7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "equity_snapshots",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("time", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.text("now()")),
        sa.Column("equity", sa.Numeric(18, 4), nullable=True),
        sa.Column("cash", sa.Numeric(18, 4), nullable=True),
        sa.Column("positions_value", sa.Numeric(18, 4), nullable=True),
        sa.Column("spy_close", sa.Numeric(18, 4), nullable=True),
    )
    op.create_index("ix_equity_snapshots_time", "equity_snapshots", ["time"])


def downgrade() -> None:
    op.drop_index("ix_equity_snapshots_time", table_name="equity_snapshots")
    op.drop_table("equity_snapshots")
