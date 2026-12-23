"""ai_call_logs_append_only

ai_call_logs is the permanent record of every Anthropic/OpenAI call, kept for
API-usage reference. Reject UPDATE, DELETE and TRUNCATE at the database level
so nothing (a test, a script, a stray query) can rewrite or clear it.

To delete rows deliberately, disable the triggers for that one operation:
    ALTER TABLE ai_call_logs DISABLE TRIGGER USER;
    -- run the DELETE
    ALTER TABLE ai_call_logs ENABLE TRIGGER USER;

Revision ID: f9a0b1c2d3e4
Revises: d8e9f0a1b2c3
Create Date: 2026-09-24 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op


revision: str = 'f9a0b1c2d3e4'
down_revision: Union[str, None] = 'd8e9f0a1b2c3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("""
        CREATE FUNCTION ai_call_logs_reject_mutation() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'ai_call_logs is an append-only audit log: % is not allowed', TG_OP
                USING ERRCODE = 'restrict_violation';
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER ai_call_logs_no_update_delete
        BEFORE UPDATE OR DELETE ON ai_call_logs
        FOR EACH ROW EXECUTE FUNCTION ai_call_logs_reject_mutation()
    """)
    # TRUNCATE does not fire row-level triggers, so it needs its own.
    op.execute("""
        CREATE TRIGGER ai_call_logs_no_truncate
        BEFORE TRUNCATE ON ai_call_logs
        FOR EACH STATEMENT EXECUTE FUNCTION ai_call_logs_reject_mutation()
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER ai_call_logs_no_truncate ON ai_call_logs")
    op.execute("DROP TRIGGER ai_call_logs_no_update_delete ON ai_call_logs")
    op.execute("DROP FUNCTION ai_call_logs_reject_mutation()")
