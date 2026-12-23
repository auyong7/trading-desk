"""Ingest tasks: fundamentals."""
import asyncio
import logging

from app.core.database import sync_engine
from app.tasks.failure_handling import _on_failure
from app.worker import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(name="app.tasks.ingest_tasks.nightly_score_refresh")
def nightly_score_refresh(chain_setups: bool = False):
    """
    Compute composite bull/bear score for every symbol with recent OHLCV data
    and cache each in Redis as 'score:{symbol}' with 26-hour TTL.

    chain_setups (set by the beat entry only, not the startup catch-up) starts
    auto_trade_setups once every score is written. A fixed 21:30 ET slot read
    the previous night's scores: this run took ~1 h on the droplet
    (2026-11-27: scores written 21:57-22:06 ET).
    """
    from sqlalchemy import text

    from analysis.regime import get_cached_regime
    from analysis.score_engine import compute_and_cache_score
    from app.core.redis_client import redis_client

    regime = get_cached_regime(redis_client)

    async def _run():
        from app.core.database import AsyncSessionLocal

        async with AsyncSessionLocal() as session:
            rows = await session.execute(text("""
                SELECT DISTINCT symbol FROM ohlcv
                WHERE timeframe = '1d' AND time > NOW() - INTERVAL '30 days'
            """))
            symbols = [r[0] for r in rows.fetchall()]

        for symbol in symbols:
            try:
                await compute_and_cache_score(symbol, regime)
            except Exception as exc:
                logger.warning("Score refresh failed for %s: %s", symbol, exc)

    try:
        asyncio.run(_run())
        logger.info("Nightly score refresh complete for regime=%s", regime)
    except Exception as exc:
        _on_failure("nightly_score_refresh", exc)
        raise
    if chain_setups:
        celery_app.send_task("app.tasks.ai_tasks.auto_trade_setups")


# ─── Sector metadata (audit roadmap P1-5) ────────────────────────────────────

@celery_app.task(name="app.tasks.ingest_tasks.nightly_sector_refresh")
def nightly_sector_refresh():
    """Populate symbol_metadata sectors for actively-traded symbols whose
    metadata is missing or stale. Feeds the RiskGate sector check, risk
    monitor rollup, journal enrichment, and AI symbol context. Sourced from
    SEC EDGAR (no API key needed); FMP is only a per-symbol fallback for the
    few symbols SEC has no CIK for (never Polygon — see ingest/sectors.py),
    so this runs regardless of whether POLYGON_API_KEY is configured."""
    from app.core.watchlist_priority import prioritize_symbols
    from ingest.sectors import refresh_sector_metadata, symbols_needing_refresh

    async def _run() -> int:
        with sync_engine.begin() as conn:
            symbols = prioritize_symbols(
                symbols_needing_refresh(conn, limit=300), 300, force_include=False)
        if not symbols:
            return 0
        with sync_engine.begin() as conn:
            return await refresh_sector_metadata(conn, symbols)

    try:
        updated = asyncio.run(_run())
        logger.info("Sector refresh complete: %d symbols updated", updated)
    except Exception as exc:
        _on_failure("nightly_sector_refresh", exc)
        raise


# ─── Fundamentals (SEC EDGAR XBRL) ────────────────────────────────────────────

@celery_app.task(name="app.tasks.ingest_tasks.weekly_company_tickers_refresh")
def weekly_company_tickers_refresh():
    """Re-download SEC's company_tickers.json (ingest/fundamentals.py) so the
    on-disk ticker→CIK/name map used by get_cik()/get_cik_and_name() never
    goes stale by more than a week. Those functions also self-refresh lazily
    if the file is missing or older than a week, so this is a scheduled
    backstop rather than the only refresh path — it exists so that cost is
    never paid inline on a request (e.g. after a fresh deploy)."""
    from ingest.fundamentals import refresh_company_tickers_file

    try:
        asyncio.run(refresh_company_tickers_file())
        logger.info("Company tickers file refresh complete")
    except Exception as exc:
        _on_failure("weekly_company_tickers_refresh", exc)
        raise


@celery_app.task(name="app.tasks.ingest_tasks.nightly_fundamentals_refresh")
def nightly_fundamentals_refresh():
    """Populate fundamentals for actively-traded symbols whose data is
    missing or stale, from SEC EDGAR XBRL company facts (no API key, no
    shared Polygon rate-limit budget). Feeds score_fundamentals() in the
    nightly composite score refresh."""
    from ingest.fundamentals import ingest_fundamentals, symbols_needing_fundamentals_refresh

    async def _run() -> int:
        from app.core.database import AsyncSessionLocal
        from app.core.watchlist_priority import prioritize_symbols

        with sync_engine.connect() as conn:
            symbols = prioritize_symbols(
                symbols_needing_fundamentals_refresh(conn, limit=100), 100, force_include=False)

        updated = 0
        for symbol in symbols:
            try:
                async with AsyncSessionLocal() as session:
                    if await ingest_fundamentals(symbol, session):
                        updated += 1
            except Exception as exc:
                logger.warning("Fundamentals refresh failed for %s: %s", symbol, exc)
        return updated

    try:
        updated = asyncio.run(_run())
        logger.info("Fundamentals refresh complete: %d symbols updated", updated)
    except Exception as exc:
        _on_failure("nightly_fundamentals_refresh", exc)
        raise


@celery_app.task(name="app.tasks.ingest_tasks.nightly_fmp_ratios_cleanup")
def nightly_fmp_ratios_cleanup():
    """Delete fmp_ratios_cache rows older than the retention window (see
    ingest/fmp_ratios.py) — nothing older has a read path, and the table
    would otherwise grow by one row per symbol per UTC day forever."""
    from ingest.fmp_ratios import delete_stale_fmp_ratios_cache

    async def _run() -> int:
        from app.core.database import AsyncSessionLocal

        async with AsyncSessionLocal() as session:
            return await delete_stale_fmp_ratios_cache(session)

    try:
        deleted = asyncio.run(_run())
        logger.info("FMP ratios cache cleanup complete: %d stale rows deleted", deleted)
    except Exception as exc:
        _on_failure("nightly_fmp_ratios_cleanup", exc)
        raise
