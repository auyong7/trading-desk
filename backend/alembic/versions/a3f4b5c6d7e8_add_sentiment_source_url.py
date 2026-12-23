"""add_sentiment_source_url

Revision ID: a3f4b5c6d7e8
Revises: e2f3a4b5c6d7
Create Date: 2026-09-06 00:00:00.000000

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'a3f4b5c6d7e8'
down_revision: Union[str, None] = 'e2f3a4b5c6d7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("sentiment", sa.Column("source_url", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("sentiment", "source_url")
