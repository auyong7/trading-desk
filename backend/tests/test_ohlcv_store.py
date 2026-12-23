from datetime import datetime, timezone

import pytest
from sqlalchemy import text

from ingest.ohlcv_store import upsert_bars


@pytest.fixture
def clean_ohlcv(db_ok):
    from app.core.database import sync_engine
    with sync_engine.begin() as conn:
        conn.execute(text("DELETE FROM ohlcv WHERE symbol = 'TSTX'"))
    yield
    with sync_engine.begin() as conn:
        conn.execute(text("DELETE FROM ohlcv WHERE symbol = 'TSTX'"))


def _bar(close: float) -> dict:
    return {
        "time": datetime(2026, 9, 15, 4, 0, tzinfo=timezone.utc),
        "symbol": "TSTX", "timeframe": "1d",
        "open": 100.0, "high": 101.0, "low": 99.0, "close": close,
        "volume": 1000, "vwap": 100.5,
    }


def _close(sync_engine) -> float:
    with sync_engine.connect() as conn:
        row = conn.execute(
            text("SELECT close FROM ohlcv WHERE symbol = 'TSTX' AND timeframe = '1d'")
        ).fetchone()
    return float(row[0])


async def test_upsert_bars_inserts_new_row(clean_ohlcv):
    from app.core.database import AsyncSessionLocal, sync_engine
    async with AsyncSessionLocal() as session:
        count = await upsert_bars([_bar(100.0)], session, source="polygon")
    assert count == 1
    assert _close(sync_engine) == 100.0


async def test_upsert_bars_overwrites_existing_row_on_conflict(clean_ohlcv):
    """The same-day Alpaca placeholder must be replaced by the next day's
    more-authoritative Polygon close for the same (time, symbol, timeframe)
    key, not silently skipped."""
    from app.core.database import AsyncSessionLocal, sync_engine

    async with AsyncSessionLocal() as session:
        await upsert_bars([_bar(100.0)], session, source="alpaca")  # same-day close
    async with AsyncSessionLocal() as session:
        await upsert_bars([_bar(101.23)], session, source="polygon")  # next-morning close

    assert _close(sync_engine) == 101.23


async def test_upsert_bars_polygon_wins_even_if_alpaca_writes_after_it(clean_ohlcv):
    """Alpaca's same-day placeholder is only ever supposed to be overwritten
    BY Polygon the next morning, never the other way around — guard against
    a delayed retry or manual re-run of the Alpaca path clobbering an
    already-backfilled Polygon row."""
    from app.core.database import AsyncSessionLocal, sync_engine

    async with AsyncSessionLocal() as session:
        await upsert_bars([_bar(101.23)], session, source="polygon")
    async with AsyncSessionLocal() as session:
        await upsert_bars([_bar(100.0)], session, source="alpaca")

    assert _close(sync_engine) == 101.23


async def test_upsert_bars_polygon_overwrites_polygon(clean_ohlcv):
    """The same-source case must still update normally (e.g. a Polygon
    re-backfill correcting an earlier value) — the conflict guard must not
    accidentally freeze a row once its source is 'polygon'."""
    from app.core.database import AsyncSessionLocal, sync_engine

    async with AsyncSessionLocal() as session:
        await upsert_bars([_bar(100.0)], session, source="polygon")
    async with AsyncSessionLocal() as session:
        await upsert_bars([_bar(101.23)], session, source="polygon")

    assert _close(sync_engine) == 101.23


async def test_upsert_bars_empty_list_is_a_noop(clean_ohlcv):
    from app.core.database import AsyncSessionLocal
    async with AsyncSessionLocal() as session:
        count = await upsert_bars([], session, source="polygon")
    assert count == 0
