"""ai_call_logs retention and erasure

Audit 2026-09-25 (AI-audit retention/deletion policy). ai_call_logs stays
append-only for everything except two deliberate, narrow paths, both of which
set the transaction-local flag app.ai_audit_maintenance before touching rows:

- purge_ai_call_logs(days): DELETE rows older than `days`.
- erase_ai_call_log_user(email): null request_data/response_data/user_email
  for that user's rows (the metadata row is kept as usage history).

Under the flag the trigger still rejects an UPDATE that changes any other
column, and TRUNCATE remains unconditionally blocked. The flag guards against
accidental mutation (tests, scripts, stray queries), not a determined
operator who sets it on purpose.

Revision ID: 7c4e91d2b8a3
Revises: 32e6decfbae4
Create Date: 2026-09-29 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op


revision: str = '7c4e91d2b8a3'
down_revision: Union[str, None] = '32e6decfbae4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("""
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
            RAISE EXCEPTION 'ai_call_logs is an append-only audit log: % is not allowed', TG_OP
                USING ERRCODE = 'restrict_violation';
        END;
        $$
    """)
    op.execute("""
        CREATE FUNCTION purge_ai_call_logs(retention_days integer) RETURNS bigint
        LANGUAGE plpgsql AS $$
        DECLARE purged bigint;
        BEGIN
            PERFORM set_config('app.ai_audit_maintenance', 'on', true);
            DELETE FROM ai_call_logs
             WHERE timestamp < now() - make_interval(days => retention_days);
            GET DIAGNOSTICS purged = ROW_COUNT;
            PERFORM set_config('app.ai_audit_maintenance', 'off', true);
            RETURN purged;
        END;
        $$
    """)
    op.execute("""
        CREATE FUNCTION erase_ai_call_log_user(target_email text) RETURNS bigint
        LANGUAGE plpgsql AS $$
        DECLARE erased bigint;
        BEGIN
            PERFORM set_config('app.ai_audit_maintenance', 'on', true);
            UPDATE ai_call_logs
               SET request_data = NULL, response_data = NULL, user_email = NULL
             WHERE user_email = target_email;
            GET DIAGNOSTICS erased = ROW_COUNT;
            PERFORM set_config('app.ai_audit_maintenance', 'off', true);
            RETURN erased;
        END;
        $$
    """)


def downgrade() -> None:
    op.execute("DROP FUNCTION erase_ai_call_log_user(text)")
    op.execute("DROP FUNCTION purge_ai_call_logs(integer)")
    op.execute("""
        CREATE OR REPLACE FUNCTION ai_call_logs_reject_mutation() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'ai_call_logs is an append-only audit log: % is not allowed', TG_OP
                USING ERRCODE = 'restrict_violation';
        END;
        $$
    """)
