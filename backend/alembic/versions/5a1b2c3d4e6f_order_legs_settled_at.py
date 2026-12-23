"""orders.legs_settled_at: bracket parent whose exit legs are all final

Set by _record_bracket_exits once every leg is in a final status, so later
polls stop asking the broker for that parent's legs.

Revision ID: 5a1b2c3d4e6f
Revises: 4e75b9cd2ba5
Create Date: 2026-11-27 00:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = '5a1b2c3d4e6f'
down_revision: Union[str, None] = '4e75b9cd2ba5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("orders", sa.Column("legs_settled_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("orders", "legs_settled_at")
