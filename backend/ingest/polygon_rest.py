from datetime import date, datetime, timezone
from datetime import time as dt_time
from zoneinfo import ZoneInfo

import httpx
from tenacity import retry, stop_after_attempt, wait_exponential

from app.core.market_calendar import is_market_day
from ingest.polygon_keys import acquire_ohlcv_ondemand_key, acquire_polygon_key


def normalize_bar(raw: dict, symbol: str, timeframe: str) -> dict:
    return {
        "time": datetime.fromtimestamp(raw["t"] / 1000, tz=timezone.utc),
        "symbol": symbol,
        "timeframe": timeframe,
        "open": raw["o"],
        "high": raw["h"],
        "low": raw["l"],
        "close": raw["c"],
        # Index tickers (Polygon "I:" prefix, e.g. I:SPX) aren't traded, so
        # their bars carry no volume/vwap at all.
        "volume": raw.get("v"),
        "vwap": raw.get("vw"),
    }


_ET = ZoneInfo("America/New_York")
_TF_MAP = {"1d": ("1", "day"), "1h": ("1", "hour"), "5m": ("5", "minute"), "1m": ("1", "minute")}


def _span(timeframe: str) -> tuple[str, str]:
    return _TF_MAP.get(timeframe, ("1", "day"))


def in_session(bar: dict) -> bool:
    """Keep only pre/regular/post-session data, dropping what Nasdaq's
    overnight session (21:00-04:00 ET, launched 2026-12-06) would add:
    daily bars dated on a non-market day, and intraday bars outside
    04:00-20:00 ET. Applies to every date; no bars existed in those windows
    before the overnight session launched."""
    if _span(bar["timeframe"])[1] == "day":
        # UTC date: Polygon stamps daily bars at midnight ET (05:00/04:00 UTC)
        return is_market_day(bar["time"].date())
    return dt_time(4, 0) <= bar["time"].astimezone(_ET).time() < dt_time(20, 0)


def is_outlier(bar: dict, threshold: float = 0.20) -> bool:
    o, c = bar.get("open"), bar.get("close")
    if o is None or c is None or o == 0:
        return False
    return abs(c - o) / o > threshold


@retry(stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=10))
async def _call_polygon_api(
    symbol: str, timeframe: str, from_date: date, to_date: date, ondemand: bool = False,
    client: httpx.AsyncClient | None = None,
) -> dict:
    acquire = acquire_ohlcv_ondemand_key if ondemand else acquire_polygon_key
    api_key = await acquire()
    mult, span = _span(timeframe)
    url = f"https://api.polygon.io/v2/aggs/ticker/{symbol}/range/{mult}/{span}/{from_date}/{to_date}"
    params: dict[str, str | int] = {"adjusted": "true", "sort": "asc", "limit": 50000}
    headers = {"Authorization": f"Bearer {api_key}"}
    if client is not None:
        resp = await client.get(url, params=params, headers=headers)
        resp.raise_for_status()
        return resp.json()
    async with httpx.AsyncClient(timeout=30) as owned_client:
        resp = await owned_client.get(url, params=params, headers=headers)
        resp.raise_for_status()
        return resp.json()


async def fetch_ohlcv(
    symbol: str, timeframe: str, from_date: date, to_date: date, ondemand: bool = False,
    client: httpx.AsyncClient | None = None, session_only: bool = True,
) -> list[dict]:
    """`client`: reuse a caller-owned httpx.AsyncClient across a batch of
    calls within the same asyncio event loop (e.g. one Celery task's
    per-symbol loop) instead of opening a fresh connection per symbol. Must
    never be shared across asyncio.run() calls / event loops — a client is
    bound to the loop it was created in. `session_only=False` skips the
    in_session filter (the caller applies it)."""
    data = await _call_polygon_api(symbol, timeframe, from_date, to_date, ondemand=ondemand, client=client)
    results = data.get("results", [])
    bars = [normalize_bar(r, symbol, timeframe) for r in results]
    if session_only:
        bars = [b for b in bars if in_session(b)]
    outliers = [b for b in bars if is_outlier(b)]
    if outliers:
        import logging
        logging.getLogger(__name__).warning(
            "Outlier bars detected for %s: %d candles with >20%% move", symbol, len(outliers)
        )
    return bars


async def backfill_symbol(
    symbol: str, timeframe: str, from_date: date, to_date: date, session, ondemand: bool = False,
    client: httpx.AsyncClient | None = None,
) -> int:
    from ingest.ohlcv_store import upsert_bars

    # Unfiltered so an all-overnight response doesn't look like a renamed ticker
    bars = await fetch_ohlcv(symbol, timeframe, from_date, to_date, ondemand=ondemand, client=client,
                             session_only=False)
    if not bars and ondemand:
        # Zero bars for a symbol nothing has ever covered can mean it was
        # renamed (e.g. Everest Re Group's RE -> EG in 2023) rather than
        # genuinely uncovered — Polygon's reference endpoints just 404 on a
        # retired ticker with no way to ask what it became, so check for a
        # known/discoverable rename before giving up. Scoped to on-demand
        # only: scheduled bulk ingest already runs against a rate-limited
        # budget tight enough without spending extra calls probing for
        # renames of symbols that are usually just not backfilled yet.
        from ingest.ticker_aliases import resolve_renamed_ticker
        current = await resolve_renamed_ticker(symbol, session)
        if current:
            bars = await fetch_ohlcv(current, timeframe, from_date, to_date, ondemand=ondemand, client=client,
                                     session_only=False)
            # Keep storing under the symbol actually requested/tracked in
            # our DB — `current` is only what Polygon needs to hear.
            for bar in bars:
                bar["symbol"] = symbol
    return await upsert_bars([b for b in bars if in_session(b)], session, source="polygon")
