"""ix_trades_leg_pair covers active rows only

A corrected journal row can have the same orders and quantity as the
superseded one it replaces, with a different price (external audit
2026-12-22 JR-3). The downgrade fails if such a pair exists.

Revision ID: a06b7c8d9e1f
Revises: 9e5f6a7b8c0d
Create Date: 2026-12-22 00:00:02.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = 'a06b7c8d9e1f'
down_revision: Union[str, None] = '9e5f6a7b8c0d'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_COLS = ["entry_order_id", "exit_order_id", "quantity"]


def upgrade() -> None:
    op.drop_index("ix_trades_leg_pair", table_name="trades")
    op.create_index("ix_trades_leg_pair", "trades", _COLS, unique=True,
                    postgresql_where=sa.text("superseded_at IS NULL"))


def downgrade() -> None:
    op.drop_index("ix_trades_leg_pair", table_name="trades")
    op.create_index("ix_trades_leg_pair", "trades", _COLS, unique=True)
