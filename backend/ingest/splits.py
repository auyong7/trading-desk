"""
Stock split events from Polygon /v3/reference/splits → stock_splits table.

refresh_traded_splits covers symbols the platform has traded, so the journal
(journal/builder.py) can restate pre-split lots when pairing them against
post-split sells. discover_splits and restate_split_history cover every symbol
with stored bars: bars are split-adjusted as of the day they were fetched, so
a later split leaves a false price cliff until the history is fetched again.
"""
import logging
import math
from datetime import date, timedelta

import httpx
from sqlalchemy import text

from app.core.alerting import send_alert
from app.core.market_calendar import last_completed_trading_day
from ingest.polygon_keys import acquire_polygon_key
from ingest.polygon_rest import fetch_ohlcv

logger = logging.getLogger(__name__)

DISCOVERY_LOOKBACK_DAYS = 14
MAX_RESTATED_PER_RUN = 40   # each symbol costs one or more rate-limited calls
# Days per request: Polygon builds intraday bars from at most 50,000 minute bars.
_CHUNK_DAYS = {"1d": 3650}
_INTRADAY_CHUNK_DAYS = 60
_UPSERT_ROWS = 2000         # asyncpg allows 32,767 parameters per statement
_MIN_GAP_LOG = 0.4          # smaller splits look like ordinary daily moves


async def fetch_splits(symbol: str, client: httpx.AsyncClient) -> list[dict]:
    api_key = await acquire_polygon_key()
    resp = await client.get("https://api.polygon.io/v3/reference/splits",
                            params={"ticker": symbol, "limit": 1000},
                            headers={"Authorization": f"Bearer {api_key}"})
    resp.raise_for_status()
    return resp.json().get("results") or []


async def refresh_traded_splits(engine, extra_symbols=()) -> int:
    """Upsert split events for every symbol with a filled order, plus
    `extra_symbols` (e.g. currently held positions). Returns rows written."""
    with engine.connect() as conn:
        traded = {r[0] for r in conn.execute(text(
            "SELECT DISTINCT symbol FROM orders WHERE status = 'filled'")).fetchall()}
    symbols = sorted(traded | set(extra_symbols))
    rows = []
    async with httpx.AsyncClient(timeout=30) as client:
        for symbol in symbols:
            for s in await fetch_splits(symbol, client):
                rows.append({"symbol": symbol,
                             "execution_date": date.fromisoformat(s["execution_date"]),
                             "split_from": s["split_from"], "split_to": s["split_to"]})
    if rows:
        with engine.begin() as conn:
            conn.execute(text("""
                INSERT INTO stock_splits (symbol, execution_date, split_from, split_to)
                VALUES (:symbol, :execution_date, :split_from, :split_to)
                ON CONFLICT (symbol, execution_date) DO UPDATE
                  SET split_from = EXCLUDED.split_from, split_to = EXCLUDED.split_to
            """), rows)
    return len(rows)


async def discover_splits(engine, today: date) -> int:
    """Record recent splits of every symbol with stored bars. The first run
    looks back to the oldest stored bar. Returns rows written."""
    with engine.connect() as conn:
        stored = set(conn.execute(text("SELECT DISTINCT symbol FROM ohlcv")).scalars())
        oldest = conn.execute(text("SELECT MIN(time) FROM ohlcv")).scalar()
        first_run = not conn.execute(text(
            "SELECT 1 FROM stock_splits WHERE ohlcv_restated_at IS NOT NULL LIMIT 1")).scalar()
    if not stored:
        return 0
    since = oldest.date() if first_run else today - timedelta(days=DISCOVERY_LOOKBACK_DAYS)
    url: str | None = "https://api.polygon.io/v3/reference/splits"
    params: dict[str, str | int] | None = {
        "execution_date.gte": since.isoformat(), "execution_date.lte": today.isoformat(),
        "limit": 1000}
    rows = []
    async with httpx.AsyncClient(timeout=30) as client:
        while url:
            api_key = await acquire_polygon_key()
            resp = await client.get(url, params=params,
                                    headers={"Authorization": f"Bearer {api_key}"})
            resp.raise_for_status()
            body = resp.json()
            rows += [{"symbol": s["ticker"], "execution_date": date.fromisoformat(s["execution_date"]),
                      "split_from": s["split_from"], "split_to": s["split_to"]}
                     for s in body.get("results") or [] if s["ticker"] in stored]
            url, params = body.get("next_url"), None  # next_url carries the query
    if rows:
        with engine.begin() as conn:
            conn.execute(text("""
                INSERT INTO stock_splits (symbol, execution_date, split_from, split_to)
                VALUES (:symbol, :execution_date, :split_from, :split_to)
                ON CONFLICT (symbol, execution_date) DO NOTHING
            """), rows)
    return len(rows)


async def _refetch(symbol: str, timeframe: str, start: date, end: date) -> None:
    from app.core.database import AsyncSessionLocal
    from ingest.ohlcv_store import upsert_bars
    step = timedelta(days=_CHUNK_DAYS.get(timeframe, _INTRADAY_CHUNK_DAYS))
    while start <= end:
        chunk_end = min(start + step - timedelta(days=1), end)
        bars = await fetch_ohlcv(symbol, timeframe, start, chunk_end)
        async with AsyncSessionLocal() as session:
            for i in range(0, len(bars), _UPSERT_ROWS):
                await upsert_bars(bars[i:i + _UPSERT_ROWS], session, source="polygon")
        start = chunk_end + timedelta(days=1)


def _split_sized_gaps(conn, symbol: str, ratios: list[float]) -> list[date]:
    """Days whose close differs from the previous one by about a split ratio."""
    sizes = [math.log(r) for r in ratios if abs(math.log(r)) >= _MIN_GAP_LOG]
    rows = conn.execute(text("""
        SELECT time, close::float FROM ohlcv
        WHERE symbol = :s AND timeframe = '1d' AND close > 0 ORDER BY time
    """), {"s": symbol}).fetchall()
    return [cur[0].date() for prev, cur in zip(rows, rows[1:])
            if any(abs(math.log(prev[1] / cur[1]) - size) < 0.1 for size in sizes)]


async def restate_split_history(engine, today: date) -> int:
    """Fetch all stored bars again for symbols that split since they were
    stored. Returns the number of symbols done. A split is marked done only
    once a session has completed on or after it, because before that the
    provider may not have adjusted its history yet."""
    last_day = last_completed_trading_day(today)
    with engine.connect() as conn:
        pending = conn.execute(text("""
            SELECT symbol, array_agg((split_to / split_from)::float), MAX(execution_date)
            FROM stock_splits s
            WHERE ohlcv_restated_at IS NULL AND execution_date <= :today
              AND EXISTS (SELECT 1 FROM ohlcv o
                          WHERE o.symbol = s.symbol AND o.time < s.execution_date)
            GROUP BY symbol ORDER BY MAX(execution_date) DESC LIMIT :max
        """), {"today": today, "max": MAX_RESTATED_PER_RUN}).fetchall()
    done = 0
    for symbol, ratios, latest in pending:
        try:
            with engine.connect() as conn:
                oldest = conn.execute(text("""
                    SELECT timeframe, MIN(time) FROM ohlcv WHERE symbol = :s GROUP BY timeframe
                """), {"s": symbol}).fetchall()
            for timeframe, start in oldest:
                await _refetch(symbol, timeframe, start.date(), last_day)
            if latest > last_day:
                continue
            with engine.begin() as conn:
                conn.execute(text("""
                    UPDATE stock_splits SET ohlcv_restated_at = NOW()
                    WHERE symbol = :s AND execution_date <= :last AND ohlcv_restated_at IS NULL
                """), {"s": symbol, "last": last_day})
                gaps = _split_sized_gaps(conn, symbol, ratios)
            if gaps:
                send_alert(f"{symbol}: stored prices still show a split-sized gap after the history "
                           f"was fetched again ({', '.join(map(str, gaps[:5]))}). Indicators and "
                           f"backtests on older bars are unreliable.", level="warning")
            done += 1
        except Exception as exc:
            logger.warning("Split restatement failed for %s: %s", symbol, exc)
    return done
