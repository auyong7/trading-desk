"""encrypt ai call log payloads at rest

Revision ID: 32e6decfbae4
Revises: 14d26f67491e
Create Date: 2026-09-28 23:31:47.207245

Audit 2026-09-25 M-9: ai_call_logs.request_data/response_data (full AI
prompts/context/responses, which can carry portfolio positions, market
data, and the requesting user's email) were stored as plain JSONB.
ai/base.py's log_ai_call now Fernet-encrypts the JSON-serialized payload
before insert (same SETTINGS_ENCRYPTION_KEY as app/core/encryption.py), so
the column has to hold an opaque token string instead of JSON — JSONB to
Text.

This is a schema-only (DDL) change, not a row UPDATE, so it isn't blocked
by the ai_call_logs_no_update_delete trigger (append-only — see
f9a0b1c2d3e4_ai_call_logs_append_only.py) that guards this table; verified
against the live dev DB before writing this migration. It does NOT encrypt
existing rows — doing that needs an actual UPDATE, which the trigger
correctly refuses, and retroactively rewriting audit history is exactly
what that trigger exists to prevent. Existing rows keep their original
JSON, now typed as text instead of jsonb; only rows inserted after this
migration are encrypted.

downgrade() reverses the column type only. Any row inserted after upgrade()
holds a Fernet token, not valid JSON — casting it back to jsonb will fail
with a clear Postgres error. That's intentional: it stops a downgrade from
silently corrupting encrypted rows into malformed JSON. Only run downgrade
if no encrypted rows exist yet (this revision has never been in
production), or migrate them out first.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = '32e6decfbae4'
down_revision: Union[str, None] = '14d26f67491e'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column('ai_call_logs', 'request_data', type_=sa.Text(),
                    postgresql_using='request_data::text')
    op.alter_column('ai_call_logs', 'response_data', type_=sa.Text(),
                    postgresql_using='response_data::text')


def downgrade() -> None:
    op.alter_column('ai_call_logs', 'response_data', type_=postgresql.JSONB(),
                    postgresql_using='response_data::jsonb')
    op.alter_column('ai_call_logs', 'request_data', type_=postgresql.JSONB(),
                    postgresql_using='request_data::jsonb')
