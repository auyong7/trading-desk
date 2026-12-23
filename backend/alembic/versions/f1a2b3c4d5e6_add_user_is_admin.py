"""add_user_is_admin

Revision ID: f1a2b3c4d5e6
Revises: e7f8a9b0c1d2
Create Date: 2026-09-12 00:00:00.000000

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'f1a2b3c4d5e6'
down_revision: Union[str, None] = 'e7f8a9b0c1d2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("users", sa.Column("is_admin", sa.Boolean(), nullable=False, server_default=sa.false()))

    # No admin/role concept existed before this — gate System Settings
    # (backend/app/api/system_settings.py) without locking any existing
    # single-account deployment out of it: promote whoever registered
    # first (earliest created_at, then lowest id as a tiebreak) to admin.
    conn = op.get_bind()
    conn.execute(sa.text("""
        UPDATE users SET is_admin = true
        WHERE id = (SELECT id FROM users ORDER BY created_at ASC, id ASC LIMIT 1)
    """))


def downgrade() -> None:
    op.drop_column("users", "is_admin")
