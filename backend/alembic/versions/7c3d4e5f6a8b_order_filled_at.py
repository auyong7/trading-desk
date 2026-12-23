"""orders.filled_at: the broker's fill timestamp

The journal FIFO-paired fills by updated_at, which is the status-poll time and
can trail the real fill by hours — a same-day bracket stop-out then sorted
before its own entry (SNDK 2026-11-06).

Revision ID: 7c3d4e5f6a8b
Revises: 6b2c3d4e5f7a
Create Date: 2026-12-01 00:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = '7c3d4e5f6a8b'
down_revision: Union[str, None] = '6b2c3d4e5f7a'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("orders", sa.Column("filled_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("orders", "filled_at")
