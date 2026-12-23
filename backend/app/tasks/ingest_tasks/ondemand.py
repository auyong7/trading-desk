"""Ingest tasks: ondemand."""
import asyncio
import logging
from datetime import date

from app.core.database import sync_engine
from app.worker import celery_app

logger = logging.getLogger(__name__)


# ─── On-demand backfills ─────────────────────────────────────────────────────
# Dispatched from app/api/data/'s GET endpoints (via .delay(), not a beat
# schedule) the first time a rarely-viewed symbol is opened. Each Celery
# worker process only ever runs one asyncio.run() at a time, which is what
# makes the asyncio.run()-per-call pattern above safe in the first place —
# routing through Celery here instead of FastAPI's BackgroundTasks (which ran
# these on their own ad hoc thread+event loop, concurrently with each other
# and the main request loop, all sharing the same process-wide
# AsyncSessionLocal engine) is what fixes it: confirmed live, concurrent
# on-demand requests under BackgroundTasks left some symbols hung forever at
# backfilling=true with no exception ever raised. Failures here are routine
# (bad/delisted symbol, exhausted API budget) and cooldown-gated by the
# caller already, so they just get a warning log — not the dead-letter/alert
# treatment the scheduled tasks above get on failure.

@celery_app.task(name="app.tasks.ingest_tasks.ondemand_ohlcv_backfill")
def ondemand_ohlcv_backfill(symbol: str, timeframe: str, from_date: str, to_date: str):
    from app.core.database import AsyncSessionLocal
    from ingest.polygon_rest import backfill_symbol

    async def _run():
        async with AsyncSessionLocal() as session:
            await backfill_symbol(
                symbol, timeframe, date.fromisoformat(from_date), date.fromisoformat(to_date),
                session, ondemand=True,
            )

    try:
        asyncio.run(_run())
    except Exception as exc:
        logger.warning("On-demand OHLCV backfill failed for %s %s: %s", symbol, timeframe, exc)


@celery_app.task(name="app.tasks.ingest_tasks.ondemand_news_backfill")
def ondemand_news_backfill(symbol: str):
    from app.core.database import AsyncSessionLocal
    from ingest.news_sentiment import ingest_news_sentiment

    async def _run():
        async with AsyncSessionLocal() as session:
            await ingest_news_sentiment(symbol, session, ondemand=True)

    try:
        asyncio.run(_run())
    except Exception as exc:
        logger.warning("On-demand news backfill failed for %s: %s", symbol, exc)


@celery_app.task(name="app.tasks.ingest_tasks.ondemand_fundamentals_backfill")
def ondemand_fundamentals_backfill(symbol: str):
    from app.core.database import AsyncSessionLocal
    from ingest.fundamentals import ingest_fundamentals

    async def _run():
        async with AsyncSessionLocal() as session:
            await ingest_fundamentals(symbol, session)

    try:
        asyncio.run(_run())
    except Exception as exc:
        logger.warning("On-demand fundamentals backfill failed for %s: %s", symbol, exc)


@celery_app.task(name="app.tasks.ingest_tasks.ondemand_symbol_meta_backfill")
def ondemand_symbol_meta_backfill(symbols: list[str]):
    from ingest.sectors import refresh_sector_metadata

    async def _run() -> int:
        with sync_engine.begin() as conn:
            return await refresh_sector_metadata(conn, symbols)

    try:
        asyncio.run(_run())
    except Exception as exc:
        logger.warning("On-demand symbol meta backfill failed for %s: %s", symbols, exc)
