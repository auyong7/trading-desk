"""/data endpoints: symbols."""
import logging
import re
from datetime import date
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.data import _backfill
from app.core.auth import get_current_user
from app.core.database import sync_engine
from ingest.universe import is_tradeable_symbol

router = APIRouter()
logger = logging.getLogger(__name__)


# Polygon's ticker name for common-stock listings carries a trailing share
# type (e.g. "Tesla, Inc. Common Stock", "Alphabet Inc. Class A Common
# Stock") that isn't part of the actual company name — keep it, but set it
# off in parentheses so it doesn't read as part of the name.
_NAME_TYPE_SUFFIX_RE = re.compile(r",?\s+((?:Class\s+[A-Za-z]\s+)?Common Stock)$", re.IGNORECASE)


def _clean_symbol_name(name: str | None) -> str | None:
    if name is None:
        return None
    return _NAME_TYPE_SUFFIX_RE.sub(lambda m: f" ({m.group(1)})", name).strip() or None


@router.get("/meta/{symbol}")
def get_symbol_meta(
    symbol: str,
    _user: Annotated[Optional[str], Depends(get_current_user)] = None,
):
    """
    Full symbol_metadata row for a symbol (name, sector, SIC code, listing
    exchange, last-updated timestamp). GET /data/meta/AAPL
    """
    sym = symbol.upper()
    sql = text("""
        SELECT name, sector, sic_code, exchange, updated_at
        FROM symbol_metadata WHERE symbol = :symbol
    """)
    with sync_engine.connect() as conn:
        row = conn.execute(sql, {"symbol": sym}).fetchone()

    # See ohlcv.get_ohlcv's identical comment: this must stay true for every
    # request made while a fetch is plausibly in flight, not just the one
    # that won the cooldown reservation and actually dispatched it. Unlike
    # OHLCV, this backfill is sourced from SEC EDGAR first, falling back to
    # FMP rather than Polygon (ingest/sectors.py), so it isn't gated on any
    # API key here — POLYGON_API_KEY plays no role in this endpoint at all.
    missing = row is None or row[0] is None
    backfilling = missing
    if backfilling and _backfill._try_reserve_symbol_meta_backfill(sym):
        from app.tasks.ingest_tasks import ondemand_symbol_meta_backfill
        _backfill._dispatch_ondemand_backfill(
            ondemand_symbol_meta_backfill, [sym], release_keys=[f"symbol_meta_backfill_tried:{sym}"])

    return {
        "symbol": sym,
        "name": _clean_symbol_name(row[0]) if row else None,
        "sector": row[1] if row else None,
        "sic_code": row[2] if row else None,
        "exchange": row[3] if row else None,
        "updated_at": row[4].isoformat() if row and row[4] else None,
        "backfilling": backfilling,
    }


@router.get("/meta-batch")
def get_symbol_meta_batch(
    symbols: str = Query(..., description="Comma-separated ticker symbols"),
    _user: Annotated[Optional[str], Depends(get_current_user)] = None,
):
    """
    Company names for many symbols in one query — e.g. the Reddit Hot Picks
    heatmap labels dozens of boxes at once. Names already in symbol_metadata
    are returned immediately; symbols with none on file are backfilled in
    the background (same cooldown-gated on-demand path as GET
    /data/meta/{symbol}, batched into one job here) and just omitted from
    this response — many of ApeWisdom's ranked "tickers" are meme-slang, not
    real symbols, so those stay permanently un-backfillable and harmlessly
    absent. GET /data/meta-batch?symbols=AAPL,TSLA,GME
    """
    from ingest.sectors import get_names

    syms = [s.strip().upper() for s in symbols.split(",") if s.strip()][:100]
    with sync_engine.connect() as conn:
        names = get_names(conn, syms)

    to_backfill = [s for s in syms if s not in names and _backfill._try_reserve_symbol_meta_backfill(s)]
    if to_backfill:
        from app.tasks.ingest_tasks import ondemand_symbol_meta_backfill
        _backfill._dispatch_ondemand_backfill(
            ondemand_symbol_meta_backfill, to_backfill,
            release_keys=[f"symbol_meta_backfill_tried:{s}" for s in to_backfill])

    return {"names": {sym: _clean_symbol_name(name) for sym, name in names.items()}}


@router.get("/change-batch")
def get_change_batch(
    symbols: str = Query(..., description="Comma-separated ticker symbols"),
    _user: Annotated[Optional[str], Depends(get_current_user)] = None,
):
    """
    Latest daily close and day-over-day % change for many symbols in one
    query — e.g. to color the Reddit Hot Picks heatmap green/red like a
    normal ticker. Reads whatever daily OHLCV is already on file; unlike
    /data/meta-batch this never triggers an on-demand backfill (most
    heatmap symbols are actively-traded names the scheduled ingest already
    covers, and many of ApeWisdom's ranked "tickers" are meme-slang, not
    real symbols), so a symbol with fewer than two daily bars on file is
    just omitted. GET /data/change-batch?symbols=AAPL,TSLA,GME
    """
    syms = [s.strip().upper() for s in symbols.split(",") if s.strip()][:100]
    if not syms:
        return {"changes": {}}

    sql = text("""
        SELECT symbol, time, close FROM (
            SELECT symbol, time, close,
                   ROW_NUMBER() OVER (PARTITION BY symbol ORDER BY time DESC) AS rn
            FROM ohlcv
            WHERE symbol = ANY(:syms) AND timeframe = '1d'
        ) ranked
        WHERE rn <= 2
    """)
    with sync_engine.connect() as conn:
        rows = conn.execute(sql, {"syms": syms}).fetchall()

    by_symbol: dict[str, list] = {}
    for symbol, bar_time, close in rows:
        by_symbol.setdefault(symbol, []).append((bar_time, close))

    changes = {}
    for symbol, bars in by_symbol.items():
        bars.sort(key=lambda b: b[0], reverse=True)
        if len(bars) < 2:
            continue
        latest_close, prev_close = bars[0][1], bars[1][1]
        if latest_close is None or prev_close is None or prev_close == 0:
            continue
        changes[symbol] = {
            "close": float(latest_close),
            "change_pct": float((latest_close - prev_close) / prev_close * 100),
        }

    return {"changes": changes}


@router.get("/symbol-exists/{symbol}")
def check_symbol_exists(symbol: str, _user: Annotated[Optional[str], Depends(get_current_user)] = None):
    """
    Fast, Polygon-free check for whether a symbol is a real tradeable
    ticker, backed by the nightly-synced universe_events table rather than
    a live provider call — so it answers instantly even for a symbol
    nothing has backfilled yet. Used by the search box and Easy Mode's
    ticker input instead of waiting on the OHLCV/meta on-demand backfill.
    GET /data/symbol-exists/AAPL
    """
    sym = symbol.upper()
    with Session(sync_engine) as session:
        exists = is_tradeable_symbol(sym, date.today(), session)
    return {"symbol": sym, "exists": exists}
