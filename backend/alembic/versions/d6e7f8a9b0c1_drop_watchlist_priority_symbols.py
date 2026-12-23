"""drop_watchlist_priority_symbols

watchlist_priority_symbols was a separate mirror of "every symbol on any
user's watchlist", populated by the frontend PUT-ing its flattened local
watchlist state. Now that watchlists/watchlist_symbols hold that same data
as the actual source of truth (see c5d6e7f8a9b0), the priority set is
derived straight from watchlist_symbols instead
(app/core/watchlist_priority.py) — this table is redundant.

Revision ID: d6e7f8a9b0c1
Revises: c5d6e7f8a9b0
Create Date: 2026-09-07 00:00:00.000000

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'd6e7f8a9b0c1'
down_revision: Union[str, None] = 'c5d6e7f8a9b0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_table("watchlist_priority_symbols")


def downgrade() -> None:
    op.create_table(
        "watchlist_priority_symbols",
        sa.Column("symbol", sa.String(20), primary_key=True),
    )
