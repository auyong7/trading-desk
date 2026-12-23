"""/data endpoints: screener."""
import logging
from datetime import date
from typing import Annotated, Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.data import _backfill
from app.core.auth import get_current_user
from app.core.database import sync_engine
from app.core.redis_client import redis_client
from ingest.universe import get_tradeable_universe

router = APIRouter()
logger = logging.getLogger(__name__)


_VALID_REGIMES = {"TRENDING_BULL", "TRENDING_BEAR", "RANGE_BOUND", "HIGH_VOLATILITY"}


# ─── Universe ────────────────────────────────────────────────────────────────

@router.get("/universe")
def get_universe(
    as_of: date | None = Query(default=None),
    _user: Annotated[Optional[str], Depends(get_current_user)] = None,
):
    """
    Return the point-in-time tradeable universe.
    GET /data/universe?as_of=2024-01-15
    """
    as_of_date = as_of or date.today()
    with Session(sync_engine) as session:
        symbols = get_tradeable_universe(as_of_date, session)
    return {"as_of": as_of_date.isoformat(), "count": len(symbols), "symbols": symbols}


@router.get("/screener")
def get_screener(
    min_score: float = Query(default=0.0, ge=0.0, le=100.0),
    max_score: float = Query(default=100.0, ge=0.0, le=100.0),
    min_rank: int | None = Query(default=None, ge=1,
        description="1-based rank window (best score = 1), inclusive; overrides min/max_score"),
    max_rank: int | None = Query(default=None, ge=1),
    regime: str | None = Query(default=None),
    limit: int = Query(default=50, le=500),
    symbols: str | None = Query(default=None,
        description="Comma-separated symbols to guarantee a fresh score for, computed on demand if not cached yet"),
    min_rsi: float | None = Query(default=None, ge=0.0, le=100.0),
    max_rsi: float | None = Query(default=None, ge=0.0, le=100.0),
    macd_signal: Literal["bullish", "bearish"] | None = Query(default=None,
        description="bullish = MACD line above its signal line, bearish = below"),
    _user: Annotated[Optional[str], Depends(get_current_user)] = None,
):
    """
    Return top symbols filtered by composite bull/bear score cached in Redis.
    Scores are populated nightly by the nightly_score_refresh task; pass
    `symbols` to backfill specific ones on demand if that cache is cold.
    `min_rsi`/`max_rsi`/`macd_signal` filter on the same nightly run's cached
    RSI(14)/MACD(12,26,9) — symbols without a cached indicator snapshot are
    excluded when any of these are set.
    GET /data/screener?min_score=70&regime=TRENDING_BULL&limit=50
    GET /data/screener?symbols=AAPL,MSFT
    GET /data/screener?min_rsi=30&max_rsi=70&macd_signal=bullish
    GET /data/screener?min_rank=1&max_rank=10   (tonight's 10 best scores)
    """
    if regime and regime not in _VALID_REGIMES:
        raise HTTPException(status_code=400, detail=f"regime must be one of {_VALID_REGIMES}")
    rank_window = min_rank is not None or max_rank is not None
    if min_rank is not None and max_rank is not None and min_rank > max_rank:
        raise HTTPException(status_code=400, detail="min_rank must be <= max_rank")

    current_regime = redis_client.get("market:regime")
    if isinstance(current_regime, bytes):
        current_regime = current_regime.decode()
    current_regime = current_regime or "RANGE_BOUND"

    requested: list[str] | None = None
    if symbols:
        requested = [s.strip().upper() for s in symbols.split(",") if s.strip()]
        try:
            _backfill._backfill_missing_scores(requested, current_regime)
        except Exception as exc:
            logger.warning("On-demand score backfill failed: %s", exc)

    if regime and current_regime != regime:
        return {
            "regime": current_regime,
            "requested_regime": regime,
            "count": 0,
            "results": [],
            "note": f"Current regime is {current_regime}, not {regime}",
        }

    from app.core.score_cache import load_scores
    if rank_window:
        # Rank the whole cache best-first and slice by position, so adjacent
        # windows never overlap and a top window is never empty.
        ranked = sorted(load_scores().items(), key=lambda kv: kv[1], reverse=True)
        band = dict(ranked[(min_rank or 1) - 1:max_rank])
        if band:
            min_score, max_score = min(band.values()), max(band.values())
    else:
        band = load_scores(min_score, max_score)
    results: list[dict[str, Any]] = [
        {"symbol": symbol, "score": round(score, 2)}
        for symbol, score in band.items()
        if requested is None or symbol in requested
    ]

    if min_rsi is not None or max_rsi is not None or macd_signal is not None:
        import json
        def _indicator_match(symbol: str) -> dict | None:
            """The cached indicator doc if it passes every filter, else None."""
            raw = redis_client.get(f"indicators:{symbol}")
            if raw is None:
                return None
            doc = json.loads(raw)
            rsi = doc.get("rsi_14")
            if min_rsi is not None and (rsi is None or rsi < min_rsi):
                return None
            if max_rsi is not None and (rsi is None or rsi > max_rsi):
                return None
            if macd_signal is not None:
                hist = doc.get("macd_hist")
                if hist is None:
                    return None
                if macd_signal == "bullish" and hist <= 0:
                    return None
                if macd_signal == "bearish" and hist >= 0:
                    return None
            return doc
        filtered = []
        for r in results:
            doc = _indicator_match(r["symbol"])
            if doc is not None:
                filtered.append({**r, "rsi_14": doc.get("rsi_14"), "macd_hist": doc.get("macd_hist")})
        results = filtered

    results.sort(key=lambda x: x["score"], reverse=True)
    results = results[:limit]
    timestamps = redis_client.mget([f"score_ts:{r['symbol']}" for r in results]) if results else []
    for r, timestamp in zip(results, timestamps):
        r["computed_at"] = timestamp

    return {
        "regime": current_regime,
        "min_score": min_score,
        "max_score": max_score,
        "count": len(results),
        "results": results,
    }


# ─── Multi-timeframe detail (§5.4) ───────────────────────────────────────────

@router.get("/mtf/{symbol}")
def get_mtf(symbol: str, _user: Annotated[Optional[str], Depends(get_current_user)] = None):
    """
    Per-timeframe technical scores + alignment for a symbol, cached by the
    nightly score refresh. GET /data/mtf/NVDA
    """
    import json as _json
    raw = redis_client.get(f"mtf:{symbol.upper()}")
    if raw is None:
        raise HTTPException(status_code=404,
                            detail=f"No MTF data cached for {symbol.upper()} — "
                                   "populated by the nightly score refresh")
    doc = _json.loads(raw)
    return {"symbol": symbol.upper(), **doc}


# ─── Scan templates (§5.6) ───────────────────────────────────────────────────

@router.get("/scan-templates")
def list_scan_templates(_user: Annotated[Optional[str], Depends(get_current_user)] = None):
    """The pre-built scan templates. GET /data/scan-templates"""
    from analysis.scanner import TEMPLATES
    return {"templates": [
        {"template": key, "name": spec["name"], "description": spec["description"]}
        for key, spec in TEMPLATES.items()
    ]}


@router.get("/scan")
def run_scan_template(
    template: str,
    refresh: bool = Query(default=False),
    _user: Annotated[Optional[str], Depends(get_current_user)] = None,
):
    """
    Run a pre-built scan (or return the cached result from the 6:30 AM ET
    pre-market run). GET /data/scan?template=high_score_momentum&refresh=true
    """
    from analysis.scanner import TEMPLATES, get_cached_scan, run_and_cache_scan
    if template not in TEMPLATES:
        raise HTTPException(status_code=404,
                            detail=f"Unknown template; one of {sorted(TEMPLATES)}")
    if not refresh:
        cached = get_cached_scan(template)
        if cached is not None:
            return {"cached": True, **cached}
    return {"cached": False, **run_and_cache_scan(template)}
