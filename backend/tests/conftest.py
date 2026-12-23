"""
Shared pytest fixtures and infrastructure availability checks.

Tests that require live Redis or PostgreSQL use the `redis_ok` or `db_ok`
fixtures below — they call pytest.skip() when the service isn't reachable,
so the test is marked SKIPPED (not FAILED) in a local dev environment without
Docker running.  CI always has both services up, so all tests run there.
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest


def _use_scratch_database() -> None:
    """Point every engine at a separate `<db>_test` database, migrated to head.

    The suite used to run against the live dev DB and leaked fake rows into it
    (thousands of @example.com users, AAPL orders on the Recent Orders table)
    and once wiped ai_call_logs. This runs at conftest import — before any
    app module builds an engine from `settings` — so nothing a test writes can
    reach the real database. Postgres unreachable -> leave settings alone; the
    db_ok-gated tests skip and the rest never open a connection."""
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url
    from sqlalchemy.exc import OperationalError

    from app.core.config import settings

    real = make_url(settings.DATABASE_SYNC_URL)
    scratch = f"{real.database}_test"
    admin = create_engine(real.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            if not conn.execute(text("SELECT 1 FROM pg_database WHERE datname = :n"),
                                {"n": scratch}).scalar():
                conn.execute(text(f'CREATE DATABASE "{scratch}"'))
    except OperationalError:
        return
    finally:
        admin.dispose()

    sync_url = real.set(database=scratch).render_as_string(hide_password=False)
    async_url = make_url(settings.DATABASE_URL).set(database=scratch).render_as_string(hide_password=False)
    settings.DATABASE_SYNC_URL, settings.DATABASE_URL = sync_url, async_url
    os.environ["DATABASE_SYNC_URL"], os.environ["DATABASE_URL"] = sync_url, async_url
    assert make_url(settings.DATABASE_SYNC_URL).database.endswith("_test")

    # Subprocess: alembic's env.py calls logging.config.fileConfig, which would
    # disable loggers in this process. Cheap no-op when already at head.
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"],
                   cwd=Path(__file__).resolve().parents[1], check=True, capture_output=True)


_use_scratch_database()


@pytest.fixture(scope="session")
def redis_ok():
    """Skip the test if Redis is not reachable."""
    from app.core.redis_client import redis_client
    try:
        redis_client.ping()
    except Exception:
        pytest.skip("Redis not reachable — start Docker to run this test")


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    """get_effective_setting() (app/core/system_settings.py) caches for a
    few seconds. Several tests write system_settings rows directly via SQL,
    bypassing the PUT/DELETE endpoints that invalidate it — clear it around
    every test so no test can see a value cached by an earlier one."""
    from app.core.system_settings import invalidate_effective_setting_cache
    invalidate_effective_setting_cache()
    yield
    invalidate_effective_setting_cache()


@pytest.fixture(scope="session")
def db_ok():
    """Skip the test if PostgreSQL is not reachable."""
    from sqlalchemy import create_engine, text

    from app.core.config import settings
    engine = create_engine(settings.DATABASE_SYNC_URL)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception:
        engine.dispose()
        pytest.skip("PostgreSQL not reachable — start Docker to run this test")
    engine.dispose()


@pytest.fixture
def mock_effective_setting(mocker):
    """Patch the DB-backed settings resolver (app.core.system_settings), the
    boundary ClaudeAnalyst/AlpacaBroker actually read credentials through —
    patching settings.* directly is a no-op once a system_settings row
    exists for a key. Call it with the values a test needs, e.g.
    mock_effective_setting(setting="") to simulate "not configured"."""
    def _apply(setting="test-key", boolean=True):
        mocker.patch("app.core.system_settings.get_effective_setting", return_value=setting)
        mocker.patch("app.core.system_settings.get_effective_bool", return_value=boolean)
    return _apply


@pytest.fixture
def _isolated_noob_configs(db_ok):
    """Shared by test_noob_mode.py and test_noob_mode_api.py.

    execute_noob_mode_setups/enforce_noob_mode_exits (app/tasks/
    auto_trade_tasks.py) process every ENABLED NoobModeConfig row in the DB,
    platform-wide — and a real Celery worker/beat runs against this same
    dev database outside of test runs. A leaked enabled=True row is
    indistinguishable from a real config to those scheduled tasks (a leaked
    horizon="day" row would force-exit the real user's week/month
    positions) — this isn't just test-hygiene, it's a live-safety issue on
    this machine specifically.

    Also covers `orders` rows: several of these same tests call
    _insert_noob_order/_insert_noob_buy_order (test_noob_mode.py) to write
    fake strategy='noob_mode' Order rows directly into this same live DB,
    to simulate an already-open position — those leaked into the real
    Automation page's "Orders by Strategy" table the same way the configs
    did (found 2026-09-22 via a user screenshot showing 148 fake orders
    with garbage symbols). Same root cause, same fix shape.

    Before the test: snapshot every pre-existing noob_mode_configs row (so
    nothing that already existed — enabled or not, e.g. a real disabled
    config — is ever deleted by this fixture) and, of those, disable
    whichever were enabled, so a test's own config is the only one the task
    under test sees. Also snapshot every pre-existing orders.id with
    strategy='noob_mode'.
    After the test: restore those pre-existing enabled configs, then delete
    every config row (and its synthetic user, via the users.id -> user_id
    FK) that the test itself created, and every strategy='noob_mode' order
    row not in the pre-existing snapshot — nothing a test creates is
    allowed to survive, in either table."""
    from sqlalchemy import text
    from sqlalchemy.orm import Session

    from app.core.database import sync_engine

    with Session(sync_engine) as session:
        pre_existing_all_ids = {row[0] for row in session.execute(
            text("SELECT id FROM noob_mode_configs")).fetchall()}
        pre_existing_enabled_ids = {row[0] for row in session.execute(
            text("SELECT id FROM noob_mode_configs WHERE enabled = true")).fetchall()}
        pre_existing_order_ids = {row[0] for row in session.execute(
            text("SELECT id FROM orders WHERE strategy = 'noob_mode'")).fetchall()}
        if pre_existing_enabled_ids:
            session.execute(text(
                "UPDATE noob_mode_configs SET enabled = false WHERE id = ANY(:ids)"),
                {"ids": list(pre_existing_enabled_ids)})
            session.commit()
    yield
    with Session(sync_engine) as session:
        if pre_existing_enabled_ids:
            session.execute(text(
                "UPDATE noob_mode_configs SET enabled = true WHERE id = ANY(:ids)"),
                {"ids": list(pre_existing_enabled_ids)})
        all_rows = session.execute(
            text("SELECT id, user_id FROM noob_mode_configs")).fetchall()
        to_delete = [(cid, uid) for cid, uid in all_rows if cid not in pre_existing_all_ids]
        if to_delete:
            config_ids = [cid for cid, _ in to_delete]
            user_ids = [uid for _, uid in to_delete]
            session.execute(text(
                "DELETE FROM noob_mode_configs WHERE id = ANY(:ids)"), {"ids": config_ids})
            session.execute(text(
                "DELETE FROM users WHERE id = ANY(:ids)"), {"ids": user_ids})
        new_order_ids = {row[0] for row in session.execute(
            text("SELECT id FROM orders WHERE strategy = 'noob_mode'")).fetchall()
        } - pre_existing_order_ids
        if new_order_ids:
            session.execute(text(
                "DELETE FROM orders WHERE id = ANY(:ids)"), {"ids": list(new_order_ids)})
        session.commit()


@pytest.fixture
def db_setting():
    """Write/clear system_settings rows directly (bypassing the PUT/DELETE
    API), for tests proving get_effective_setting()/get_effective_bool()
    read a DB-stored value ahead of the settings.* fallback."""
    from sqlalchemy.orm import Session

    from app.core.database import sync_engine
    from app.core.encryption import encrypt
    from app.core.system_settings import invalidate_effective_setting_cache
    from app.models.system_setting import SystemSetting

    class _DbSetting:
        @staticmethod
        def set(key, value):
            with Session(sync_engine) as session:
                row = session.get(SystemSetting, key)
                if row is None:
                    row = SystemSetting(key=key)
                    session.add(row)
                row.encrypted_value = encrypt(value)
                session.commit()
            invalidate_effective_setting_cache(key)

        @staticmethod
        def clear(key):
            with Session(sync_engine) as session:
                row = session.get(SystemSetting, key)
                if row:
                    session.delete(row)
                    session.commit()
            invalidate_effective_setting_cache(key)

        @staticmethod
        def snapshot(key):
            """Capture whatever's currently stored for `key` (or None if
            absent) so a test that overwrites one of the real singleton
            SETTING_KEYS (ALPACA_API_KEY, etc.) can put it back exactly
            afterward instead of leaving the row cleared — `clear()` above
            is only safe for a key nothing else ever reads."""
            with Session(sync_engine) as session:
                row = session.get(SystemSetting, key)
                return (row.encrypted_value, row.updated_by) if row else None

        @staticmethod
        def restore(key, snapshot):
            with Session(sync_engine) as session:
                row = session.get(SystemSetting, key)
                if snapshot is None:
                    if row is not None:
                        session.delete(row)
                else:
                    encrypted_value, updated_by = snapshot
                    if row is None:
                        row = SystemSetting(key=key)
                        session.add(row)
                    row.encrypted_value = encrypted_value
                    row.updated_by = updated_by
                session.commit()
            invalidate_effective_setting_cache(key)

    return _DbSetting()
