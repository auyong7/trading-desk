"""/data endpoints: fundamentals."""
import logging
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text

from app.api.data import _backfill
from app.core.auth import get_current_user
from app.core.database import sync_engine

router = APIRouter()
logger = logging.getLogger(__name__)


@router.get("/fundamentals/{symbol}")
async def get_fundamentals(
    symbol: str,
    limit: int = Query(default=8, le=40),
    _user: Annotated[Optional[str], Depends(get_current_user)] = None,
):
    """
    Return fundamental records for a symbol (earnings, margins, ratios).
    GET /data/fundamentals/AAPL
    """
    symbol = symbol.upper()
    sql = text("""
        SELECT report_date, period, revenue, net_income, eps, eps_estimate,
               eps_beat_pct, gross_margin, operating_margin, debt_to_equity,
               pe_ratio, ev_ebitda, free_cash_flow
        FROM fundamentals
        WHERE symbol = :symbol
        ORDER BY report_date DESC
        LIMIT :limit
    """)
    with sync_engine.connect() as conn:
        rows = conn.execute(sql, {"symbol": symbol, "limit": limit}).fetchall()

    # Mirrors ohlcv.get_ohlcv: return whatever's in the DB right now (even if
    # that's nothing) and let the client poll for the real data once the
    # background backfill lands, instead of blocking this request on a live
    # SEC EDGAR fetch.
    backfilling = not rows
    if backfilling and _backfill._try_reserve_fundamentals_backfill(symbol):
        from app.tasks.ingest_tasks import ondemand_fundamentals_backfill
        _backfill._dispatch_ondemand_backfill(
            ondemand_fundamentals_backfill, symbol, release_keys=[f"fundamentals_backfill_tried:{symbol}"])

    cols = ["report_date", "period", "revenue", "net_income", "eps", "eps_estimate",
            "eps_beat_pct", "gross_margin", "operating_margin", "debt_to_equity",
            "pe_ratio", "ev_ebitda", "free_cash_flow"]
    records = [
        {k: (float(v) if hasattr(v, "__float__") and not isinstance(v, (int, type(None))) else v)
         for k, v in zip(cols, row)}
        for row in rows
    ]

    # EDGAR never populates pe_ratio/ev_ebitda/eps_beat_pct (no live price or
    # consensus-estimate data) — merge in today's FMP-cached values on the
    # most recent record wherever EDGAR left them NULL.
    if records:
        await _backfill._backfill_missing_fmp_ratios(symbol)
        fmp_row = _backfill._fmp_ratios_today(symbol)
        if fmp_row:
            latest = records[0]
            for k, v in fmp_row.items():
                if latest.get(k) is None and v is not None:
                    latest[k] = float(v) if hasattr(v, "__float__") else v

    return {
        "symbol": symbol,
        "count": len(records),
        "backfilling": backfilling,
        "records": records,
    }
