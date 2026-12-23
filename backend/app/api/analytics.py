"""
Trade journal & performance analytics API (master plan §11). JWT-protected.

Prefix is /analytics (NOT /journal) so the SPA's /journal route is never
swallowed by the reverse proxy. Trades come from the auto-journal builder
over the Phase 5 orders audit trail; the weekly digest reuses the Phase 3
AI stack.
"""
import json
from datetime import datetime, timezone
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import text

from ai.base import AI_API_ERRORS, AI_AUTH_ERRORS, ai_enabled, ai_error_detail, get_analyst
from app.core.auth import get_current_user
from app.core.database import sync_engine
from app.core.redis_client import redis_client
from app.core.system_settings import get_effective_bool
from app.schemas.analytics import (
    PostMortemRequest,
)
from backtest.data import risk_free_pct
from journal import analytics as journal_analytics
from journal import wash_sale as journal_wash
from journal.builder import sync_trades
from journal.repository import _TRADE_COLS, DIGEST_KEY, DIGEST_TTL, _row_to_trade, load_trades

router = APIRouter(prefix="/analytics", tags=["analytics"])


def _ai_call(method: str, *args, user_email: str | None = None, **kwargs):
    """Run an analyst method, mapping AI-layer failures to clean HTTP errors."""
    from app.api.ai import enforce_ai_rate_limit
    assert user_email is not None  # get_current_user always returns a str
    enforce_ai_rate_limit(user_email)
    if not ai_enabled():
        raise HTTPException(status_code=503,
                            detail="AI layer disabled: ANTHROPIC_API_KEY not configured")
    try:
        return getattr(get_analyst(user_email=user_email, source="http"), method)(*args, **kwargs)
    except AI_AUTH_ERRORS:
        raise HTTPException(status_code=503,
                            detail="Anthropic authentication failed: check ANTHROPIC_API_KEY")
    except AI_API_ERRORS as exc:
        raise HTTPException(status_code=502, detail=f"Claude API error: {ai_error_detail(exc)}")


@router.post("/sync")
def sync(_user: Annotated[Optional[str], Depends(get_current_user)] = None):
    """FIFO-pair filled orders into journal trades. Idempotent. POST /analytics/sync"""
    with sync_engine.begin() as conn:
        created = sync_trades(conn)
        total = conn.execute(text("SELECT COUNT(*) FROM trades WHERE superseded_at IS NULL")).scalar()
    return {"created": created, "total_trades": int(total or 0)}


@router.get("/trades")
def list_trades(
    symbol: str | None = Query(default=None, max_length=10),
    strategy: str | None = Query(default=None, max_length=64),
    limit: int = Query(default=200, ge=1, le=1000),
    _user: Annotated[Optional[str], Depends(get_current_user)] = None,
):
    trades = load_trades(symbol, strategy, limit)
    return {"count": len(trades), "trades": trades}


@router.get("/summary")
def summary(
    dimension: str | None = Query(default=None),
    _user: Annotated[Optional[str], Depends(get_current_user)] = None,
):
    """
    Overall stats, plus per-bucket stats for one dimension (or all when
    unspecified). GET /analytics/summary?dimension=strategy
    """
    trades = load_trades()
    result = {"overall": journal_analytics.overall_stats(trades)}
    try:
        if dimension:
            result["slices"] = {dimension: journal_analytics.slice_pnl(trades, dimension)}
        else:
            result["slices"] = {d: journal_analytics.slice_pnl(trades, d)
                                for d in journal_analytics.DIMENSIONS}
    except KeyError as exc:
        raise HTTPException(status_code=400, detail=str(exc.args[0]))
    return result


@router.get("/performance")
def performance(_user: Annotated[Optional[str], Depends(get_current_user)] = None):
    """Rolling Sharpe/Sortino/Calmar + alpha/beta vs SPY from equity snapshots."""
    with sync_engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT time, equity, spy_close FROM equity_snapshots "
            "WHERE paper = :paper ORDER BY time ASC"
        ), {"paper": get_effective_bool("ALPACA_PAPER")}).fetchall()
    points = [{"time": r[0], "equity": float(r[1]) if r[1] is not None else None,
               "spy_close": float(r[2]) if r[2] is not None else None} for r in rows]
    rate = risk_free_pct(rows[0][0].date(), rows[-1][0].date()) if rows else 0.0
    return journal_analytics.rolling_performance(points, risk_free_pct=rate)


@router.get("/edge-report")
def edge_report(_user: Annotated[Optional[str], Depends(get_current_user)] = None):
    """§11.4 statistical edge/leak cohorts across all journal dimensions."""
    return journal_analytics.edge_report(load_trades())


@router.get("/ai-strike-rate")
def ai_strike_rate(_user: Annotated[Optional[str], Depends(get_current_user)] = None):
    """
    Outcome accuracy of AI-generated trade setups: win rate / avg P&L for
    closed trades whose entry order carries a `setup_id` (auto-executed via
    execute_ai_setups), against the same stats for every other closed trade
    as a baseline. GET /analytics/ai-strike-rate
    """
    trades = load_trades()
    ai_trades = [t for t in trades if t.get("setup_id")]
    other_trades = [t for t in trades if not t.get("setup_id")]
    return {
        "ai_setups": journal_analytics.overall_stats(ai_trades),
        "baseline": journal_analytics.overall_stats(other_trades),
    }


@router.get("/wash-sales")
def wash_sales(
    year: int | None = Query(default=None, ge=2000, le=2100),
    _user: Annotated[Optional[str], Depends(get_current_user)] = None,
):
    """Wash-sale violations; with ?year= also the year-end tax report.
    Covers the current mode (paper or live) only."""
    trades = load_trades(paper=get_effective_bool("ALPACA_PAPER"))
    if year is None:
        return {"violations": journal_wash.detect_wash_sales(trades)}
    return journal_wash.year_end_report(trades, year)


@router.get("/tax-export")
def tax_export(
    year: int = Query(ge=2000, le=2100),
    _user: Annotated[Optional[str], Depends(get_current_user)] = None,
):
    """Form 8949-shaped CSV for the year's closed trades in the current mode
    (downloads as a file). An estimate, not for filing."""
    csv_text = journal_wash.form_8949_csv(
        load_trades(paper=get_effective_bool("ALPACA_PAPER")), year)
    return Response(
        content=csv_text, media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="form8949_{year}_not_for_filing.csv"'})


@router.post("/trades/{trade_id}/post-mortem")
def post_mortem(trade_id: int, req: PostMortemRequest,
                _user: Annotated[Optional[str], Depends(get_current_user)] = None):
    """AI post-mortem for one closed trade; persisted on the journal row."""
    with sync_engine.connect() as conn:
        row = conn.execute(text(
            f"SELECT {_TRADE_COLS} FROM trades WHERE id = :id"),
            {"id": trade_id}).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"Trade {trade_id} not found")
    trade = _row_to_trade(row)
    trade.pop("post_mortem", None)
    review = _ai_call("trade_post_mortem", trade, req.notes, user_email=_user)
    with sync_engine.begin() as conn:
        conn.execute(text("UPDATE trades SET post_mortem = :pm WHERE id = :id"),
                     {"pm": review, "id": trade_id})
    return {"trade_id": trade_id, "post_mortem": review}


@router.get("/digest")
def digest(
    refresh: bool = Query(default=False),
    _user: Annotated[Optional[str], Depends(get_current_user)] = None,
):
    """
    Weekly AI performance digest. Served from the weekly (Monday 06:00 ET) task's cache;
    ?refresh=true regenerates on demand.
    """
    if not refresh:
        cached = redis_client.get(DIGEST_KEY)
        if cached:
            return {"cached": True, **json.loads(cached)}
        return {"cached": False, "digest": None}
    trades = load_trades()
    if not trades:
        return {"cached": False, "digest": None,
                "detail": "No journaled trades yet — run /analytics/sync first"}
    stats = journal_analytics.overall_stats(trades)
    slices = {d: journal_analytics.slice_pnl(trades, d)
              for d in journal_analytics.DIMENSIONS}
    findings = journal_analytics.edge_report(trades)["findings"]
    text_out = _ai_call("weekly_digest", stats, slices, findings, user_email=_user)
    payload = {"digest": text_out, "stats": stats,
               "generated_at": datetime.now(timezone.utc).isoformat()}
    redis_client.setex(DIGEST_KEY, DIGEST_TTL, json.dumps(payload))
    return {"cached": False, **payload}
