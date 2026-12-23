"""audit_events: append-only log of control actions and order states

External audit 2026-12-22 CO-2/CO-3. The app writes control actions through
app/core/audit.py. Order states are written by a trigger, because orders are
updated in place from many code paths. UPDATE, DELETE and TRUNCATE are
rejected, as for ai_call_logs.

Revision ID: b17c8d9e0f2a
Revises: a06b7c8d9e1f
Create Date: 2026-12-22 00:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = 'b17c8d9e0f2a'
down_revision: Union[str, None] = 'a06b7c8d9e1f'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "audit_events",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("at", sa.DateTime(timezone=True), server_default=sa.text("clock_timestamp()"), nullable=False),
        sa.Column("actor", sa.String(254), nullable=True),  # NULL = the system
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("detail", postgresql.JSONB(), nullable=False),
    )
    op.create_index("ix_audit_events_action_at", "audit_events", ["action", "at"])
    op.execute("""
        CREATE FUNCTION audit_events_reject_mutation() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'audit_events is an append-only audit log: % is not allowed', TG_OP
                USING ERRCODE = 'restrict_violation';
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER audit_events_no_update_delete
        BEFORE UPDATE OR DELETE ON audit_events
        FOR EACH ROW EXECUTE FUNCTION audit_events_reject_mutation()
    """)
    op.execute("""
        CREATE TRIGGER audit_events_no_truncate
        BEFORE TRUNCATE ON audit_events
        FOR EACH STATEMENT EXECUTE FUNCTION audit_events_reject_mutation()
    """)
    op.execute("""
        CREATE FUNCTION orders_record_state() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE
            o orders%ROWTYPE;
            previous text;
        BEGIN
            IF TG_OP = 'DELETE' THEN
                o := OLD;
            ELSE
                o := NEW;
            END IF;
            IF TG_OP = 'UPDATE' THEN
                IF (NEW.status, NEW.submission_state, NEW.broker_order_id, NEW.filled_qty, NEW.filled_avg_price)
                   IS NOT DISTINCT FROM
                   (OLD.status, OLD.submission_state, OLD.broker_order_id, OLD.filled_qty, OLD.filled_avg_price)
                THEN
                    RETURN NULL;
                END IF;
                previous := OLD.status;
            END IF;
            INSERT INTO audit_events (action, detail) VALUES (
                CASE WHEN TG_OP = 'DELETE' THEN 'order_deleted' ELSE 'order_state' END,
                jsonb_build_object(
                    'order_id', o.id, 'broker_order_id', o.broker_order_id, 'symbol', o.symbol,
                    'side', o.side, 'qty', o.qty, 'source', o.source, 'paper', o.paper,
                    'previous_status', previous, 'status', o.status,
                    'submission_state', o.submission_state,
                    'filled_qty', o.filled_qty, 'filled_avg_price', o.filled_avg_price));
            RETURN NULL;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER orders_record_state
        AFTER INSERT OR UPDATE OR DELETE ON orders
        FOR EACH ROW EXECUTE FUNCTION orders_record_state()
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER orders_record_state ON orders")
    op.execute("DROP FUNCTION orders_record_state()")
    op.drop_table("audit_events")
    op.execute("DROP FUNCTION audit_events_reject_mutation()")
