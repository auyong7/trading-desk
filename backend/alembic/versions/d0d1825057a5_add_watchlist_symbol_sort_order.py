"""add_watchlist_symbol_sort_order

Revision ID: d0d1825057a5
Revises: cb4e5d49cb3e
Create Date: 2026-09-18 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd0d1825057a5'
down_revision: Union[str, None] = 'cb4e5d49cb3e'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Lets a user drag-reorder a watchlist. Existing rows had no explicit
    # order (display followed row id), so backfill sort_order from the
    # current id ordering within each watchlist before making it required.
    op.add_column("watchlist_symbols", sa.Column("sort_order", sa.Integer(), nullable=True))
    op.execute("""
        UPDATE watchlist_symbols ws
        SET sort_order = ranked.rn
        FROM (
            SELECT id, ROW_NUMBER() OVER (PARTITION BY watchlist_id ORDER BY id) - 1 AS rn
            FROM watchlist_symbols
        ) ranked
        WHERE ws.id = ranked.id
    """)
    op.alter_column("watchlist_symbols", "sort_order", nullable=False)


def downgrade() -> None:
    op.drop_column("watchlist_symbols", "sort_order")
