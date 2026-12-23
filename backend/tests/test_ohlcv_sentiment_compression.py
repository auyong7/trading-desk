"""Verify ohlcv/sentiment TimescaleDB compression is configured (docs/superpowers/plans/2026-09-18-ohlcv-sentiment-compression.md)."""
import pytest
from sqlalchemy import text

_OLD_CHUNK_SYMBOL = "CIOLDCHNK"


@pytest.fixture
def seed_old_ohlcv_chunk(db_ok):
    """Insert a row 45 days old so at least one ohlcv chunk is past the
    30-day compression threshold — a fresh CI database otherwise has no
    naturally-old data and test_compression_actually_compresses_old_chunks
    just skips instead of exercising the compression job."""
    from app.core.database import sync_engine

    with sync_engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO ohlcv (time, symbol, timeframe, open, high, low, close, volume, vwap)
            VALUES (now() - interval '45 days', :symbol, '1d', 100, 101, 99, 100.5, 1000, 100.2)
            ON CONFLICT (time, symbol, timeframe) DO NOTHING
        """), {"symbol": _OLD_CHUNK_SYMBOL})
    yield
    with sync_engine.begin() as conn:
        conn.execute(text("DELETE FROM ohlcv WHERE symbol = :symbol"), {"symbol": _OLD_CHUNK_SYMBOL})


def test_ohlcv_and_sentiment_have_compression_policy(db_ok):
    from app.core.database import sync_engine

    with sync_engine.connect() as conn:
        # Check compression settings for each table (one row per column)
        settings_rows = conn.execute(text("""
            SELECT hypertable_name, attname, segmentby_column_index, orderby_column_index, orderby_asc
            FROM timescaledb_information.compression_settings
            WHERE hypertable_name IN ('ohlcv', 'sentiment')
        """)).fetchall()

        # Organize by table name
        by_table = {}
        for row in settings_rows:
            if row.hypertable_name not in by_table:
                by_table[row.hypertable_name] = {"segment_cols": set(), "orderby_cols": {}}
            if row.segmentby_column_index is not None:
                by_table[row.hypertable_name]["segment_cols"].add(row.attname)
            if row.orderby_column_index is not None:
                by_table[row.hypertable_name]["orderby_cols"][row.attname] = row.orderby_asc

        assert "ohlcv" in by_table, "ohlcv has no compression settings"
        assert "symbol" in by_table["ohlcv"]["segment_cols"]
        assert "timeframe" in by_table["ohlcv"]["segment_cols"]
        assert "time" in by_table["ohlcv"]["orderby_cols"], "time not in ohlcv orderby columns"
        assert by_table["ohlcv"]["orderby_cols"]["time"] is False, "ohlcv orderby time should be DESC (orderby_asc=False)"

        assert "sentiment" in by_table, "sentiment has no compression settings"
        assert "symbol" in by_table["sentiment"]["segment_cols"]
        assert "source" in by_table["sentiment"]["segment_cols"]
        assert "time" in by_table["sentiment"]["orderby_cols"], "time not in sentiment orderby columns"
        assert by_table["sentiment"]["orderby_cols"]["time"] is False, "sentiment orderby time should be DESC (orderby_asc=False)"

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

        by_job = {row.hypertable_name: row.config for row in job_rows}
        assert by_job["ohlcv"]["compress_after"] == "30 days"
        assert by_job["sentiment"]["compress_after"] == "30 days"


def test_compression_actually_compresses_old_chunks(db_ok, seed_old_ohlcv_chunk):
    """Forces one compression job to run now (instead of waiting for
    Timescale's scheduler) against chunks that are already >30 days old
    (seeded by seed_old_ohlcv_chunk on a fresh CI database), and confirms
    data is still fully readable afterward."""
    from app.core.database import sync_engine

    # policy_compression_execute() COMMITs internally, which errors as
    # "invalid transaction termination" inside SQLAlchemy's default
    # transaction wrapping — this connection must run autocommitted.
    with sync_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        job_id = conn.execute(text("""
            SELECT job_id FROM timescaledb_information.jobs
            WHERE proc_name = 'policy_compression' AND hypertable_name = 'ohlcv'
        """)).scalar()
        assert job_id is not None, "no compression job registered for ohlcv"

        old_chunks = conn.execute(text("""
            SELECT count(*) FROM timescaledb_information.chunks
            WHERE hypertable_name = 'ohlcv' AND range_end < now() - interval '30 days'
        """)).scalar()
        assert old_chunks, "seed_old_ohlcv_chunk should have produced a chunk older than 30 days"

        conn.execute(text("CALL run_job(:job_id)"), {"job_id": job_id})

        compressed = conn.execute(text("""
            SELECT count(*) FROM timescaledb_information.chunks
            WHERE hypertable_name = 'ohlcv' AND is_compressed
        """)).scalar()
        assert compressed > 0, "expected at least one compressed ohlcv chunk after running the job"

        readable = conn.execute(text("""
            SELECT count(*) FROM ohlcv WHERE time < now() - interval '30 days'
        """)).scalar()
        assert readable > 0, "old ohlcv rows should still be transparently readable after compression"
