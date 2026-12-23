"""enforce single administrator

Revision ID: fa0b1c2d3e4f
Revises: f9a0b1c2d3e4
Create Date: 2026-09-25 00:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "fa0b1c2d3e4f"
down_revision: Union[str, None] = "f9a0b1c2d3e4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Earlier versions allowed multiple administrators. Keep the configured
    # ADMIN_EMAIL account if it is one (so the startup seed check agrees),
    # otherwise the earliest provisioned one (the same deterministic rule used
    # by the original is_admin migration), and demote the rest; do not delete
    # any user accounts or their related data.
    from app.core.config import settings

    op.get_bind().execute(sa.text("""
        WITH retained_admin AS (
            SELECT id FROM users
            WHERE is_admin = true
            ORDER BY (email = :admin_email) DESC, created_at ASC, id ASC
            LIMIT 1
        )
        UPDATE users
        SET is_admin = false
        WHERE is_admin = true
          AND id NOT IN (SELECT id FROM retained_admin)
    """), {"admin_email": settings.ADMIN_EMAIL})
    # A partial unique index is the database-level invariant: at most one
    # user can be an administrator, including concurrent application workers.
    op.execute("""
        CREATE UNIQUE INDEX uq_users_single_administrator
        ON users ((is_admin))
        WHERE is_admin = true
    """)


def downgrade() -> None:
    op.execute("DROP INDEX uq_users_single_administrator")
