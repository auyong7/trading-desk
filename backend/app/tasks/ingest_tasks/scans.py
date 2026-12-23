"""Ingest tasks: scans."""
import asyncio
import logging

import httpx

from app.core.database import sync_engine
from app.core.redaction import redact_sensitive_data
from app.tasks.failure_handling import _on_failure
from app.worker import celery_app

logger = logging.getLogger(__name__)


# ─── New Phase 2 tasks ───────────────────────────────────────────────────────

@celery_app.task(name="app.tasks.ingest_tasks.nightly_options_chain")
def nightly_options_chain():
    """Fetch options chain snapshots for the top 100 symbols by OHLCV volume."""
    from sqlalchemy import text

    async def _run():
        from app.core.database import AsyncSessionLocal
        from app.core.watchlist_priority import prioritize_symbols
        from ingest.options_chain import ingest_options_chain

        async with AsyncSessionLocal() as session:
            rows = await session.execute(text("""
                SELECT symbol, SUM(volume) AS total_vol
                FROM ohlcv
                WHERE timeframe = '1d' AND time > NOW() - INTERVAL '30 days'
                GROUP BY symbol
                ORDER BY total_vol DESC NULLS LAST
                LIMIT 100
            """))
            symbols = prioritize_symbols([r[0] for r in rows.fetchall()], 100)

        for symbol in symbols:
            try:
                async with AsyncSessionLocal() as session:
                    inserted = await ingest_options_chain(symbol, session)
                    logger.debug("Options chain %s: %d rows", symbol, inserted)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 403:
                    logger.warning(
                        "Options chain ingest stopped: Polygon plan lacks options "
                        "entitlement (403 for %s); skipping remaining %d symbols",
                        symbol, len(symbols) - symbols.index(symbol) - 1,
                    )
                    break
                logger.warning("Options chain failed for %s: %s", symbol, redact_sensitive_data(exc))
            except Exception as exc:
                logger.warning("Options chain failed for %s: %s", symbol, redact_sensitive_data(exc))

    try:
        asyncio.run(_run())
        logger.info("Nightly options chain ingest complete")
    except Exception as exc:
        _on_failure("nightly_options_chain", exc)
        raise


@celery_app.task(name="app.tasks.ingest_tasks.options_flow_scan")
def options_flow_scan():
    """Detect unusual options sweeps (§5.3 smart-money signal) for the top 50
    symbols and persist them as sentiment rows."""
    from sqlalchemy import text

    from app.core.config import settings

    if not settings.POLYGON_API_KEY:
        logger.info("Options flow scan skipped: POLYGON_API_KEY not configured")
        return

    async def _run():
        from app.core.database import AsyncSessionLocal
        from app.core.watchlist_priority import prioritize_symbols
        from ingest.options_flow import ingest_options_flow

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

        for symbol in symbols:
            try:
                async with AsyncSessionLocal() as session:
                    inserted = await ingest_options_flow(symbol, session)
                    if inserted:
                        logger.info("Options flow: %d sweeps for %s", inserted, symbol)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 403:
                    logger.warning(
                        "Options flow scan stopped: Polygon plan lacks options-trades "
                        "entitlement (403 for %s); skipping remaining %d symbols",
                        symbol, len(symbols) - symbols.index(symbol) - 1,
                    )
                    break
                logger.warning("Options flow failed for %s: %s", symbol, redact_sensitive_data(exc))
            except Exception as exc:
                logger.warning("Options flow failed for %s: %s", symbol, redact_sensitive_data(exc))

    try:
        asyncio.run(_run())
        logger.info("Options flow scan complete")
    except Exception as exc:
        _on_failure("options_flow_scan", exc)
        raise


@celery_app.task(name="app.tasks.ingest_tasks.premarket_scan")
def premarket_scan():
    """Run every scan template at 6:30 AM ET (§5.6) and cache the results so
    the dashboard and /data/scan serve them instantly at the open."""
    from analysis.scanner import TEMPLATES, run_and_cache_scan
    from app.core.alerting import send_alert

    counts: dict[str, int] = {}
    try:
        for template in TEMPLATES:
            counts[template] = run_and_cache_scan(template)["count"]
        hits = {t: c for t, c in counts.items() if c}
        if hits:
            summary = ", ".join(f"{t}: {c}" for t, c in sorted(hits.items()))
            send_alert(f"Pre-market scan hits — {summary}", level="info")
        logger.info("Pre-market scan complete: %s", counts)
    except Exception as exc:
        _on_failure("premarket_scan", exc)
        raise


@celery_app.task(name="app.tasks.ingest_tasks.nightly_insider_scan")
def nightly_insider_scan():
    """Ingest Form 4 insider transactions as sentiment rows (§5.3 insider
    component) for the top 25 symbols by volume. Each symbol costs one EDGAR
    search plus one archive fetch per filing, so the universe stays small."""

    async def _run():
        from sqlalchemy import text

        from app.core.database import AsyncSessionLocal
        from app.core.watchlist_priority import prioritize_symbols
        from ingest.edgar import ingest_insider_sentiment

        async with AsyncSessionLocal() as session:
            rows = await session.execute(text("""
                SELECT symbol, SUM(volume) AS total_vol
                FROM ohlcv
                WHERE timeframe = '1d' AND time > NOW() - INTERVAL '7 days'
                GROUP BY symbol
                ORDER BY total_vol DESC NULLS LAST
                LIMIT 25
            """))
            symbols = prioritize_symbols([r[0] for r in rows.fetchall()], 25)

        for symbol in symbols:
            try:
                async with AsyncSessionLocal() as session:
                    inserted = await ingest_insider_sentiment(symbol, session)
                    if inserted:
                        logger.info("Insider scan: %d rows for %s", inserted, symbol)
            except Exception as exc:
                logger.warning("Insider scan failed for %s: %s", symbol, exc)

    try:
        asyncio.run(_run())
        logger.info("Nightly insider scan complete")
    except Exception as exc:
        _on_failure("nightly_insider_scan", exc)
        raise


@celery_app.task(name="app.tasks.ingest_tasks.evaluate_watch_alerts")
def evaluate_watch_alerts():
    """Evaluate active watchlist alerts against live prices/scores every
    5 minutes during market hours (§9.1 module 2)."""
    from app.services.watch_alerts import evaluate_alerts

    try:
        with sync_engine.begin() as conn:
            triggered = evaluate_alerts(conn)
        if triggered:
            logger.info("Watch alerts: %d triggered", triggered)
    except Exception as exc:
        _on_failure("evaluate_watch_alerts", exc)
        raise
