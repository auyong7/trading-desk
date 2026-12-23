"""add_ohlcv_ingested_at

Revision ID: c1a4379ccc09
Revises: 8924a61db159
Create Date: 2026-09-10 00:00:00.000000

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'c1a4379ccc09'
down_revision: Union[str, None] = '8924a61db159'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # When we actually pulled this bar from the provider — distinct from
    # `time`, which is the bar's own trading-session identity (Polygon
    # timestamps a daily bar at session-start, in exchange-local time).
    # Existing rows have no real record of this, so backfill them to `time`
    # itself rather than leaving a misleading "ingested right now" value.
    op.add_column("ohlcv", sa.Column(
        "ingested_at", sa.DateTime(timezone=True), nullable=True))
    op.execute("UPDATE ohlcv SET ingested_at = time WHERE ingested_at IS NULL")
    op.alter_column("ohlcv", "ingested_at", nullable=False,
                     server_default=sa.text("now()"))


def downgrade() -> None:
    op.drop_column("ohlcv", "ingested_at")
