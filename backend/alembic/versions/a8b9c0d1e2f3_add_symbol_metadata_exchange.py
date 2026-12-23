"""add_symbol_metadata_exchange

Revision ID: a8b9c0d1e2f3
Revises: d6e7f8a9b0c1
Create Date: 2026-09-09 00:00:00.000000

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'a8b9c0d1e2f3'
down_revision: Union[str, None] = 'd6e7f8a9b0c1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Postgres has no ALTER TABLE ... ADD COLUMN ... BEFORE; getting `exchange`
    # physically ahead of `updated_at` (rather than appended after it) needs a
    # rebuild: rename the table aside, recreate it with the desired column
    # order, copy the data across, drop the old one.
    op.rename_table("symbol_metadata", "symbol_metadata_old")
    op.create_table(
        "symbol_metadata",
        sa.Column("symbol", sa.String(20), primary_key=True),
        sa.Column("name", sa.String(200), nullable=True),
        sa.Column("sector", sa.String(48), nullable=True),
        sa.Column("sic_code", sa.String(10), nullable=True),
        sa.Column("exchange", sa.String(32), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
    )
    op.execute("""
        INSERT INTO symbol_metadata (symbol, name, sector, sic_code, updated_at)
        SELECT symbol, name, sector, sic_code, updated_at FROM symbol_metadata_old
    """)
    op.drop_table("symbol_metadata_old")


def downgrade() -> None:
    op.rename_table("symbol_metadata", "symbol_metadata_old")
    op.create_table(
        "symbol_metadata",
        sa.Column("symbol", sa.String(20), primary_key=True),
        sa.Column("name", sa.String(200), nullable=True),
        sa.Column("sector", sa.String(48), nullable=True),
        sa.Column("sic_code", sa.String(10), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
    )
    op.execute("""
        INSERT INTO symbol_metadata (symbol, name, sector, sic_code, updated_at)
        SELECT symbol, name, sector, sic_code, updated_at FROM symbol_metadata_old
    """)
    op.drop_table("symbol_metadata_old")
