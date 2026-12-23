"""Append-only log of control actions (external audit 2026-12-22 CO-2): who
halted, resumed, or changed a trading control or credential, and when. Order
states go to the same table through a database trigger (migration
b17c8d9e0f2a), which also rejects any change to a written row."""
import json
import logging

from sqlalchemy import text

logger = logging.getLogger(__name__)


def record(conn, action: str, actor: str | None = None, **detail) -> None:
    """Write one event in the caller's transaction (Connection or Session), so
    an action that can't be recorded doesn't happen. Never pass a secret."""
    conn.execute(text("INSERT INTO audit_events (actor, action, detail) VALUES (:actor, :action, :detail)"),
                 {"actor": actor, "action": action, "detail": json.dumps(detail, default=str)})


def record_safely(action: str, actor: str | None = None, **detail) -> None:
    """For what must go ahead regardless (a halt) or has already happened."""
    from app.core.database import sync_engine
    try:
        with sync_engine.begin() as conn:
            record(conn, action, actor, **detail)
    except Exception:
        logger.exception("Audit event %s could not be recorded: %s", action, detail)
