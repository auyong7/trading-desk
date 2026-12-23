"""Ingest tasks: macro."""
import asyncio
import json
import logging
from datetime import date, timedelta

from app.worker import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(name="app.tasks.ingest_tasks.hourly_regime_refresh")
def hourly_regime_refresh():
    from app.core.redis_client import redis_client

    async def _run():
        from analysis.regime import refresh_regime
        from app.core.database import AsyncSessionLocal
        async with AsyncSessionLocal() as session:
            regime = await refresh_regime(session, redis_client)
            logger.info("Market regime refreshed: %s", regime)

    asyncio.run(_run())


_MACRO_SERIES_FOR_API = ["VIXCLS", "DGS2", "DGS10", "DGS30"]  # what GET /data/macro serves


_YIELD_SERIES = ["DGS2", "DGS10", "DGS30"]


async def _refresh_vix(session) -> dict | None:
    """Fetch the freshest VIX print — FMP's live quote first (a real
    intraday value, unlike FRED's once-daily VIXCLS settlement), falling
    back to the original FRED pull if FMP has no key, no budget, or errors
    — write it to Postgres and the Redis key analysis/regime.py and
    ai/context.py read it from, and return the row written (None if both
    sources came up empty). Shared by hourly_vix_refresh (intraday
    freshness) and nightly_macro_refresh (belt-and-suspenders end-of-day
    catch of whichever source FMP's hourly calls missed)."""
    from app.core.redis_client import redis_client
    from ingest.fmp_macro import fetch_vix_quote
    from ingest.fred import fetch_series, write_macro_observations

    row = None
    try:
        row = await fetch_vix_quote()
    except Exception as exc:
        logger.warning("FMP VIX quote failed, falling back to FRED: %s", exc)
    source = "fmp"

    if row is None:
        source = "fred"
        try:
            observations = await fetch_series("VIXCLS", observation_start=date.today() - timedelta(days=7))
        except Exception as exc:
            logger.warning("FRED VIXCLS fallback failed: %s", exc)
            observations = []
        if observations:
            row = max(observations, key=lambda o: o["date"])

    if row:
        redis_client.setex("macro:VIXCLS", 86400, json.dumps(row))
        await write_macro_observations([row], session)
        logger.info("VIXCLS refreshed via %s: %s = %s", source, row["date"], row["value"])
    return row


@celery_app.task(name="app.tasks.ingest_tasks.hourly_vix_refresh")
def hourly_vix_refresh():
    """Keeps VIX genuinely intraday-fresh during market hours —
    nightly_macro_refresh only runs once a day, which left the Overview VIX
    card stuck on last night's close no matter how often the frontend
    polled. Runs hourly, every day (matching ohlcv.hourly_overview_priority_refresh's
    cadence); off-hours it's a single cheap FMP call that just re-reports
    the still-current close."""
    async def _run():
        from app.core.database import AsyncSessionLocal
        async with AsyncSessionLocal() as session:
            await _refresh_vix(session)

    asyncio.run(_run())


async def _refresh_yields(session, start: date) -> int:
    """Treasury yields: prefer FMP's treasury-rates (published with less lag
    than FRED's own DGS2/DGS10/DGS30 pickup — confirmed a day fresher as of
    2026-09-11); fall back to the per-series FRED pull if FMP has no key, no
    budget, errors, or returns nothing. Returns rows written. Shared by
    hourly_yield_refresh and nightly_macro_refresh."""
    from ingest.fmp_macro import fetch_treasury_rates
    from ingest.fred import ingest_macro_series, write_macro_observations

    try:
        yield_rows = await fetch_treasury_rates(observation_start=start)
    except Exception as exc:
        logger.warning("FMP treasury-rates failed, falling back to FRED: %s", exc)
        yield_rows = []
    if yield_rows:
        written = await write_macro_observations(yield_rows, session)
        logger.info("Treasury yields refreshed via fmp: %d rows", written)
    else:
        written = await ingest_macro_series(_YIELD_SERIES, session, observation_start=start)
        logger.info("Treasury yields refreshed via fred: %d rows", written)
    return written


@celery_app.task(name="app.tasks.ingest_tasks.hourly_yield_refresh")
def hourly_yield_refresh():
    """Catch-up for the 2Y/10Y/30Y cards: nightly_macro_refresh runs once a
    day (20:30 ET), so a missed run (worker/beat down) left yields days stale
    until the next night. Hourly on weekdays, one cheap FMP call."""
    async def _run():
        from app.core.database import AsyncSessionLocal
        async with AsyncSessionLocal() as session:
            await _refresh_yields(session, date.today() - timedelta(days=7))

    # Swallow failures: this runs mid-chain (VIX -> yields -> regime) on worker
    # start, and a raise would skip the regime refresh too.
    try:
        asyncio.run(_run())
    except Exception:
        logger.exception("hourly_yield_refresh failed")


@celery_app.task(name="app.tasks.ingest_tasks.nightly_macro_refresh")
def nightly_macro_refresh():
    async def _run():
        from app.core.database import AsyncSessionLocal

        start = date.today() - timedelta(days=7)

        async with AsyncSessionLocal() as session:
            vix_row = await _refresh_vix(session)

            yield_written = await _refresh_yields(session, start)

        logger.info("Macro series stored: %d rows", yield_written + (1 if vix_row else 0))

    asyncio.run(_run())
