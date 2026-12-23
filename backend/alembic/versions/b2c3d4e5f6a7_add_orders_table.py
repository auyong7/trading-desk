"""add_orders_table

Revision ID: b2c3d4e5f6a7
Revises: a1b2c3d4e5f6
Create Date: 2026-07-10 00:00:00.000000

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'b2c3d4e5f6a7'
down_revision: Union[str, None] = 'a1b2c3d4e5f6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "orders",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("broker_order_id", sa.String(64), nullable=False),
        sa.Column("client_order_id", sa.String(64), nullable=True),
        sa.Column("symbol", sa.String(10), nullable=False),
        sa.Column("side", sa.String(4), nullable=False),          # buy / sell
        sa.Column("qty", sa.Numeric(18, 4), nullable=False),
        sa.Column("filled_qty", sa.Numeric(18, 4), nullable=False, server_default="0"),
        sa.Column("order_type", sa.String(16), nullable=False),   # market / limit / stop ...
        sa.Column("order_class", sa.String(16), nullable=True),   # simple / bracket / oco
        sa.Column("limit_price", sa.Numeric(18, 4), nullable=True),
        sa.Column("stop_price", sa.Numeric(18, 4), nullable=True),
        sa.Column("take_profit_price", sa.Numeric(18, 4), nullable=True),
        sa.Column("stop_loss_price", sa.Numeric(18, 4), nullable=True),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("strategy", sa.String(64), nullable=True),
        sa.Column("paper", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("filled_avg_price", sa.Numeric(18, 4), nullable=True),
        sa.Column(
            "submitted_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index("ix_orders_broker_order_id", "orders", ["broker_order_id"], unique=True)
    op.create_index("ix_orders_symbol", "orders", ["symbol"])
    op.create_index("ix_orders_status", "orders", ["status"])


def downgrade() -> None:
    op.drop_index("ix_orders_status", table_name="orders")
    op.drop_index("ix_orders_symbol", table_name="orders")
    op.drop_index("ix_orders_broker_order_id", table_name="orders")
    op.drop_table("orders")
