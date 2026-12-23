"""Changing SETTINGS_ENCRYPTION_KEY (external audit SE-3)."""
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core import encryption
from app.core.config import settings
from app.core.database import sync_engine

OLD, NEW = Fernet.generate_key().decode(), Fernet.generate_key().decode()


def _keys(monkeypatch, current, previous=""):
    monkeypatch.setattr(settings, "SETTINGS_ENCRYPTION_KEY", current)
    monkeypatch.setattr(settings, "SETTINGS_ENCRYPTION_KEY_PREVIOUS", previous, raising=False)


def test_previous_key_still_reads_but_never_writes(monkeypatch):
    _keys(monkeypatch, OLD)
    stored = encryption.encrypt("sk-1")
    _keys(monkeypatch, NEW, OLD)
    assert encryption.decrypt(stored) == "sk-1"
    fresh = encryption.encrypt("sk-2")
    _keys(monkeypatch, NEW)
    assert encryption.decrypt(fresh) == "sk-2"
    with pytest.raises(ValueError):
        encryption.decrypt(stored)


@pytest.fixture
def conn(db_ok, monkeypatch):
    """Private copies of the three tables, shadowing the real ones; the AI log
    keeps its append-only trigger."""
    _keys(monkeypatch, OLD)
    with sync_engine.connect() as c:
        for table in ("system_settings", "users", "ai_call_logs"):
            c.execute(text(f"CREATE TEMP TABLE {table} (LIKE public.{table} INCLUDING ALL)"))
        c.execute(text("CREATE TRIGGER t BEFORE UPDATE OR DELETE ON ai_call_logs FOR EACH ROW "
                       "EXECUTE FUNCTION ai_call_logs_reject_mutation()"))
        c.execute(text("INSERT INTO system_settings (key, encrypted_value) VALUES ('A', :v)"),
                  {"v": encryption.encrypt("sk-1")})
        c.execute(text("INSERT INTO users (id, email, hashed_password, preferred_language, "
                       "totp_secret_encrypted) VALUES (1, 'a@x.com', 'h', 'en', :v), "
                       "(2, 'b@x.com', 'h', 'en', NULL)"),
                  {"v": encryption.encrypt("TOTP")})
        c.execute(text("INSERT INTO ai_call_logs (id, method, model, source, user_email, "
                       "request_data, response_data) VALUES "
                       "(1, 'm', 'x', 'http', 'a@x.com', :q, :r), (2, 'm', 'x', 'http', NULL, :q, NULL), "
                       "(3, 'm', 'x', 'http', NULL, NULL, NULL)"),
                  {"q": encryption.encrypt("prompt"), "r": encryption.encrypt("answer")})
        yield c
        c.rollback()


def _stored(conn):
    return [v for sql in ("SELECT encrypted_value FROM system_settings",
                          "SELECT totp_secret_encrypted FROM users ORDER BY id",
                          "SELECT request_data FROM ai_call_logs ORDER BY id",
                          "SELECT response_data FROM ai_call_logs ORDER BY id")
            for v in conn.execute(text(sql)).scalars()]


def test_rotation_moves_every_value_to_the_new_key(conn, monkeypatch):
    from app.core.key_rotation import rotate
    meta = "SELECT id, timestamp, method, model, source, user_email FROM ai_call_logs ORDER BY id"
    before = conn.execute(text(meta)).fetchall()
    _keys(monkeypatch, NEW, OLD)
    assert rotate(conn) == {"system_settings": 1, "users": 1, "ai_call_logs": 2}
    _keys(monkeypatch, NEW)
    assert [v and encryption.decrypt(v) for v in _stored(conn)] == [
        "sk-1", "TOTP", None, "prompt", "prompt", None, "answer", None, None]
    assert conn.execute(text(meta)).fetchall() == before
    # Run again without the old key: proves nothing still needs it.
    assert rotate(conn) == {"system_settings": 0, "users": 0, "ai_call_logs": 0}


def test_an_unreadable_value_stops_the_rotation_and_is_named(conn, monkeypatch):
    from app.core.key_rotation import rotate
    _keys(monkeypatch, NEW)  # the old key was forgotten
    before = _stored(conn)
    with pytest.raises(ValueError, match="system_settings A"):
        rotate(conn)
    assert _stored(conn) == before


@pytest.mark.parametrize("change", [
    "model = 'other'", "user_email = 'z'", "request_data = NULL", "response_data = 'x'"])
def test_reencrypting_cannot_change_anything_else_in_the_ai_log(conn, change):
    """Row 2 has a request and no response: re-encryption keeps that shape."""
    with pytest.raises(DBAPIError, match="append-only"):
        conn.execute(text("SELECT set_config('app.ai_audit_maintenance', 'reencrypt', true)"))
        conn.execute(text(f"UPDATE ai_call_logs SET {change} WHERE id = 2"))


def test_reencrypting_does_not_leave_the_ai_log_writable(conn):
    conn.execute(text("SELECT reencrypt_ai_call_log(1, 'q', 'r')"))
    with pytest.raises(DBAPIError, match="append-only"):
        conn.execute(text("UPDATE ai_call_logs SET request_data = 'x' WHERE id = 1"))
