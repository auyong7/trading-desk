"""add user preferred language

Revision ID: fc1d2e3f4a5b
Revises: fb1c2d3e4f5a
"""
from alembic import op
import sqlalchemy as sa

revision = "fc1d2e3f4a5b"
down_revision = "fb1c2d3e4f5a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("preferred_language", sa.String(length=8),
                                     nullable=False, server_default="en"))
    op.alter_column("users", "preferred_language", server_default=None)


def downgrade() -> None:
    op.drop_column("users", "preferred_language")
