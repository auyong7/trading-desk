"""add_order_source

Revision ID: 8924a61db159
Revises: a8b9c0d1e2f3
Create Date: 2026-09-10 00:00:00.000000

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = '8924a61db159'
down_revision: Union[str, None] = 'a8b9c0d1e2f3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("orders", sa.Column(
        "source", sa.String(16), nullable=False, server_default="manual"))
    # Backfill: the only pre-existing automated strategy is the AI auto-setup task.
    op.execute("UPDATE orders SET source = 'automation' WHERE strategy = 'ai_auto_setup'")


def downgrade() -> None:
    op.drop_column("orders", "source")
