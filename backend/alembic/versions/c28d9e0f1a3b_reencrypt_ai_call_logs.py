"""reencrypt_ai_call_log: let a key rotation re-encrypt the AI log

External audit 2026-12-22 SE-3. ai_call_logs stays append-only; this adds one
narrow path next to the two in 7c4e91d2b8a3. With app.ai_audit_maintenance =
'reencrypt' an UPDATE may replace a payload with another one, but not add or
remove one, and may not touch any other column. app/core/key_rotation.py checks
that the new payload decrypts to the same text.

Revision ID: c28d9e0f1a3b
Revises: b17c8d9e0f2a
Create Date: 2026-12-22 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op

revision: str = 'c28d9e0f1a3b'
down_revision: Union[str, None] = 'b17c8d9e0f2a'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TRIGGER = """
    CREATE OR REPLACE FUNCTION ai_call_logs_reject_mutation() RETURNS trigger
    LANGUAGE plpgsql AS $$
    BEGIN
        IF TG_LEVEL = 'ROW' AND current_setting('app.ai_audit_maintenance', true) = 'on' THEN
            IF TG_OP = 'DELETE' THEN
                RETURN OLD;
            END IF;
            IF (NEW.id, NEW.timestamp, NEW.method, NEW.model, NEW.source)
               IS NOT DISTINCT FROM (OLD.id, OLD.timestamp, OLD.method, OLD.model, OLD.source)
               AND NEW.request_data IS NULL AND NEW.response_data IS NULL
               AND NEW.user_email IS NULL THEN
                RETURN NEW;
            END IF;
        END IF;
        %s
        RAISE EXCEPTION 'ai_call_logs is an append-only audit log: %% is not allowed', TG_OP
            USING ERRCODE = 'restrict_violation';
    END;
    $$
"""
_REENCRYPT = """
        IF TG_LEVEL = 'ROW' AND TG_OP = 'UPDATE'
           AND current_setting('app.ai_audit_maintenance', true) = 'reencrypt'
           AND (NEW.id, NEW.timestamp, NEW.method, NEW.model, NEW.source, NEW.user_email)
               IS NOT DISTINCT FROM
               (OLD.id, OLD.timestamp, OLD.method, OLD.model, OLD.source, OLD.user_email)
           AND (NEW.request_data IS NULL) = (OLD.request_data IS NULL)
           AND (NEW.response_data IS NULL) = (OLD.response_data IS NULL) THEN
            RETURN NEW;
        END IF;
"""


def upgrade() -> None:
    op.execute(_TRIGGER % _REENCRYPT)
    op.execute("""
        CREATE FUNCTION reencrypt_ai_call_log(row_id integer, new_request text, new_response text)
        RETURNS void LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM set_config('app.ai_audit_maintenance', 'reencrypt', true);
            UPDATE ai_call_logs SET request_data = new_request, response_data = new_response
             WHERE id = row_id;
            PERFORM set_config('app.ai_audit_maintenance', 'off', true);
        END;
        $$
    """)


def downgrade() -> None:
    op.execute("DROP FUNCTION reencrypt_ai_call_log(integer, text, text)")
    op.execute(_TRIGGER % "")
