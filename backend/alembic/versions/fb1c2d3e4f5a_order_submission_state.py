"""durable idempotent order submission state

Revision ID: fb1c2d3e4f5a
Revises: fa0b1c2d3e4f
Create Date: 2026-09-25 00:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "fb1c2d3e4f5a"
down_revision: Union[str, None] = "fa0b1c2d3e4f"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column("orders", "broker_order_id", existing_type=sa.String(64), nullable=True)
    op.add_column("orders", sa.Column("idempotency_key", sa.String(64), nullable=True))
    op.add_column("orders", sa.Column("submission_state", sa.String(32), nullable=False,
                                       server_default="submitted"))
    op.create_index("ix_orders_idempotency_key", "orders", ["idempotency_key"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_orders_idempotency_key", table_name="orders")
    op.drop_column("orders", "submission_state")
    op.drop_column("orders", "idempotency_key")
    op.alter_column("orders", "broker_order_id", existing_type=sa.String(64), nullable=False)
