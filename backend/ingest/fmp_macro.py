"""
FMP macro data ingest: VIX and Treasury yields, as a fresher primary source
for the same series ingest.fred already covers.

  - /stable/quote?symbol=^VIX  -> a live intraday CBOE VIX print, not
    FRED's VIXCLS (a once-daily EOD settlement value) — lets the VIX card
    refresh within the trading day instead of only after the nightly job.
  - /stable/treasury-rates     -> the daily par-yield curve, published with
    less lag than FRED's own DGS2/DGS10/DGS30 pickup (confirmed same-day
    vs. FRED still a day behind as of 2026-09-11).

Both return the same {"date", "series_id", "value"} shape ingest.fred's
fetch_series does, so callers can hand either source's rows to
ingest.fred.write_macro_observations. Callers are expected to fall back to
the original FRED calls when these return nothing (no key, budget
exhausted, request failure) — see app.tasks.ingest_tasks.nightly_macro_refresh.
Shares ingest.fmp_ratios's daily call budget (same "fmp" provider key).
"""
import logging
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

import httpx

from app.core.config import settings
from app.core.rate_limiter import get_daily_call_count, record_daily_api_call

logger = logging.getLogger(__name__)

_BASE_URL = "https://financialmodelingprep.com/stable"
_PROVIDER = "fmp"
_DAILY_CALL_CAP = 240  # matches ingest.fmp_ratios's cap on the shared FMP budget

_YIELD_FIELDS = {"DGS2": "year2", "DGS10": "year10", "DGS30": "year30"}


def _budget_ok(calls: int, purpose: str) -> bool:
    count = get_daily_call_count(_PROVIDER)
    if count + calls > _DAILY_CALL_CAP:
        logger.warning("Daily API budget exhausted for %s: %d/%d calls used, skipping %s",
                        _PROVIDER, count, _DAILY_CALL_CAP, purpose)
        return False
    return True


async def fetch_vix_quote() -> dict | None:
    """One FMP call for a live VIX print. Returns {"date", "series_id":
    "VIXCLS", "value"} dated to the quote's own timestamp (converted to US
    Eastern, matching how every other date in the app is read), or None if
    there's no key, the shared daily budget is exhausted, or the request
    fails."""
    if not settings.FMP_API_KEY or not _budget_ok(1, "VIX quote"):
        return None
    async with httpx.AsyncClient(timeout=15) as client:
        record_daily_api_call(_PROVIDER)
        resp = await client.get(f"{_BASE_URL}/quote",
                                 params={"symbol": "^VIX", "apikey": settings.FMP_API_KEY})
        resp.raise_for_status()
        data = resp.json()
    if not isinstance(data, list) or not data:
        return None
    row = data[0]
    price, ts = row.get("price"), row.get("timestamp")
    if price is None or ts is None:
        return None
    trading_date = datetime.fromtimestamp(ts, tz=timezone.utc).astimezone(ZoneInfo(settings.TZ)).date()
    return {"date": trading_date.isoformat(), "series_id": "VIXCLS", "value": float(price)}


async def fetch_treasury_rates(observation_start: date) -> list[dict]:
    """One FMP call for the daily par-yield curve. Returns rows for
    DGS2/DGS10/DGS30 in the same shape ingest.fred.fetch_series uses, or []
    if there's no key, the shared daily budget is exhausted, the request
    fails, or FMP simply hasn't published anything newer than FRED yet."""
    if not settings.FMP_API_KEY or not _budget_ok(1, "treasury rates"):
        return []
    async with httpx.AsyncClient(timeout=20) as client:
        record_daily_api_call(_PROVIDER)
        resp = await client.get(f"{_BASE_URL}/treasury-rates", params={
            "apikey": settings.FMP_API_KEY,
            "from": observation_start.isoformat(),
            "to": date.today().isoformat(),
        })
        resp.raise_for_status()
        data = resp.json()
    rows = []
    for row in data if isinstance(data, list) else []:
        obs_date = row.get("date")
        if not obs_date:
            continue
        for series_id, field in _YIELD_FIELDS.items():
            value = row.get(field)
            if value is not None:
                rows.append({"date": obs_date, "series_id": series_id, "value": float(value)})
    return rows
