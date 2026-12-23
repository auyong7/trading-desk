import logging
from datetime import date

import httpx
from tenacity import retry, stop_after_attempt, wait_exponential

from app.core.config import settings
from app.core.redaction import redact_sensitive_data

logger = logging.getLogger(__name__)

MACRO_SERIES = {
    "fed_funds_rate": "FEDFUNDS",
    "10y_treasury": "DGS10",
    "2y_treasury": "DGS2",
    "30y_treasury": "DGS30",
    "cpi": "CPIAUCSL",
    "pce": "PCE",
    "unemployment": "UNRATE",
    "vix": "VIXCLS",
}


@retry(stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=10))
async def _call_fred_api(series_id: str, observation_start: date) -> dict:
    url = "https://api.stlouisfed.org/fred/series/observations"
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.get(url, params={
            "series_id": series_id,
            "observation_start": observation_start.isoformat(),
            "file_type": "json",
            "api_key": settings.FRED_API_KEY,
        })
        resp.raise_for_status()
        return resp.json()


async def fetch_series(series_id: str, observation_start: date) -> list[dict]:
    data = await _call_fred_api(series_id, observation_start)
    results = []
    for obs in data.get("observations", []):
        raw_val = obs.get("value", ".")
        if raw_val == ".":
            continue
        results.append({
            "date": obs["date"],
            "series_id": series_id,
            "value": float(raw_val),
        })
    return results


async def write_macro_observations(observations: list[dict], session) -> int:
    """Upsert already-fetched observations ({"date", "series_id", "value"},
    the shape both fetch_series and ingest.fmp_macro's fetchers return) into
    the fundamentals table (symbol=series_id, period='D', value in the eps
    column) — the storage GET /data/macro reads from. Shared by FRED- and
    FMP-sourced macro data so both write through one path. Returns rows
    written."""
    from sqlalchemy.dialects.postgresql import insert

    from app.models.market import Fundamentals

    rows = [{
        "symbol": obs["series_id"],
        "report_date": date.fromisoformat(obs["date"]),
        "period": "D",
        "eps": obs["value"],
    } for obs in observations]
    if not rows:
        return 0

    stmt = insert(Fundamentals).values(rows)
    stmt = stmt.on_conflict_do_update(
        index_elements=["symbol", "report_date", "period"],
        set_={"eps": stmt.excluded.eps},
    )
    result = await session.execute(stmt)
    await session.commit()
    return result.rowcount or 0


async def ingest_macro_series(series_ids: list[str], session, observation_start: date) -> int:
    """Fetch FRED observations for each series and upsert via
    write_macro_observations. Per-series failures (e.g. a bad series id)
    don't stop the others. Returns rows written."""
    observations = []
    for series_id in series_ids:
        try:
            observations.extend(await fetch_series(series_id, observation_start=observation_start))
        except Exception as exc:
            logger.warning("Macro series fetch failed for %s: %s", series_id, redact_sensitive_data(exc))
            continue
    return await write_macro_observations(observations, session)
