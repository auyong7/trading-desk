"""add_trades_table

Revision ID: d4e5f6a7b8c9
Revises: c3d4e5f6a7b8
Create Date: 2026-07-10 00:00:00.000000

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'd4e5f6a7b8c9'
down_revision: Union[str, None] = 'c3d4e5f6a7b8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "trades",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("symbol", sa.String(10), nullable=False),
        sa.Column("strategy", sa.String(64), nullable=True),
        sa.Column("side", sa.String(5), nullable=False, server_default="long"),
        sa.Column("quantity", sa.Numeric(18, 4), nullable=False),
        sa.Column("entry_date", sa.DateTime(timezone=True), nullable=False),
        sa.Column("entry_price", sa.Numeric(18, 4), nullable=False),
        sa.Column("entry_order_id", sa.String(64), nullable=False),
        sa.Column("exit_date", sa.DateTime(timezone=True), nullable=False),
        sa.Column("exit_price", sa.Numeric(18, 4), nullable=False),
        sa.Column("exit_order_id", sa.String(64), nullable=False),
        sa.Column("commission", sa.Numeric(18, 4), nullable=False, server_default="0"),
        sa.Column("realized_pnl", sa.Numeric(18, 4), nullable=False),
        sa.Column("pnl_pct", sa.Numeric(12, 4), nullable=False),
        sa.Column("annualized_pnl_pct", sa.Numeric(14, 4), nullable=True),
        sa.Column("holding_days", sa.Integer(), nullable=False),
        sa.Column("exit_reason", sa.String(24), nullable=True),
        sa.Column("entry_score", sa.Numeric(8, 2), nullable=True),
        sa.Column("market_regime", sa.String(24), nullable=True),
        sa.Column("cap_tier", sa.String(16), nullable=True),
        sa.Column("sector", sa.String(48), nullable=True),
        sa.Column("paper", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("post_mortem", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index("ix_trades_symbol", "trades", ["symbol"])
    op.create_index("ix_trades_entry_date", "trades", ["entry_date"])
    op.create_index("ix_trades_exit_date", "trades", ["exit_date"])
    # idempotent sync guard: one journal row per (entry leg, exit leg, quantity)
    op.create_index("ix_trades_leg_pair", "trades",
                    ["entry_order_id", "exit_order_id", "quantity"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_trades_leg_pair", table_name="trades")
    op.drop_index("ix_trades_exit_date", table_name="trades")
    op.drop_index("ix_trades_entry_date", table_name="trades")
    op.drop_index("ix_trades_symbol", table_name="trades")
    op.drop_table("trades")
