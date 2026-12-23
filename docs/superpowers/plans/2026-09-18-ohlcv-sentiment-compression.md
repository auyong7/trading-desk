# OHLCV/Sentiment TimescaleDB Compression Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Stop unbounded storage growth on the `ohlcv` and `sentiment` TimescaleDB hypertables by compressing chunks older than 30 days, without deleting any data.

**Architecture:** A single Alembic migration enables native TimescaleDB compression on both hypertables and registers `add_compression_policy(..., INTERVAL '30 days')` for each. TimescaleDB's own background job scheduler (visible in `timescaledb_information.jobs`) then runs compression automatically — no new Celery task or `app/worker.py` beat entry. A pytest test (skipped without a live DB, matching the existing `db_ok` fixture pattern) verifies the compression settings and policy jobs exist, and exercises one compression run end-to-end against real data already old enough to qualify.

**Tech Stack:** PostgreSQL 15 + TimescaleDB (`timescale/timescaledb:latest-pg15`), SQLAlchemy 2 (sync engine) + Alembic, pytest.

**Spec:** No separate spec doc — this plan was scoped directly with the user via `/clear`'d conversation on 2026-09-18: they noticed growing table sizes in psql; investigation found `ohlcv` (~30K rows/day, 5-minute bars, no bound since 2025-07-01) and `sentiment` (~100–700 rows/day, since 2020) are the only tables with real unbounded growth and zero cleanup. User confirmed: compress both after 30 days, never hard-delete. `1d` bars (used by `backend/backtest/data.py`'s `load_ohlcv`, always small — ~500 rows/day) stay in scope for compression too since `ohlcv` is chunked by `time` only, not by `timeframe` — compression doesn't affect their queryability, only write speed on rare backfills reaching >30 days back.

## Global Constraints

- New Alembic migration's `down_revision` must chain from current head `d0d1825057a5` (verify with `alembic heads` before writing — this plan was scoped against that head on 2026-09-18).
- Follow the existing defensive pattern from `backend/alembic/versions/ec1851ab291b_initial_schema.py` (lines 100–113): wrap each TimescaleDB-specific statement in `SAVEPOINT` + `try/except` so the migration degrades gracefully if the extension/feature is ever unavailable.
- No application code changes — this is a DB-policy-only change. Do not touch `backend/app/worker.py`, `backend/ingest/`, or any ingest task.
- Match existing test style: use the `db_ok` fixture (`backend/tests/conftest.py:34`) to skip cleanly when Postgres isn't reachable, and `app.core.database.sync_engine` for the connection (same pattern as `backend/tests/conftest.py:68`).

---

## File Structure

| File | Change |
|---|---|
| `backend/alembic/versions/<new>_add_ohlcv_sentiment_compression.py` | Create — enables compression + registers 30-day compression policy on `ohlcv` and `sentiment` |
| `backend/tests/test_ohlcv_sentiment_compression.py` | Create — verifies compression settings and policy jobs exist, and that compression actually runs |

---

### Task 1: Compression migration + verification test

**Files:**
- Create: `backend/alembic/versions/<new>_add_ohlcv_sentiment_compression.py`
- Test: `backend/tests/test_ohlcv_sentiment_compression.py`

**Interfaces:**
- Consumes: `app.core.database.sync_engine` (existing), `backend/tests/conftest.py`'s `db_ok` fixture (existing)
- Produces: nothing consumed by later tasks — this is the only task in this plan

- [ ] **Step 1: Confirm the migration chain point**

Run: `cd backend && alembic heads`
Expected: `d0d1825057a5 (head)` — if different, use whatever head is printed as `down_revision` below instead.

- [ ] **Step 2: Generate the migration skeleton**

Run: `cd backend && alembic revision -m "add_ohlcv_sentiment_compression"`

This creates a new file under `backend/alembic/versions/` with a fresh revision id and `down_revision = 'd0d1825057a5'` already filled in. Note the generated filename and revision id for the next step.

- [ ] **Step 3: Write the failing test**

```python
"""Verify ohlcv/sentiment TimescaleDB compression is configured (docs/superpowers/plans/2026-09-18-ohlcv-sentiment-compression.md)."""
from sqlalchemy import text


def test_ohlcv_and_sentiment_have_compression_policy(db_ok):
    from app.core.database import sync_engine

    with sync_engine.connect() as conn:
        settings_rows = conn.execute(text("""
            SELECT hypertable_name, segmentby, orderby
            FROM timescaledb_information.compression_settings
            WHERE hypertable_name IN ('ohlcv', 'sentiment')
        """)).fetchall()
        by_table = {row.hypertable_name: row for row in settings_rows}

        assert "ohlcv" in by_table, "ohlcv has no compression settings"
        assert "symbol" in by_table["ohlcv"].segmentby
        assert "timeframe" in by_table["ohlcv"].segmentby
        assert "time DESC" in by_table["ohlcv"].orderby

        assert "sentiment" in by_table, "sentiment has no compression settings"
        assert "symbol" in by_table["sentiment"].segmentby
        assert "source" in by_table["sentiment"].segmentby
        assert "time DESC" in by_table["sentiment"].orderby

        job_rows = conn.execute(text("""
            SELECT hypertable_name, config
            FROM timescaledb_information.jobs
            WHERE proc_name = 'policy_compression'
              AND hypertable_name IN ('ohlcv', 'sentiment')
        """)).fetchall()
        job_tables = {row.hypertable_name for row in job_rows}
        assert job_tables == {"ohlcv", "sentiment"}, (
            f"expected compression jobs on both hypertables, found: {job_tables}"
        )


def test_compression_actually_compresses_old_chunks(db_ok):
    """Forces one compression job to run now (instead of waiting for
    Timescale's scheduler) against chunks that are already >30 days old in
    the dev DB, and confirms data is still fully readable afterward."""
    from app.core.database import sync_engine

    with sync_engine.connect() as conn:
        job_id = conn.execute(text("""
            SELECT job_id FROM timescaledb_information.jobs
            WHERE proc_name = 'policy_compression' AND hypertable_name = 'ohlcv'
        """)).scalar()
        assert job_id is not None, "no compression job registered for ohlcv"

        conn.execute(text("CALL run_job(:job_id)"), {"job_id": job_id})
        conn.commit()

        compressed = conn.execute(text("""
            SELECT count(*) FROM timescaledb_information.chunks
            WHERE hypertable_name = 'ohlcv' AND is_compressed
        """)).scalar()
        assert compressed > 0, "expected at least one compressed ohlcv chunk after running the job"

        readable = conn.execute(text("""
            SELECT count(*) FROM ohlcv WHERE time < now() - interval '30 days'
        """)).scalar()
        assert readable > 0, "old ohlcv rows should still be transparently readable after compression"
```

- [ ] **Step 4: Run the test to verify it fails**

Run: `cd backend && pytest tests/test_ohlcv_sentiment_compression.py -v`
Expected: Both tests FAIL — `compression_settings` and `jobs` return no rows for `ohlcv`/`sentiment` yet (no `run_job` target either, since the second test's `job_id` assertion fails first).

- [ ] **Step 5: Write the migration**

In the file generated by Step 2:

```python
def upgrade() -> None:
    conn = op.get_bind()

    for table, segmentby in [("ohlcv", "symbol, timeframe"), ("sentiment", "symbol, source")]:
        try:
            conn.execute(sa.text("SAVEPOINT _ts_compress"))
            conn.execute(sa.text(f"""
                ALTER TABLE {table} SET (
                    timescaledb.compress,
                    timescaledb.compress_segmentby = '{segmentby}',
                    timescaledb.compress_orderby = 'time DESC'
                )
            """))
            conn.execute(sa.text(
                f"SELECT add_compression_policy('{table}', INTERVAL '30 days')"
            ))
            conn.execute(sa.text("RELEASE SAVEPOINT _ts_compress"))
        except Exception:
            conn.execute(sa.text("ROLLBACK TO SAVEPOINT _ts_compress"))
            conn.execute(sa.text("RELEASE SAVEPOINT _ts_compress"))


def downgrade() -> None:
    conn = op.get_bind()

    for table in ("ohlcv", "sentiment"):
        try:
            conn.execute(sa.text("SAVEPOINT _ts_compress"))
            conn.execute(sa.text(
                f"SELECT remove_compression_policy('{table}', if_exists => TRUE)"
            ))
            conn.execute(sa.text(f"ALTER TABLE {table} RESET (timescaledb.compress)"))
            conn.execute(sa.text("RELEASE SAVEPOINT _ts_compress"))
        except Exception:
            conn.execute(sa.text("ROLLBACK TO SAVEPOINT _ts_compress"))
            conn.execute(sa.text("RELEASE SAVEPOINT _ts_compress"))
```

(`sa` and `op` are already imported at the top of every generated migration file — match the exact import style already present in `ec1851ab291b_initial_schema.py`.)

- [ ] **Step 6: Apply the migration**

Run: `cd backend && alembic upgrade head`
Expected: No errors; ends on the new revision (`alembic current` shows it).

- [ ] **Step 7: Run the test to verify it passes**

Run: `cd backend && pytest tests/test_ohlcv_sentiment_compression.py -v`
Expected: Both tests PASS.

- [ ] **Step 8: Verify the downgrade path is clean**

Run:
```bash
cd backend
alembic downgrade -1
alembic upgrade head
pytest tests/test_ohlcv_sentiment_compression.py -v
```
Expected: Both commands succeed with no errors, and the test suite passes again after re-upgrading — confirms `downgrade()` doesn't leave orphaned policy/compression state that would break a re-`upgrade()`.

- [ ] **Step 9: Run the full backend test suite**

Run: `cd backend && pytest -q`
Expected: No new failures (in particular `backend/tests/test_backtest_data.py` and any ingest tests touching `ohlcv`/`sentiment`, since compression can change insert/query behavior on old chunks).

- [ ] **Step 10: Commit**

```bash
cd backend
git add alembic/versions/<new>_add_ohlcv_sentiment_compression.py tests/test_ohlcv_sentiment_compression.py
git commit -m "feat: compress ohlcv/sentiment chunks older than 30 days

Co-Authored-By: Claude Sonnet 5 <noreply@anthropic.com>"
```

---

## Verification (manual, post-merge sanity check)

These aren't covered by the automated test above but are worth a one-time manual look after this ships, since compression jobs are scheduled by Timescale (not immediately triggered outside of the test's explicit `run_job` call):

```sql
-- Confirm both jobs are scheduled and will run on their own going forward
SELECT hypertable_name, schedule_interval, next_start
FROM timescaledb_information.jobs
WHERE proc_name = 'policy_compression';

-- Spot-check storage savings after the real scheduled run has fired at least once
SELECT hypertable_name, pg_size_pretty(before_compression_total_bytes) AS before,
       pg_size_pretty(after_compression_total_bytes) AS after
FROM hypertable_compression_stats('ohlcv')
UNION ALL
SELECT 'sentiment', pg_size_pretty(before_compression_total_bytes), pg_size_pretty(after_compression_total_bytes)
FROM hypertable_compression_stats('sentiment');
```
