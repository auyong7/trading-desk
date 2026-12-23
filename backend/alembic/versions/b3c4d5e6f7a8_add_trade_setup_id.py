"""add_trade_setup_id

Revision ID: b3c4d5e6f7a8
Revises: a3f4b5c6d7e8
Create Date: 2026-09-06 00:00:00.000000

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'b3c4d5e6f7a8'
down_revision: Union[str, None] = 'a3f4b5c6d7e8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("trades", sa.Column("setup_id", sa.String(64), nullable=True))


def downgrade() -> None:
    op.drop_column("trades", "setup_id")
