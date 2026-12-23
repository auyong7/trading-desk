"""AI audit-log retention: kept forever, with per-user erasure on chat clear.
The SQL functions themselves are exercised against a scratch Postgres, never
the real ai_call_logs table; here the engine is mocked."""
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from app.core.auth import get_current_user
from app.main import app


def _engine():
    engine = MagicMock()
    conn = engine.begin.return_value.__enter__.return_value
    return engine, conn


def test_nothing_purges_the_ai_log_on_a_schedule():
    """Owner decision 2026-12-22 (external audit CO-4): keep AI call records."""
    from app.worker import celery_app
    assert not [t for t in celery_app.tasks if "purge" in t]
    assert not [e for e in celery_app.conf.beat_schedule if "purge" in e]


def test_clear_chat_history_erases_callers_audit_payloads(mocker):
    engine, conn = _engine()
    conn.execute.return_value.rowcount = 2
    mocker.patch("app.api.ai.sync_engine", engine)
    mocker.patch("app.core.system_settings.get_effective_int", return_value=60)
    mocker.patch("app.api.ai.consume_rate_limit", return_value=True)
    app.dependency_overrides[get_current_user] = lambda: "test@example.com"
    try:
        resp = TestClient(app).delete("/ai/chat/history")
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    assert resp.status_code == 200
    calls = [(str(c.args[0]), c.args[1]) for c in conn.execute.call_args_list]
    assert any("erase_ai_call_log_user" in s and p == {"u": "test@example.com"} for s, p in calls)
