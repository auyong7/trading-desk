"""add_ohlcv_source

Revision ID: cb4e5d49cb3e
Revises: f1a2b3c4d5e6
Create Date: 2026-09-17 12:43:29.525588

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'cb4e5d49cb3e'
down_revision: Union[str, None] = 'f1a2b3c4d5e6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Distinguishes which provider wrote a bar, so upsert_bars can refuse to
    # let Alpaca's same-day IEX placeholder overwrite Polygon's official
    # consolidated close (see ingest.ohlcv_store.upsert_bars). Every existing
    # row predates the Alpaca same-day-close fallback, so they're all Polygon's.
    op.add_column("ohlcv", sa.Column("source", sa.String(10), nullable=True))
    op.execute("UPDATE ohlcv SET source = 'polygon' WHERE source IS NULL")
    op.alter_column("ohlcv", "source", nullable=False, server_default="polygon")


def downgrade() -> None:
    op.drop_column("ohlcv", "source")
