"""equity_snapshots.paper and trades.superseded_at

Paper and live equity shared one series (external audit 2026-12-22 JR-2).
Existing snapshots are marked paper: the platform had only traded paper.

trades.superseded_at marks a journal row whose fills now pair differently
(late partial fill or split). Such rows are kept but left out of every total.

Revision ID: 8d4e5f6a7b9c
Revises: 7c3d4e5f6a8b
Create Date: 2026-12-22 00:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = '8d4e5f6a7b9c'
down_revision: Union[str, None] = '7c3d4e5f6a8b'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("equity_snapshots", sa.Column(
        "paper", sa.Boolean(), nullable=False, server_default=sa.true()))
    op.add_column("trades", sa.Column("superseded_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("trades", "superseded_at")
    op.drop_column("equity_snapshots", "paper")
