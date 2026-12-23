"""ai_call_logs must stay append-only. Read-only check: it inspects the
catalog and never writes to (or deletes from) the real audit table."""
from sqlalchemy import text

from app.core.database import sync_engine


def test_ai_call_logs_rejects_update_delete_and_truncate():
    with sync_engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT tgname, tgenabled, tgtype FROM pg_trigger "
            "WHERE tgrelid = 'ai_call_logs'::regclass AND NOT tgisinternal")).fetchall()
    triggers = {name: (enabled, tgtype) for name, enabled, tgtype in rows}
    assert set(triggers) == {"ai_call_logs_no_update_delete", "ai_call_logs_no_truncate"}
    assert all(enabled == "O" for enabled, _ in triggers.values()), "trigger disabled"
    # tgtype bits: 1=ROW, 2=BEFORE, 8=DELETE, 16=UPDATE, 32=TRUNCATE
    row_bits = triggers["ai_call_logs_no_update_delete"][1]
    assert row_bits & 1 and row_bits & 2 and row_bits & 8 and row_bits & 16
    assert triggers["ai_call_logs_no_truncate"][1] & 32
