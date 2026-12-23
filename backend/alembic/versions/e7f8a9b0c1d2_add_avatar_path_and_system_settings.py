"""add_avatar_path_and_system_settings

Revision ID: e7f8a9b0c1d2
Revises: c1a4379ccc09
Create Date: 2026-09-11 00:00:00.000000

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'e7f8a9b0c1d2'
down_revision: Union[str, None] = 'c1a4379ccc09'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# These six keys move from .env-only to database-backed (Settings page) —
# seed their DB rows from whatever this environment's .env currently
# resolves to, so behavior is unchanged immediately after upgrade; nothing
# silently resets to a class-level default. Requires SETTINGS_ENCRYPTION_KEY
# to already be set in .env before running this migration.
_SEEDED_KEYS = [
    "ANTHROPIC_API_KEY", "AI_RATE_LIMIT_PER_MINUTE", "AUTO_EXECUTE_AI_SETUPS",
    "ALPACA_API_KEY", "ALPACA_SECRET_KEY", "ALPACA_PAPER",
]


def upgrade() -> None:
    op.add_column("users", sa.Column("avatar_path", sa.String(length=255), nullable=True))

    op.create_table(
        "system_settings",
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("encrypted_value", sa.String(1024), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_by", sa.String(254), nullable=True),
    )

    from app.core.config import settings
    from app.core.encryption import encrypt
    conn = op.get_bind()
    for key in _SEEDED_KEYS:
        conn.execute(
            sa.text("INSERT INTO system_settings (key, encrypted_value) VALUES (:k, :v)"),
            {"k": key, "v": encrypt(str(getattr(settings, key)))},
        )


def downgrade() -> None:
    op.drop_table("system_settings")
    op.drop_column("users", "avatar_path")
