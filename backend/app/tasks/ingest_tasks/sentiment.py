"""Ingest tasks: sentiment."""
import asyncio
import logging

from app.tasks.failure_handling import _on_failure
from app.worker import celery_app

logger = logging.getLogger(__name__)


async def _get_reddit_top_symbols(limit: int) -> list[str]:
    """Top `limit` tickers by Reddit mention count, most-mentioned first."""
    from ingest.social_sentiment import fetch_apewisdom
    try:
        by_ticker = await fetch_apewisdom()
    except Exception as exc:
        logger.warning("Could not fetch ApeWisdom ranking for priority refresh: %s", exc)
        return []
    ranked = sorted(by_ticker.values(), key=lambda row: row.get("mentions") or 0, reverse=True)
    return [row["ticker"] for row in ranked[:limit]]


@celery_app.task(name="app.tasks.ingest_tasks.hourly_news_sentiment")
def hourly_news_sentiment():
    """Fetch and score news headlines for the top 200 symbols."""
    from sqlalchemy import text

    async def _run():
        from app.core.database import AsyncSessionLocal
        from app.core.watchlist_priority import prioritize_symbols
        from ingest.news_sentiment import ingest_news_sentiment

        async with AsyncSessionLocal() as session:
            rows = await session.execute(text("""
                SELECT DISTINCT symbol FROM ohlcv
                WHERE timeframe = '1d' AND time > NOW() - INTERVAL '7 days'
                LIMIT 200
            """))
            symbols = prioritize_symbols([r[0] for r in rows.fetchall()], 200)

        for symbol in symbols:
            try:
                async with AsyncSessionLocal() as session:
                    await ingest_news_sentiment(symbol, session)
            except Exception as exc:
                logger.warning("News sentiment failed for %s: %s", symbol, exc)

    try:
        asyncio.run(_run())
        logger.info("Hourly news sentiment ingest complete")
    except Exception as exc:
        _on_failure("hourly_news_sentiment", exc)
        raise


# ─── Social sentiment + options flow (audit roadmap P1-9) ────────────────────

@celery_app.task(name="app.tasks.ingest_tasks.hourly_social_sentiment")
def hourly_social_sentiment():
    """Fetch and score ApeWisdom Reddit-mention sentiment for the top 50
    symbols by recent volume."""
    from sqlalchemy import text

    async def _run():
        from app.core.database import AsyncSessionLocal
        from app.core.watchlist_priority import prioritize_symbols
        from ingest.social_sentiment import ingest_social_sentiment

        async with AsyncSessionLocal() as session:
            rows = await session.execute(text("""
                SELECT symbol, SUM(volume) AS total_vol
                FROM ohlcv
                WHERE timeframe = '1d' AND time > NOW() - INTERVAL '7 days'
                GROUP BY symbol
                ORDER BY total_vol DESC NULLS LAST
                LIMIT 50
            """))
            symbols = prioritize_symbols([r[0] for r in rows.fetchall()], 50)

        failed = 0
        for symbol in symbols:
            try:
                async with AsyncSessionLocal() as session:
                    await ingest_social_sentiment(symbol, session)
            except Exception as exc:
                failed += 1
                logger.warning("Social sentiment failed for %s: %s", symbol, exc)
        return failed, len(symbols)

    try:
        failed, total = asyncio.run(_run())
        if failed:
            logger.info("Hourly social sentiment ingest complete (%d/%d symbols failed)", failed, total)
        else:
            logger.info("Hourly social sentiment ingest complete")
    except Exception as exc:
        _on_failure("hourly_social_sentiment", exc)
        raise


@celery_app.task(name="app.tasks.ingest_tasks.daily_av_news_sentiment")
def daily_av_news_sentiment():
    """Fetch real Bullish/Bearish-tagged news sentiment from Alpha Vantage
    for a small, watchlist-prioritized batch of symbols. Capped well under
    the free tier's 25-requests/day budget (also spent by edgar.py's daily
    earnings-calendar refresh), since AV's `tickers=` filter is AND, not OR,
    and so needs one call per symbol — see ingest/alpha_vantage_sentiment.py."""
    from sqlalchemy import text

    from ingest.alpha_vantage_keys import has_alpha_vantage_key
    from ingest.alpha_vantage_sentiment import _DAILY_CALL_CAP

    if not has_alpha_vantage_key():
        logger.info("Daily Alpha Vantage sentiment skipped: no ALPHA_VANTAGE_API_KEY configured")
        return

    async def _run():
        from app.core.database import AsyncSessionLocal
        from app.core.watchlist_priority import prioritize_symbols
        from ingest.alpha_vantage_sentiment import ingest_alpha_vantage_sentiment

        async with AsyncSessionLocal() as session:
            rows = await session.execute(text("""
                SELECT symbol, SUM(volume) AS total_vol
                FROM ohlcv
                WHERE timeframe = '1d' AND time > NOW() - INTERVAL '7 days'
                GROUP BY symbol
                ORDER BY total_vol DESC NULLS LAST
                LIMIT :cap
            """), {"cap": _DAILY_CALL_CAP})
            symbols = prioritize_symbols([r[0] for r in rows.fetchall()], _DAILY_CALL_CAP)

        inserted = 0
        for symbol in symbols:
            try:
                async with AsyncSessionLocal() as session:
                    inserted += await ingest_alpha_vantage_sentiment(symbol, session)
            except Exception as exc:
                logger.warning("Alpha Vantage sentiment failed for %s: %s", symbol, exc)
        return inserted, len(symbols)

    try:
        inserted, total = asyncio.run(_run())
        logger.info("Daily Alpha Vantage sentiment ingest complete (%d/%d symbols got a row)", inserted, total)
    except Exception as exc:
        _on_failure("daily_av_news_sentiment", exc)
        raise


@celery_app.task(name="app.tasks.ingest_tasks.hourly_marketaux_sentiment")
def hourly_marketaux_sentiment():
    """Fetch per-entity news sentiment from Marketaux for the top 50 symbols
    by recent volume, batched into a single OR-matched query (unlike Alpha
    Vantage's AND-only `tickers=` filter) — see
    ingest/marketaux_sentiment.py."""
    from sqlalchemy import text

    from app.core.config import settings

    if not settings.MARKETAUX_API_KEY:
        logger.info("Marketaux sentiment skipped: MARKETAUX_API_KEY not configured")
        return

    async def _run():
        from app.core.database import AsyncSessionLocal
        from app.core.watchlist_priority import prioritize_symbols
        from ingest.marketaux_sentiment import ingest_marketaux_sentiment

        async with AsyncSessionLocal() as session:
            rows = await session.execute(text("""
                SELECT symbol, SUM(volume) AS total_vol
                FROM ohlcv
                WHERE timeframe = '1d' AND time > NOW() - INTERVAL '7 days'
                GROUP BY symbol
                ORDER BY total_vol DESC NULLS LAST
                LIMIT 50
            """))
            symbols = prioritize_symbols([r[0] for r in rows.fetchall()], 50)

        async with AsyncSessionLocal() as session:
            return await ingest_marketaux_sentiment(symbols, session)

    try:
        inserted = asyncio.run(_run())
        logger.info("Hourly Marketaux sentiment ingest complete (%d symbols got a row)", inserted)
    except Exception as exc:
        _on_failure("hourly_marketaux_sentiment", exc)
        raise
