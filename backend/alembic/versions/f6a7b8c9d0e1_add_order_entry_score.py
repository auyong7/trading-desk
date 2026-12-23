"""add_order_entry_score

Revision ID: f6a7b8c9d0e1
Revises: e5f6a7b8c9d0
Create Date: 2026-07-10 00:00:00.000000

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'f6a7b8c9d0e1'
down_revision: Union[str, None] = 'e5f6a7b8c9d0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("orders", sa.Column("entry_score", sa.Numeric(8, 2), nullable=True))
    op.add_column("orders", sa.Column("setup_id", sa.String(64), nullable=True))


def downgrade() -> None:
    op.drop_column("orders", "setup_id")
    op.drop_column("orders", "entry_score")
