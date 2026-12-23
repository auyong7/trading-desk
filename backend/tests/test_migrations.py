import os
import subprocess
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, text

from app.core.config import settings


@pytest.fixture(scope="module")
def sync_engine(db_ok):
    engine = create_engine(settings.DATABASE_SYNC_URL)
    yield engine
    engine.dispose()


def _has_timescaledb(engine) -> bool:
    with engine.connect() as conn:
        result = conn.execute(
            text("SELECT 1 FROM pg_extension WHERE extname = 'timescaledb'")
        )
        return result.fetchone() is not None


def test_ohlcv_table_exists(sync_engine):
    insp = inspect(sync_engine)
    assert "ohlcv" in insp.get_table_names()


def test_universe_events_table_exists(sync_engine):
    insp = inspect(sync_engine)
    assert "universe_events" in insp.get_table_names()


def test_ticker_aliases_table_exists(sync_engine):
    insp = inspect(sync_engine)
    assert "ticker_aliases" in insp.get_table_names()


def test_ohlcv_is_hypertable(sync_engine):
    if not _has_timescaledb(sync_engine):
        pytest.skip("TimescaleDB extension not installed — skipping hypertable check")
    with sync_engine.connect() as conn:
        result = conn.execute(text(
            "SELECT * FROM timescaledb_information.hypertables "
            "WHERE hypertable_name = 'ohlcv'"
        ))
        rows = result.fetchall()
    assert len(rows) == 1, "ohlcv must be a TimescaleDB hypertable"


@pytest.fixture
def scratch_database_url(db_ok):
    """Create a throwaway database on the same Postgres server so the full
    migration chain can be run against a genuinely clean schema, rather than
    the shared test DB which already has every revision applied."""
    admin_engine = create_engine(settings.DATABASE_SYNC_URL, isolation_level="AUTOCOMMIT")
    db_name = f"migration_smoke_{uuid.uuid4().hex[:8]}"
    try:
        with admin_engine.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{db_name}"'))
    except Exception as exc:
        admin_engine.dispose()
        pytest.skip(f"could not create a scratch database for the migration smoke test: {exc}")

    base_url = settings.DATABASE_SYNC_URL.rsplit("/", 1)[0]
    yield f"{base_url}/{db_name}"

    with admin_engine.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)'))
    admin_engine.dispose()


def test_alembic_upgrade_head_succeeds_in_clean_env(scratch_database_url):
    """Regression guard: `alembic upgrade head` must succeed from scratch
    using only the env vars this process actually has. Migration
    e7f8a9b0c1d2 calls encrypt() during upgrade(), which raises RuntimeError
    if SETTINGS_ENCRYPTION_KEY isn't set — that gap wasn't in ci.yml and
    would have failed this test instead of surfacing only when someone ran
    the migration by hand."""
    backend_dir = Path(__file__).resolve().parent.parent
    env = {**os.environ, "DATABASE_SYNC_URL": scratch_database_url}
    result = subprocess.run(
        ["alembic", "upgrade", "head"],
        cwd=backend_dir,
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_alembic_upgrade_head_fails_loudly_without_settings_encryption_key(scratch_database_url):
    """The other side of the guard above: this must fail — and fail with a
    clear message naming the missing var — not hang, silently succeed, or
    die with an opaque traceback. Without that, a future migration gaining
    the same kind of env-var dependency could regress to failing only when
    someone runs it by hand, which is the exact gap 054e5da closed for
    SETTINGS_ENCRYPTION_KEY specifically."""
    backend_dir = Path(__file__).resolve().parent.parent
    env = {**os.environ, "DATABASE_SYNC_URL": scratch_database_url, "SETTINGS_ENCRYPTION_KEY": ""}
    result = subprocess.run(
        ["alembic", "upgrade", "head"],
        cwd=backend_dir,
        env=env,
        capture_output=True,
        text=True,
    )
    output = result.stdout + result.stderr
    assert result.returncode != 0, "expected upgrade to fail without SETTINGS_ENCRYPTION_KEY"
    assert "SETTINGS_ENCRYPTION_KEY" in output, output
