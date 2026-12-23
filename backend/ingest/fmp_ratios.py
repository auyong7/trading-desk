"""
FMP (Financial Modeling Prep) ratio/EPS-estimate ingest.

Fills the pe_ratio, ev_ebitda, and eps_beat_pct fields that
ingest/fundamentals.py's SEC EDGAR pull leaves NULL — that module's
docstring notes they need live market price / consensus-estimate data it
doesn't have. Sourced from FMP's stable API:
  - /stable/ratios-ttm      -> priceToEarningsRatioTTM
  - /stable/key-metrics-ttm -> evToEBITDATTM
  - /stable/earnings        -> epsActual / epsEstimated for the latest report

FMP's free tier caps at 250 requests/day and this ingest spends 3 per
symbol, so results are cached in fmp_ratios_cache: one row per symbol per
UTC day. A symbol already cached today is served from that row with zero
API calls — see get_cached_fmp_ratios / ingest_fmp_ratios below. Consumed by
app/api/data/'s get_fundamentals(), which merges the cached row onto the
most recent fundamentals record, and by analysis/score_engine.py, which uses
the newest row of the last CACHE_RETENTION_DAYS.
"""
import logging
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

import httpx
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from app.core.config import settings
from app.core.rate_limiter import get_daily_call_count, record_daily_api_call
from app.models.market import FmpRatiosCache

logger = logging.getLogger(__name__)

_BASE_URL = "https://financialmodelingprep.com/stable"
_PROVIDER = "fmp"
_DAILY_CALL_CAP = 240  # of FMP's 250/day free-tier limit; leaves headroom for retries
_CALLS_PER_SYMBOL = 3
CACHE_RETENTION_DAYS = 7  # the nightly score uses the newest row in this window; the API only today's


def _to_decimal(val) -> Decimal | None:
    if val is None:
        return None
    try:
        return Decimal(str(round(float(val), 4)))
    except (InvalidOperation, ValueError, TypeError):
        return None


async def _get(client: httpx.AsyncClient, endpoint: str, symbol: str, **params) -> list:
    resp = await client.get(f"{_BASE_URL}/{endpoint}",
                             params={"symbol": symbol, "apikey": settings.FMP_API_KEY, **params})
    resp.raise_for_status()
    data = resp.json()
    return data if isinstance(data, list) else []


async def fetch_fmp_ratios(symbol: str) -> dict | None:
    """Fetch pe_ratio, ev_ebitda, and latest-quarter eps_actual/eps_estimate
    for one symbol, claiming 3 slots in the shared daily FMP budget. Returns
    None if no key is set or the daily budget can't cover all 3 calls."""
    if not settings.FMP_API_KEY:
        return None
    count = get_daily_call_count(_PROVIDER)
    if count + _CALLS_PER_SYMBOL > _DAILY_CALL_CAP:
        logger.warning(
            "Daily API budget exhausted for %s: %d/%d calls used, skipping %s",
            _PROVIDER, count, _DAILY_CALL_CAP, symbol,
        )
        return None

    async with httpx.AsyncClient(timeout=20) as client:
        record_daily_api_call(_PROVIDER)
        ratios = await _get(client, "ratios-ttm", symbol)
        record_daily_api_call(_PROVIDER)
        metrics = await _get(client, "key-metrics-ttm", symbol)
        record_daily_api_call(_PROVIDER)
        # earnings is sorted newest-first by date, which includes not-yet-
        # reported future quarters (epsActual null) ahead of the last actual
        # report; limit=5 is the free tier's max for this endpoint but still
        # reaches past the (usually one) upcoming unreported quarter.
        earnings = await _get(client, "earnings", symbol, limit=5)

    pe_ratio = _to_decimal(ratios[0].get("priceToEarningsRatioTTM")) if ratios else None
    ev_ebitda = _to_decimal(metrics[0].get("evToEBITDATTM")) if metrics else None

    eps_actual = eps_estimate = eps_beat_pct = None
    report_date = None
    latest = next((e for e in earnings if e.get("epsActual") is not None), None)
    if latest:
        report_date = date.fromisoformat(latest["date"]) if latest.get("date") else None
        eps_actual = _to_decimal(latest.get("epsActual"))
        eps_estimate = _to_decimal(latest.get("epsEstimated"))
        if eps_actual is not None and eps_estimate:
            eps_beat_pct = _to_decimal((eps_actual - eps_estimate) / abs(eps_estimate) * 100)

    return {
        "pe_ratio": pe_ratio, "ev_ebitda": ev_ebitda,
        "eps_actual": eps_actual, "eps_estimate": eps_estimate,
        "eps_beat_pct": eps_beat_pct, "report_date": report_date,
    }


async def get_cached_fmp_ratios(symbol: str, session) -> dict | None:
    """Return today's cached row for symbol, if any, without touching the API."""
    today = datetime.now(timezone.utc).date()
    row = (await session.execute(
        select(FmpRatiosCache).where(
            FmpRatiosCache.symbol == symbol, FmpRatiosCache.day == today,
        )
    )).scalar_one_or_none()
    if row is None:
        return None
    return {
        "pe_ratio": row.pe_ratio, "ev_ebitda": row.ev_ebitda,
        "eps_actual": row.eps_actual, "eps_estimate": row.eps_estimate,
        "eps_beat_pct": row.eps_beat_pct, "report_date": row.report_date,
    }


async def ingest_fmp_ratios(symbol: str, session) -> dict | None:
    """Return today's FMP ratios for symbol: a cache hit if one's already
    been fetched today, otherwise fetch-and-cache. Symbols with no FMP key
    set or an exhausted daily budget return None without writing a row, so
    they're retried (subject to app/api/data/'s cooldown) rather than
    cached as empty."""
    symbol = symbol.upper()
    cached = await get_cached_fmp_ratios(symbol, session)
    if cached is not None:
        return cached

    data = await fetch_fmp_ratios(symbol)
    if data is None:
        return None

    today = datetime.now(timezone.utc).date()
    stmt = insert(FmpRatiosCache).values(
        symbol=symbol, day=today, fetched_at=datetime.now(timezone.utc), **data,
    ).on_conflict_do_nothing(index_elements=["symbol", "day"])
    await session.execute(stmt)
    await session.commit()
    return data


async def delete_stale_fmp_ratios_cache(session) -> int:
    """Delete cache rows older than CACHE_RETENTION_DAYS, the oldest the score
    engine reads — without this the table grows by one row per symbol per UTC
    day forever."""
    cutoff = datetime.now(timezone.utc).date() - timedelta(days=CACHE_RETENTION_DAYS)
    result = await session.execute(delete(FmpRatiosCache).where(FmpRatiosCache.day < cutoff))
    await session.commit()
    return result.rowcount
