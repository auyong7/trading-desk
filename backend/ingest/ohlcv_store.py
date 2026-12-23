"""Shared OHLCV upsert helper. Used by both the Polygon backfill path and
the Alpaca same-day-close fallback (ingest.alpaca_rest), so a later, more
authoritative refetch of the same (time, symbol, timeframe) row — e.g.
Polygon's official consolidated close arriving the morning after Alpaca's
same-day IEX-based placeholder — overwrites it instead of silently
no-opping. The `where` clause below is what actually enforces that
direction: without it this is plain last-write-wins, and a delayed retry
or manual re-run of the Alpaca path could silently clobber an
already-backfilled Polygon row."""
from datetime import datetime, timedelta
from datetime import time as dt_time

from sqlalchemy import func, or_, text
from sqlalchemy.dialects.postgresql import insert


async def upsert_bars(bars: list[dict], session, source: str) -> int:
    if not bars:
        return 0
    from app.models.market import OHLCV

    bars = [{**bar, "source": source} for bar in bars]
    stmt = insert(OHLCV).values(bars)
    stmt = stmt.on_conflict_do_update(
        index_elements=["time", "symbol", "timeframe"],
        set_={
            "open": stmt.excluded.open,
            "high": stmt.excluded.high,
            "low": stmt.excluded.low,
            "close": stmt.excluded.close,
            "volume": stmt.excluded.volume,
            "vwap": stmt.excluded.vwap,
            "source": stmt.excluded.source,
            "ingested_at": func.now(),
        },
        # Polygon always wins; Alpaca only wins against a non-Polygon (or
        # legacy/NULL-coalesced) existing row.
        where=or_(
            stmt.excluded.source == "polygon",
            func.coalesce(OHLCV.source, "") != "polygon",
        ),
    )
    await session.execute(stmt)
    await session.commit()
    return len(bars)


def watchlist_symbols_missing_5m(now_et: datetime) -> list[str]:
    """Watchlist symbols with no 5m bar from the last completed session.

    scheduled_ohlcv_ingest fetches that session, watchlist first, from 09:00
    ET, so nothing is reported before 13:00. Today's bars are never expected:
    the Polygon plan is end-of-day only."""
    from app.core.database import sync_engine
    from app.core.market_calendar import last_completed_trading_day
    from app.core.watchlist_priority import get_priority_symbols

    if now_et.time() < dt_time(13, 0):
        return []
    symbols = get_priority_symbols()
    if not symbols:
        return []
    start = datetime.combine(last_completed_trading_day(now_et.date()), dt_time.min, now_et.tzinfo)
    with sync_engine.connect() as conn:
        present = conn.execute(text("""
            SELECT DISTINCT symbol FROM ohlcv
            WHERE timeframe = '5m' AND symbol = ANY(:symbols)
              AND time >= :start AND time < :end
        """), {"symbols": list(symbols), "start": start, "end": start + timedelta(days=1)}).scalars()
        return sorted(symbols - set(present))
