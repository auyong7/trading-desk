"""/data endpoints: ohlcv."""
import logging
from datetime import date, datetime, timedelta
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text

from app.api.data import _backfill
from app.core.auth import get_current_user
from app.core.database import sync_engine
from app.schemas.data import (
    OhlcvRefresh,
)

router = APIRouter()
logger = logging.getLogger(__name__)


_VALID_TIMEFRAMES = {"1m", "5m", "1h", "1d"}


# ─── OHLCV ───────────────────────────────────────────────────────────────────

@router.get("/ohlcv")
def get_ohlcv(
    symbol: str,
    timeframe: str = "1d",
    from_date: date | None = Query(default=None, alias="from"),
    to_date: date | None = Query(default=None, alias="to"),
    limit: int = Query(default=500, le=5000),
    _user: Annotated[Optional[str], Depends(get_current_user)] = None,
):
    """
    Return OHLCV candles for a symbol.
    GET /data/ohlcv?symbol=AAPL&timeframe=1d&from=2024-01-01&to=2024-06-01
    """
    if timeframe not in _VALID_TIMEFRAMES:
        raise HTTPException(status_code=400, detail=f"timeframe must be one of {_VALID_TIMEFRAMES}")

    filters = ["symbol = :symbol", "timeframe = :tf"]
    params: dict = {"symbol": symbol.upper(), "tf": timeframe, "limit": limit}

    if from_date:
        filters.append("time >= :from_date")
        params["from_date"] = from_date.isoformat()
    if to_date:
        filters.append("time <= :to_date")
        params["to_date"] = to_date.isoformat()

    where = " AND ".join(filters)
    sql = text(f"""
        SELECT * FROM (
            SELECT time, open, high, low, close, volume, vwap, ingested_at
            FROM ohlcv
            WHERE {where}
            ORDER BY time DESC
            LIMIT :limit
        ) recent
        ORDER BY time ASC
    """)

    with sync_engine.connect() as conn:
        rows = conn.execute(sql, params).fetchall()

    covered = len(rows) >= _backfill._MIN_ROWS_BEFORE_ON_DEMAND_BACKFILL
    if not covered and limit < _backfill._MIN_ROWS_BEFORE_ON_DEMAND_BACKFILL:
        # `rows` was capped at the caller's own `limit` (e.g. the frontend's
        # ticker-exists check asks for limit=1), so it can't tell "no
        # history" from "plenty of history, only 1 row requested" — check
        # true coverage instead of trusting the already-limited result set.
        coverage_sql = text(f"SELECT 1 FROM ohlcv WHERE {where} LIMIT :min_rows")
        with sync_engine.connect() as conn:
            coverage_rows = conn.execute(
                coverage_sql, {**params, "min_rows": _backfill._MIN_ROWS_BEFORE_ON_DEMAND_BACKFILL},
            ).fetchall()
        covered = len(coverage_rows) >= _backfill._MIN_ROWS_BEFORE_ON_DEMAND_BACKFILL

    # Row count alone doesn't catch a symbol whose scheduled ingestion has
    # silently stalled after building up plenty of history (e.g. it fell out
    # of scheduled_ohlcv_ingest's rate-limited top-500-stalest-first cut for
    # a while) — `covered` was already true, so the stale tail would never
    # self-heal. Treat a daily bar more than a day older than the last
    # completed trading day as stale too, so a symbol actually being viewed
    # (e.g. an Overview widget) gets refreshed instead of sitting behind.
    if covered and timeframe == "1d" and rows:
        latest = rows[-1][0]
        latest_date = latest.date() if isinstance(latest, datetime) else latest
        if latest_date < _backfill._last_completed_trading_day(_backfill._eastern_today()) - timedelta(days=1):
            covered = False

    # `backfilling` tells the client whether to keep polling — that must stay
    # true for every request made while a fetch is plausibly in flight, not
    # just the one request that happened to win the cooldown reservation and
    # actually dispatch it (_backfill._try_reserve_ohlcv_backfill returns False for
    # every other concurrent/subsequent request in that same window).
    backfilling = not covered and _backfill._polygon_ondemand_available()
    if backfilling and _backfill._try_reserve_ohlcv_backfill(symbol.upper(), timeframe):
        from app.tasks.ingest_tasks import ondemand_ohlcv_backfill
        backfill_to = _backfill._last_completed_trading_day(_backfill._eastern_today())
        backfill_from = backfill_to - timedelta(days=_backfill._ON_DEMAND_LOOKBACK_DAYS[timeframe])
        _backfill._dispatch_ondemand_backfill(
            ondemand_ohlcv_backfill, symbol.upper(), timeframe,
            backfill_from.isoformat(), backfill_to.isoformat(),
            release_keys=[f"ohlcv_backfill_tried:{symbol.upper()}:{timeframe}"])

    return {
        "symbol": symbol.upper(),
        "timeframe": timeframe,
        "count": len(rows),
        "backfilling": backfilling,
        "candles": [
            {
                "time": r[0].isoformat() if isinstance(r[0], datetime) else str(r[0]),
                "open": float(r[1]) if r[1] is not None else None,
                "high": float(r[2]) if r[2] is not None else None,
                "low": float(r[3]) if r[3] is not None else None,
                "close": float(r[4]) if r[4] is not None else None,
                "volume": r[5],
                "vwap": float(r[6]) if r[6] is not None else None,
                "ingested_at": r[7].isoformat() if isinstance(r[7], datetime) else str(r[7]),
            }
            for r in rows
        ],
    }


@router.post("/ohlcv/refresh")
async def refresh_ohlcv(body: OhlcvRefresh,
                         _user: Annotated[Optional[str], Depends(get_current_user)] = None):
    """
    User-triggered immediate backfill for one symbol, bypassing the 1-hour
    cooldown that guards the passive on-demand backfill above — for someone
    looking at a stale/sparse chart right now rather than waiting on it to
    self-heal on a later page view.
    POST /data/ohlcv/refresh {"symbol": "NVDA", "timeframe": "1d"}
    """
    timeframe = body.timeframe
    if timeframe not in _VALID_TIMEFRAMES:
        raise HTTPException(status_code=400, detail=f"timeframe must be one of {_VALID_TIMEFRAMES}")
    if not _backfill._polygon_ondemand_available():
        raise HTTPException(status_code=503, detail="Polygon API key not configured")

    from app.core.database import FastAPISessionLocal
    from ingest.polygon_rest import backfill_symbol

    symbol = body.symbol.upper()
    to_date = _backfill._last_completed_trading_day(_backfill._eastern_today())
    from_date = to_date - timedelta(days=_backfill._ON_DEMAND_LOOKBACK_DAYS[timeframe])
    async with FastAPISessionLocal() as session:
        try:
            inserted = await backfill_symbol(symbol, timeframe, from_date, to_date, session, ondemand=True)
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Backfill failed: {exc}") from exc
    return {"symbol": symbol, "timeframe": timeframe, "inserted": inserted}
