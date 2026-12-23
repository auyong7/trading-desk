"""
Risk management API: live risk snapshot, equity history (portfolio vs SPY),
portfolio Greeks, stress tests, and AI hedge recommendations.
All routes require JWT. Stress/hedge accept an optional positions list so
they work before broker credentials exist.
"""
import json
import logging
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text

from ai.base import AI_API_ERRORS, AI_AUTH_ERRORS, ai_enabled, ai_error_detail, get_analyst
from app.core.auth import get_current_user
from app.core.database import sync_engine
from app.core.redis_client import redis_client
from app.core.system_settings import get_effective_bool
from app.schemas.risk import (
    HedgeRequest,
    StressPosition,
    StressRequest,
)
from execution.broker import AlpacaBroker, broker_enabled
from risk import metrics as risk_metrics
from risk.monitor import (
    ON_DEMAND_STALE_AFTER,
    SNAPSHOT_KEY,
    THRESHOLDS,
    _returns_frame,
    catch_up_equity_snapshot,
    compute_risk_snapshot,
)
from risk.stress import SCENARIOS, position_betas, stress_test

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/risk", tags=["risk"])


def _resolve_positions(supplied: list[StressPosition] | None) -> list[dict]:
    if supplied:
        return [{"symbol": p.symbol.upper(), "market_value": p.market_value}
                for p in supplied]
    if not broker_enabled():
        raise HTTPException(
            status_code=503,
            detail="No positions supplied and the broker is not configured")
    positions = AlpacaBroker().get_positions()
    if not positions:
        raise HTTPException(status_code=404, detail="No open positions to analyze")
    return positions


@router.get("/metrics")
def get_metrics(_user: Annotated[Optional[str], Depends(get_current_user)] = None):
    """
    Live risk snapshot (§10.1). Served from the 60s monitor cache when fresh,
    computed on demand otherwise. GET /risk/metrics
    """
    cached = redis_client.get(SNAPSHOT_KEY)
    if cached:
        return {"cached": True, **json.loads(cached)}
    if not broker_enabled():
        return {
            "cached": False, "broker": "unconfigured",
            "metrics": None, "halted": None,
            "thresholds": {k: v[0] for k, v in THRESHOLDS.items()},
            "detail": "Configure ALPACA keys to enable live risk monitoring",
        }
    snapshot = compute_risk_snapshot(AlpacaBroker())
    return {"cached": False, **snapshot}


def _bucketed(conn, unit: str, days: int):
    # The bucket expression is interpolated into the SQL text (date_trunc
    # can't take a bind parameter here), so it comes from a fixed lookup —
    # caller text never reaches the SQL; an unknown unit raises KeyError.
    bucket = {"day": "date_trunc('day', time)",
              "hour": "date_trunc('hour', time)"}[unit]
    return conn.execute(text(f"""
        SELECT {bucket} AS time,
               (array_agg(equity ORDER BY time DESC))[1] AS equity,
               (array_agg(spy_close ORDER BY time DESC))[1] AS spy_close
        FROM equity_snapshots
        WHERE time > NOW() - make_interval(days => :days) AND paper = :paper
        GROUP BY {bucket}
        ORDER BY time ASC
    """), {"days": days, "paper": get_effective_bool("ALPACA_PAPER")}).fetchall()


@router.get("/history")
def get_history(
    days: int = Query(default=90, ge=1, le=730),
    _user: Annotated[Optional[str], Depends(get_current_user)] = None,
):
    """
    Equity snapshots for the portfolio-vs-SPY chart (downsampled to ≤500
    points). GET /risk/history?days=90

    Outside market hours (when the 60s monitor loop isn't running), this
    opportunistically backfills one snapshot from live broker state so the
    chart doesn't sit frozen between page loads — throttled to once per
    ON_DEMAND_STALE_AFTER so repeated refreshes don't each hit the broker.
    """
    if broker_enabled():
        try:
            broker = AlpacaBroker()
            if not broker.get_clock()["is_open"]:
                catch_up_equity_snapshot(broker, stale_after=ON_DEMAND_STALE_AFTER)
        except Exception:
            logger.warning("On-demand equity-snapshot catch-up failed", exc_info=True)

    with sync_engine.connect() as conn:
        # Aggregate in PostgreSQL before transfer.  A day bucket keeps even
        # the maximum supported window well below the chart point budget.
        rows = _bucketed(conn, "day", days)
        if len(rows) < 2:
            # Under two days of history would collapse to a single point and
            # the chart can't draw a line — fall back to hourly buckets
            # (still bounded: at most ~48 rows when history spans <2 days).
            rows = _bucketed(conn, "hour", days)

    step = max((len(rows) + 499) // 500, 1)
    points = [
        {"time": r[0].isoformat(),
         "equity": float(r[1]) if r[1] is not None else None,
         "spy_close": float(r[2]) if r[2] is not None else None}
        for r in rows[::step]
    ]
    return {"days": days, "count": len(points), "points": points}


@router.get("/greeks")
def get_greeks(_user: Annotated[Optional[str], Depends(get_current_user)] = None):
    """Net portfolio Greeks (§10.3). Zeros until options positions exist."""
    return {**risk_metrics.portfolio_greeks([]),
            "note": "no options positions (equity-only execution)"}


@router.post("/stress-test")
def run_stress_test(req: StressRequest,
                    _user: Annotated[Optional[str], Depends(get_current_user)] = None):
    """
    Replay a historical crisis (or custom shock) against the portfolio.
    POST /risk/stress-test {"scenario": "2020_covid_crash"}
    """
    if req.scenario is None and req.custom_shock_pct is None:
        raise HTTPException(status_code=400,
                            detail=f"Provide scenario ({sorted(SCENARIOS)}) or custom_shock_pct")
    positions = _resolve_positions(req.positions)
    symbols = sorted({p["symbol"] for p in positions} | {"SPY"})
    betas = position_betas(_returns_frame(symbols), [p["symbol"] for p in positions])
    try:
        return stress_test(positions, betas, scenario=req.scenario,
                           custom_shock_pct=req.custom_shock_pct)
    except KeyError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/stress-test/scenarios")
def list_scenarios(_user: Annotated[Optional[str], Depends(get_current_user)] = None):
    return {"scenarios": [{"name": k, **v} for k, v in SCENARIOS.items()]}


@router.post("/hedge-recommendations")
def hedge_recommendations(req: HedgeRequest,
                          _user: Annotated[Optional[str], Depends(get_current_user)] = None):
    """AI hedge recommendations (§10.4) from the live risk snapshot + positions."""
    from app.api.ai import enforce_ai_rate_limit
    assert _user is not None  # get_current_user always returns a str
    enforce_ai_rate_limit(_user)
    if not ai_enabled():
        raise HTTPException(status_code=503,
                            detail="AI layer disabled: ANTHROPIC_API_KEY not configured")
    positions = _resolve_positions(req.positions)

    cached = redis_client.get(SNAPSHOT_KEY)
    if cached:
        snapshot = json.loads(cached)
    elif broker_enabled():
        snapshot = compute_risk_snapshot(AlpacaBroker())
    else:
        snapshot = {"note": "broker unconfigured — risk snapshot unavailable"}

    try:
        recommendation = get_analyst(user_email=_user, source="http").recommend_hedges(snapshot, positions)
    except AI_AUTH_ERRORS:
        raise HTTPException(status_code=503,
                            detail="Anthropic authentication failed: check ANTHROPIC_API_KEY")
    except AI_API_ERRORS as exc:
        raise HTTPException(status_code=502, detail=f"Claude API error: {ai_error_detail(exc)}")
    return {"recommendation": recommendation, "positions": positions}
