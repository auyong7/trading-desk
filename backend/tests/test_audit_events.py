"""Append-only log of control actions and order states (external audit
CO-2, CO-3). Rows stay in the test database: nothing may delete them."""
import os
import subprocess
import sys
import uuid
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError, InternalError, OperationalError

from app.core.auth import get_current_user
from app.core.database import sync_engine
from app.core.deps import get_current_admin_user
from app.main import app

ADMIN = "audit-admin@example.com"


@pytest.fixture
def since(db_ok):
    """events(action) -> [(actor, detail)] written since the test began."""
    assert sync_engine.url.database.endswith("_test")
    with sync_engine.connect() as conn:
        start = conn.execute(text("SELECT COALESCE(MAX(id), 0) FROM audit_events")).scalar_one()

    def events(action):
        with sync_engine.connect() as conn:
            return [tuple(r) for r in conn.execute(text(
                "SELECT actor, detail FROM audit_events WHERE id > :i AND action = :a ORDER BY id"),
                {"i": start, "a": action})]
    return events


@pytest.fixture
def client():
    app.dependency_overrides[get_current_user] = lambda: ADMIN
    app.dependency_overrides[get_current_admin_user] = lambda: MagicMock(email=ADMIN, id=1)
    yield TestClient(app)
    app.dependency_overrides.pop(get_current_user, None)
    app.dependency_overrides.pop(get_current_admin_user, None)


@pytest.fixture
def breaker_store(mocker):
    store = {}
    redis = MagicMock()
    redis.set.side_effect = lambda k, v, **kw: store.__setitem__(k, v)
    redis.setex.side_effect = lambda k, ttl, v: store.__setitem__(k, v)
    redis.get.side_effect = store.get
    redis.delete.side_effect = lambda k: store.pop(k, None)
    mocker.patch("execution.circuit_breaker.redis_client", redis)
    mocker.patch("execution.circuit_breaker.send_alert")
    return store


@pytest.mark.parametrize("statement", [
    "UPDATE audit_events SET actor = 'x'", "DELETE FROM audit_events", "TRUNCATE audit_events"])
def test_log_is_append_only(since, statement):
    from app.core.audit import record
    with sync_engine.begin() as conn:
        record(conn, "test_event", "t")
    with pytest.raises((IntegrityError, InternalError, OperationalError), match="append-only"):
        with sync_engine.begin() as conn:
            conn.execute(text(statement))
    assert since("test_event") == [("t", {})]


def test_log_is_append_only_in_a_newly_migrated_database(db_ok):
    """The shared test database may have been migrated by an older version of
    the migrations, so this runs all of them on an empty one."""
    name = f"audit_{uuid.uuid4().hex[:12]}_test"
    url = sync_engine.url.set(database=name)
    admin = create_engine(sync_engine.url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    engine = create_engine(url)
    try:
        with admin.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{name}"'))
        subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], check=True, capture_output=True,
                       cwd=Path(__file__).resolve().parents[1],
                       env={**os.environ, "DATABASE_SYNC_URL": url.render_as_string(hide_password=False)})
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO audit_events (id, actor, action, detail) VALUES (1, 'a', 'halt', '{}')"))
        for statement in (
                "UPDATE audit_events SET actor = 'x'",
                "INSERT INTO audit_events (id, action, detail) VALUES (1, 'x', '{}') "
                "ON CONFLICT (id) DO UPDATE SET action = 'x'",
                "DELETE FROM audit_events",
                "TRUNCATE audit_events CASCADE"):
            with pytest.raises((IntegrityError, InternalError, OperationalError), match="append-only"):
                with engine.begin() as conn:
                    conn.execute(text(statement))
        with engine.connect() as conn:
            assert conn.execute(text("SELECT id, actor, action FROM audit_events")).all() == [(1, "a", "halt")]
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


def test_every_order_state_is_kept(since):
    """Orders are updated in place from seven places, so the database records
    the sequence itself."""
    oid = f"aud-{uuid.uuid4().hex[:12]}"
    with sync_engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO orders (broker_order_id, symbol, side, qty, filled_qty, order_type,
                                status, source, paper, submission_state)
            VALUES (:o, 'ZZAUD', 'buy', 10, 0, 'market', 'new', 'manual', true, 'submitted')"""), {"o": oid})
    try:
        for change in ("status = 'partially_filled', filled_qty = 4, filled_avg_price = 10",
                       "updated_at = NOW()",  # a poll that changed nothing
                       "status = 'filled', filled_qty = 10"):
            with sync_engine.begin() as conn:
                conn.execute(text(f"UPDATE orders SET {change} WHERE broker_order_id = :o"), {"o": oid})
    finally:
        with sync_engine.begin() as conn:
            conn.execute(text("DELETE FROM orders WHERE broker_order_id = :o"), {"o": oid})
    states = [d for _, d in since("order_state") if d["broker_order_id"] == oid]
    assert [(d["previous_status"], d["status"], d["filled_qty"]) for d in states] == [
        (None, "new", 0), ("new", "partially_filled", 4), ("partially_filled", "filled", 10)]
    assert [d["status"] for _, d in since("order_deleted") if d["broker_order_id"] == oid] == ["filled"]


def test_halt_and_resume_are_recorded_with_actor_and_reason(since, client, breaker_store):
    assert client.post("/execution/halt").status_code == 200
    assert client.delete("/execution/halt", params={"reason": "checked the book, all fine"}).status_code == 200
    assert since("halt") == [(ADMIN, {"reason": "manual halt via API", "until_cleared": True})]
    assert since("halt_cleared") == [
        (ADMIN, {"reason": "checked the book, all fine", "halt": "manual halt via API"})]


@pytest.mark.parametrize("params", [{}, {"reason": "ok"}, {"reason": "            "}])
def test_resuming_needs_a_reason(client, breaker_store, params):
    client.post("/execution/halt")
    assert client.delete("/execution/halt", params=params).status_code == 422
    assert breaker_store  # still halted


def test_resume_is_refused_when_it_cannot_be_recorded(client, breaker_store, mocker):
    client.post("/execution/halt")
    mocker.patch("app.core.audit.record", side_effect=RuntimeError("db down"))
    with pytest.raises(RuntimeError):
        client.delete("/execution/halt", params={"reason": "checked the book, all fine"})
    assert breaker_store


def test_halt_works_when_it_cannot_be_recorded(breaker_store, mocker):
    from execution import circuit_breaker
    mocker.patch("app.core.audit.record", side_effect=RuntimeError("db down"))
    circuit_breaker.halt("drawdown")
    assert circuit_breaker.is_halted() == "drawdown"


@pytest.mark.parametrize("enabled,allowed", [(True, False), (False, True)])
def test_only_turning_auto_buy_on_needs_the_log(client, breaker_store, mocker, enabled, allowed):
    mocker.patch("app.core.audit.record", side_effect=RuntimeError("db down"))
    quiet = TestClient(app, raise_server_exceptions=False)
    ok = quiet.post("/execution/auto-execute", json={"enabled": enabled}).status_code == 200
    assert ok is allowed
    assert ("exec:auto_execute_ai_setups" in breaker_store) is allowed


def test_repeated_automatic_halts_are_recorded_once(since, breaker_store):
    """The monitor halts again every minute while a breach lasts."""
    from execution import circuit_breaker
    circuit_breaker.halt("down 3.1%", ttl=600)
    circuit_breaker.halt("down 3.2%", ttl=600)
    assert since("halt") == [(None, {"reason": "down 3.1%", "until_cleared": False})]


def test_automatic_flatten_is_recorded(since, breaker_store):
    from execution import circuit_breaker
    broker = MagicMock(paper=True)
    broker.close_all_positions.side_effect = RuntimeError("503")
    circuit_breaker._close_book("drawdown", broker, "1")
    broker.close_all_positions.side_effect = None
    broker.close_all_positions.return_value = []
    circuit_breaker._close_book("drawdown", broker, "1")
    assert [d for _, d in since("flatten")] == [
        {"reason": "drawdown", "close_orders": 0, "error": "503"}, {"reason": "drawdown", "close_orders": 0}]


def test_automation_and_peak_changes_are_recorded(since, client, breaker_store, mocker):
    broker = MagicMock()
    broker.get_account.return_value = {"account_id": "a1", "paper": True, "equity": 5.0}
    mocker.patch("app.api.execution._get_broker", return_value=broker)
    client.post("/execution/auto-execute", json={"enabled": True})
    client.post("/execution/reset-peak")
    assert since("auto_execute_changed") == [(ADMIN, {"enabled": True})]
    assert since("equity_peak_reset") == [(ADMIN, {"account_id": "a1", "equity": 5.0})]


def test_setting_changes_are_recorded_without_secrets(since, client, mocker):
    mocker.patch("app.api.system_settings._validate_value")
    keys = ("AI_RATE_LIMIT_PER_MINUTE", "ALPACA_SECRET_KEY")
    try:
        client.put(f"/settings/system/{keys[0]}", json={"value": "7"})
        client.put(f"/settings/system/{keys[1]}", json={"value": "very-secret"})
        client.delete(f"/settings/system/{keys[0]}")
    finally:
        with sync_engine.begin() as conn:
            conn.execute(text("DELETE FROM system_settings WHERE key = ANY(:k)"), {"k": list(keys)})
    changed = since("setting_changed")
    assert changed == [(ADMIN, {"key": keys[0], "value": "7"}), (ADMIN, {"key": keys[1]})]
    assert since("setting_cleared") == [(ADMIN, {"key": keys[0]})]
    assert "very-secret" not in str(changed)


def test_logins_are_recorded(since, redis_ok):
    from tests.user_helpers import create_test_user
    email = create_test_user(f"audit-{uuid.uuid4().hex[:8]}@example.com")
    try:
        c = TestClient(app)
        c.post("/auth/login", data={"username": email, "password": "wrong-pass"})
        c.post("/auth/login", data={"username": "nobody@example.com", "password": "wrong-pass"})
        assert c.post("/auth/login", data={"username": email, "password": "secret123"}).status_code == 200
    finally:
        with sync_engine.begin() as conn:
            conn.execute(text("DELETE FROM users WHERE email = :e"), {"e": email})
    # an unknown address isn't recorded: anyone could fill the log with those
    assert [a for a, _ in since("login_failed")] == [email]
    assert [a for a, _ in since("login")] == [email]
