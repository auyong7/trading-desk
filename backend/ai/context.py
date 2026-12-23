"""
Context assembly for AI features.

Packages platform data (composite scores, regime, OHLCV stats, fundamentals,
sentiment, macro) into compact JSON-serializable dicts that prompt builders
inject into Claude requests. Missing data yields None fields — never raises —
so the AI can degrade gracefully.
"""
import json
import logging
from typing import Any

import pandas as pd
from sqlalchemy import text

from analysis.indicators import _atr
from analysis.regime import get_cached_regime
from app.core.database import sync_engine
from app.core.redis_client import redis_client

logger = logging.getLogger(__name__)

LEVELS_LOOKBACK_BARS = 120  # about six months of daily bars
SWING_SIDE_BARS = 3         # a swing is the extreme of this many bars on each side
SWING_LEVELS = 3            # how many swing levels to give on each side of the price


def _cached_score(symbol: str) -> float | None:
    raw = redis_client.get(f"score:{symbol.upper()}")
    try:
        return round(float(raw), 2) if raw is not None else None
    except (ValueError, TypeError):
        return None


def _cached_vix() -> float | None:
    raw = redis_client.get("macro:VIXCLS")
    if raw is None:
        return None
    try:
        return float(json.loads(raw)["value"])
    except (KeyError, ValueError, TypeError, json.JSONDecodeError):
        return None


def technical_levels(bars: list[tuple[float, float, float]]) -> dict | None:
    """ATR(14) and the swing highs above / lows below the last close, nearest
    first, from daily (high, low, close) bars, oldest first."""
    df = pd.DataFrame(bars, columns=["high", "low", "close"], dtype=float)
    atr = _atr(df["high"], df["low"], df["close"])
    if atr.empty or pd.isna(atr.iloc[-1]):
        return None
    last_close = float(df["close"].iloc[-1])

    def swings(series: pd.Series) -> set[float]:
        """Local maxima; on a flat top only the first bar counts."""
        n = SWING_SIDE_BARS
        v = series.tolist()
        return {v[i] for i in range(n, len(v) - n)
                if v[i] > max(v[i - n:i]) and v[i] >= max(v[i + 1:i + n + 1])}

    highs = sorted(h for h in swings(df["high"]) if h > last_close)
    lows = sorted((-x for x in swings(-df["low"]) if -x < last_close), reverse=True)
    return {
        "atr_14": round(float(atr.iloc[-1]), 4),
        "atr_14_pct": round(float(atr.iloc[-1]) / last_close * 100, 2),
        "swing_highs_above": highs[:SWING_LEVELS],
        "swing_lows_below": lows[:SWING_LEVELS],
    }


def build_symbol_context(symbol: str) -> dict:
    """Assemble per-symbol context: price stats, score, fundamentals, sentiment."""
    symbol = symbol.upper()
    context: dict = {
        "symbol": symbol,
        "composite_score": _cached_score(symbol),
        "market_regime": get_cached_regime(redis_client),
        "vix": _cached_vix(),
        "sector": None,
        "price": None,
        "technical_levels": None,
        "fundamentals": None,
        "sentiment_7d": None,
    }

    try:
        from ingest.sectors import get_sectors
        with sync_engine.connect() as conn:
            context["sector"] = get_sectors(conn, [symbol]).get(symbol)
            row = conn.execute(text("""
                SELECT
                    (SELECT close FROM ohlcv
                     WHERE symbol = :sym AND timeframe = '1d' AND close IS NOT NULL
                     ORDER BY time DESC LIMIT 1)                              AS last_close,
                    (SELECT close FROM ohlcv
                     WHERE symbol = :sym AND timeframe = '1d' AND close IS NOT NULL
                     ORDER BY time DESC OFFSET 20 LIMIT 1)                    AS close_20d_ago,
                    (SELECT MAX(high) FROM ohlcv
                     WHERE symbol = :sym AND timeframe = '1d'
                       AND time > NOW() - INTERVAL '365 days')                AS high_52w,
                    (SELECT MIN(low) FROM ohlcv
                     WHERE symbol = :sym AND timeframe = '1d'
                       AND time > NOW() - INTERVAL '365 days')                AS low_52w,
                    (SELECT AVG(volume) FROM ohlcv
                     WHERE symbol = :sym AND timeframe = '1d'
                       AND time > NOW() - INTERVAL '20 days')                 AS avg_volume_20d
            """), {"sym": symbol}).fetchone()

            if row and row[0] is not None:
                last_close = float(row[0])
                close_20d = float(row[1]) if row[1] is not None else None
                context["price"] = {
                    "last_close": last_close,
                    "change_20d_pct": round((last_close / close_20d - 1) * 100, 2) if close_20d else None,
                    "high_52w": float(row[2]) if row[2] is not None else None,
                    "low_52w": float(row[3]) if row[3] is not None else None,
                    "avg_volume_20d": int(row[4]) if row[4] is not None else None,
                }

            bars = conn.execute(text("""
                SELECT high, low, close FROM ohlcv
                WHERE symbol = :sym AND timeframe = '1d'
                  AND high IS NOT NULL AND low IS NOT NULL AND close IS NOT NULL
                ORDER BY time DESC LIMIT :n
            """), {"sym": symbol, "n": LEVELS_LOOKBACK_BARS}).fetchall()
            context["technical_levels"] = technical_levels(
                [(float(h), float(low), float(c)) for h, low, c in reversed(bars)])

            fund = conn.execute(text("""
                SELECT report_date, eps, eps_estimate, eps_beat_pct, gross_margin,
                       operating_margin, pe_ratio, ev_ebitda, debt_to_equity
                FROM fundamentals
                WHERE symbol = :sym
                ORDER BY report_date DESC
                LIMIT 1
            """), {"sym": symbol}).fetchone()
            if fund:
                keys = ["report_date", "eps", "eps_estimate", "eps_beat_pct", "gross_margin",
                        "operating_margin", "pe_ratio", "ev_ebitda", "debt_to_equity"]
                context["fundamentals"] = {
                    k: (float(v) if hasattr(v, "__float__") else str(v)) if v is not None else None
                    for k, v in zip(keys, fund)
                }

            # Ingested news/social text (backend/ingest/news_sentiment.py,
            # social_sentiment.py) is untrusted input; only the numeric
            # AVG(score) aggregate below reaches the AI prompt, never raw
            # article/post text (security audit 2026-07-17 L6).
            sent = conn.execute(text("""
                SELECT source, AVG(score) AS avg_score, COUNT(*) AS n
                FROM sentiment
                WHERE symbol = :sym AND time > NOW() - INTERVAL '7 days'
                GROUP BY source
            """), {"sym": symbol}).fetchall()
            if sent:
                context["sentiment_7d"] = {
                    r[0]: {"avg_score": round(float(r[1]), 3), "count": int(r[2])} for r in sent
                }
    except Exception as exc:
        logger.warning("Symbol context query failed for %s: %s", symbol, exc)

    return context


def build_market_context() -> dict:
    """Assemble market-wide context: regime, VIX, SPY trend, top-scored symbols."""
    context: dict = {
        "market_regime": get_cached_regime(redis_client),
        "vix": _cached_vix(),
        "spy": None,
        "top_scores": [],
    }

    try:
        from app.core.score_cache import load_scores
        scores: list[dict[str, Any]] = [
            {"symbol": symbol, "score": round(score, 2)}
            for symbol, score in load_scores().items()
        ]
        scores.sort(key=lambda s: s["score"], reverse=True)
        context["top_scores"] = scores[:10]
    except Exception as exc:
        logger.warning("Market context score scan failed: %s", exc)

    try:
        with sync_engine.connect() as conn:
            row = conn.execute(text("""
                SELECT
                    (SELECT close FROM ohlcv
                     WHERE symbol = 'SPY' AND timeframe = '1d' AND close IS NOT NULL
                     ORDER BY time DESC LIMIT 1)                              AS last_close,
                    (SELECT close FROM ohlcv
                     WHERE symbol = 'SPY' AND timeframe = '1d' AND close IS NOT NULL
                     ORDER BY time DESC OFFSET 20 LIMIT 1)                    AS close_20d_ago
            """)).fetchone()
            if row and row[0] is not None:
                last_close = float(row[0])
                close_20d = float(row[1]) if row[1] is not None else None
                context["spy"] = {
                    "last_close": last_close,
                    "change_20d_pct": round((last_close / close_20d - 1) * 100, 2) if close_20d else None,
                }
    except Exception as exc:
        logger.warning("Market context SPY query failed: %s", exc)

    return context
