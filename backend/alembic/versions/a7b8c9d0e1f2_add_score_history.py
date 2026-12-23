"""add_score_history

Revision ID: a7b8c9d0e1f2
Revises: f6a7b8c9d0e1
Create Date: 2026-07-10 00:00:00.000000

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'a7b8c9d0e1f2'
down_revision: Union[str, None] = 'f6a7b8c9d0e1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "score_history",
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("symbol", sa.String(20), primary_key=True),
        sa.Column("technical", sa.Numeric(8, 2), nullable=True),
        sa.Column("fundamental", sa.Numeric(8, 2), nullable=True),
        sa.Column("sentiment", sa.Numeric(8, 2), nullable=True),
        sa.Column("composite", sa.Numeric(8, 2), nullable=False),
    )
    op.create_index("ix_score_history_symbol_day", "score_history",
                    ["symbol", "day"])


def downgrade() -> None:
    op.drop_index("ix_score_history_symbol_day", table_name="score_history")
    op.drop_table("score_history")
