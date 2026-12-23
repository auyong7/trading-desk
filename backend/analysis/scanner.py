"""
Pre-built scan templates (master plan §5.6) over the cached composite scores.

Candidates are the symbols with a Redis `score:{symbol}` entry (populated
nightly), so scans are cheap: per-symbol features (RSI, volume ratio, sweeps,
earnings proximity) are only computed for symbols that pass the score filter.

Where the plan's template needs data the platform doesn't store per-component
(e.g. a separate fundamental score for "Oversold Quality"), the composite
score stands in and the template description says so.
"""
import json
from datetime import date, datetime, timezone

import pandas as pd
from sqlalchemy import text

from analysis.indicators import _rsi
from app.core.database import sync_engine
from app.core.redis_client import redis_client
from app.core.score_cache import load_scores

SCAN_CACHE_TTL = 12 * 3600          # results refresh at the 6:30 ET beat run
EARNINGS_CALENDAR_KEY = "earnings:calendar"


def cached_scores() -> dict[str, float]:
    """{symbol: composite score} from the nightly Redis cache."""
    return load_scores()


# ─── per-symbol features (batched across a candidate list, not per-symbol) ───

def _volume_ratios(conn, symbols: list[str]) -> dict[str, float]:
    """Latest daily volume vs the 20-day average, for every candidate symbol
    in two set-based queries instead of one round trip per symbol."""
    if not symbols:
        return {}
    latest_rows = conn.execute(text("""
        SELECT DISTINCT ON (symbol) symbol, volume
        FROM ohlcv
        WHERE symbol = ANY(:symbols) AND timeframe = '1d' AND volume IS NOT NULL
        ORDER BY symbol, time DESC
    """), {"symbols": symbols}).fetchall()
    avg_rows = conn.execute(text("""
        SELECT symbol, AVG(volume) AS avg20
        FROM ohlcv
        WHERE symbol = ANY(:symbols) AND timeframe = '1d'
          AND time > NOW() - INTERVAL '30 days'
        GROUP BY symbol
    """), {"symbols": symbols}).fetchall()
    latest = {r[0]: float(r[1]) for r in latest_rows if r[1]}
    avg20 = {r[0]: float(r[1]) for r in avg_rows if r[1]}
    return {
        symbol: round(latest[symbol] / avg20[symbol], 2)
        for symbol in latest
        if symbol in avg20
    }


def _rsi14_batch(conn, symbols: list[str]) -> dict[str, float]:
    """RSI(14) off the last 40 closes per symbol, fetched in one windowed
    query instead of one SELECT per symbol."""
    if not symbols:
        return {}
    rows = conn.execute(text("""
        SELECT symbol, close FROM (
            SELECT symbol, time, close,
                   ROW_NUMBER() OVER (PARTITION BY symbol ORDER BY time DESC) AS rn
            FROM ohlcv
            WHERE symbol = ANY(:symbols) AND timeframe = '1d' AND close IS NOT NULL
        ) recent
        WHERE rn <= 40
        ORDER BY symbol, time ASC
    """), {"symbols": symbols}).fetchall()
    by_symbol: dict[str, list[float]] = {}
    for symbol, close in rows:
        by_symbol.setdefault(symbol, []).append(float(close))
    result: dict[str, float] = {}
    for symbol, closes in by_symbol.items():
        if len(closes) < 15:
            continue
        value = _rsi(pd.Series(closes)).iloc[-1]
        if pd.notna(value):
            result[symbol] = round(float(value), 2)
    return result


def _bullish_sweeps_24h_batch(conn, symbols: list[str]) -> dict[str, int]:
    """Bullish call-sweep counts per symbol in one grouped query."""
    if not symbols:
        return {}
    rows = conn.execute(text("""
        SELECT symbol, COUNT(*) FROM sentiment
        WHERE symbol = ANY(:symbols) AND source = 'options_flow'
          AND score >= 0.75 AND time > NOW() - INTERVAL '24 hours'
        GROUP BY symbol
    """), {"symbols": symbols}).fetchall()
    return {r[0]: int(r[1]) for r in rows}


def _earnings_in_days_batch(symbols: list[str], window: int = 5) -> dict[str, int]:
    """Days until each symbol's cached earnings report, if within the
    window, via one HMGET instead of one HGET per symbol."""
    if not symbols:
        return {}
    raw_values = redis_client.hmget(EARNINGS_CALENDAR_KEY, symbols)
    result: dict[str, int] = {}
    today = date.today()
    for symbol, raw in zip(symbols, raw_values):
        if raw is None:
            continue
        try:
            report = date.fromisoformat(raw if isinstance(raw, str) else raw.decode())
        except ValueError:
            continue
        days = (report - today).days
        if 0 <= days <= window:
            result[symbol] = days
    return result


# ─── templates ───────────────────────────────────────────────────────────────

def _high_score_momentum(conn, scores: dict[str, float]) -> list[dict]:
    candidates = [symbol for symbol, score in scores.items() if score >= 75.0]
    ratios = _volume_ratios(conn, candidates)
    return [
        {"symbol": symbol, "score": scores[symbol], "volume_ratio": ratio}
        for symbol, ratio in ratios.items()
        if ratio >= 1.5
    ]


def _oversold_quality(conn, scores: dict[str, float]) -> list[dict]:
    candidates = [symbol for symbol, score in scores.items() if score >= 60.0]
    rsis = _rsi14_batch(conn, candidates)
    return [
        {"symbol": symbol, "score": scores[symbol], "rsi_14": rsi}
        for symbol, rsi in rsis.items()
        if rsi < 35.0
    ]


def _options_flow_surge(conn, scores: dict[str, float]) -> list[dict]:
    candidates = [symbol for symbol, score in scores.items() if score >= 60.0]
    sweeps = _bullish_sweeps_24h_batch(conn, candidates)
    return [
        {"symbol": symbol, "score": scores[symbol], "call_sweeps_24h": count}
        for symbol, count in sweeps.items()
        if count > 0
    ]


def _earnings_momentum(conn, scores: dict[str, float]) -> list[dict]:
    candidates = [symbol for symbol, score in scores.items() if score >= 60.0]
    earnings_days = _earnings_in_days_batch(candidates)
    return [
        {"symbol": symbol, "score": scores[symbol], "earnings_in_days": days}
        for symbol, days in earnings_days.items()
    ]


def _sector_leader(conn, scores: dict[str, float]) -> list[dict]:
    from ingest.sectors import get_sectors
    sectors = get_sectors(conn, sorted(scores))
    by_sector: dict[str, list[tuple[str, float]]] = {}
    for symbol, score in scores.items():
        sector = sectors.get(symbol)
        if sector:
            by_sector.setdefault(sector, []).append((symbol, score))
    results = []
    for sector, members in by_sector.items():
        if len(members) < 3:
            continue
        members.sort(key=lambda m: m[1], reverse=True)
        top_n = max(1, len(members) // 10)
        for symbol, score in members[:top_n]:
            results.append({"symbol": symbol, "score": score, "sector": sector})
    return results


TEMPLATES: dict[str, dict] = {
    "high_score_momentum": {
        "name": "High-Score Momentum",
        "description": "Composite score ≥ 75 with volume ≥ 1.5× the 20-day average",
        "run": _high_score_momentum,
    },
    "oversold_quality": {
        "name": "Oversold Quality",
        "description": "Composite score ≥ 60 (quality proxy) with RSI(14) < 35",
        "run": _oversold_quality,
    },
    "options_flow_surge": {
        "name": "Options Flow Surge",
        "description": "Composite score ≥ 60 with bullish call sweeps in the last 24h",
        "run": _options_flow_surge,
    },
    "earnings_momentum": {
        "name": "Earnings Momentum",
        "description": "Composite score ≥ 60 reporting earnings within 5 trading days",
        "run": _earnings_momentum,
    },
    "sector_leader": {
        "name": "Sector Leader",
        "description": "Top 10% composite score within each mapped GICS sector",
        "run": _sector_leader,
    },
}


def run_scan(template: str) -> dict:
    """Execute one template against live caches/DB and return its result doc."""
    spec = TEMPLATES[template]
    scores = cached_scores()
    with sync_engine.connect() as conn:
        results = spec["run"](conn, scores)
    results.sort(key=lambda r: r["score"], reverse=True)
    return {
        "template": template,
        "name": spec["name"],
        "description": spec["description"],
        "computed_at": datetime.now(timezone.utc).isoformat(),
        "count": len(results),
        "results": results,
    }


def run_and_cache_scan(template: str) -> dict:
    doc = run_scan(template)
    redis_client.setex(f"scan:{template}", SCAN_CACHE_TTL, json.dumps(doc))
    return doc


def get_cached_scan(template: str) -> dict | None:
    raw = redis_client.get(f"scan:{template}")
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return None
