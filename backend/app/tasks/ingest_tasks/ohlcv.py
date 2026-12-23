"""Ingest tasks: ohlcv."""
import asyncio
import logging
from datetime import date, datetime
from datetime import time as dt_time
from zoneinfo import ZoneInfo

import httpx

from app.core.config import settings
from app.core.database import sync_engine
from app.core.market_calendar import eastern_today, is_market_day, last_completed_trading_day
from app.tasks.ingest_tasks import sentiment
from app.worker import celery_app

logger = logging.getLogger(__name__)


def _eastern_today() -> date:
    return eastern_today()


def _last_completed_trading_day(today: date) -> date:
    return last_completed_trading_day(today)


# ─── Existing tasks ──────────────────────────────────────────────────────────

@celery_app.task(name="app.tasks.ingest_tasks.nightly_universe_sync")
def nightly_universe_sync():
    from sqlalchemy.orm import Session

    from app.tasks.failure_handling import _on_failure
    from ingest.universe import sync_universe
    try:
        with Session(sync_engine) as session:
            asyncio.run(sync_universe(session))
    except Exception as exc:
        _on_failure("nightly_universe_sync", exc)
        raise
    logger.info("Universe sync complete")


@celery_app.task(name="app.tasks.ingest_tasks.scheduled_ohlcv_ingest")
def scheduled_ohlcv_ingest():
    from sqlalchemy.orm import Session

    from ingest.polygon_rest import backfill_symbol
    from ingest.universe import get_tradeable_universe

    today = _eastern_today()
    last_trading_day = _last_completed_trading_day(today)

    async def _run():
        from app.core.database import AsyncSessionLocal
        from app.core.watchlist_priority import prioritize_symbols
        with Session(sync_engine) as sync_sess:
            symbols = prioritize_symbols(get_tradeable_universe(today, sync_sess), 500)
        # One client for the whole batch (audit §4.7): reused across every
        # symbol in this run instead of opening a fresh connection each
        # time. Never shared past this asyncio.run() call.
        async with httpx.AsyncClient(timeout=30) as client:
            for symbol in symbols:
                try:
                    async with AsyncSessionLocal() as session:
                        await backfill_symbol(symbol, "5m", last_trading_day, last_trading_day,
                                              session, client=client)
                except Exception as exc:
                    logger.warning("Failed to ingest %s: %s", symbol, exc)

    asyncio.run(_run())


@celery_app.task(name="app.tasks.ingest_tasks.morning_historical_backfill")
def morning_historical_backfill():
    """Runs every day (not just weekdays — see worker.py's beat_schedule):
    on a Saturday, _last_completed_trading_day already correctly resolves
    to Friday, but with the old weekday-only schedule nothing ran again
    until Monday, sitting on Friday's close for ~2.5 days after it was
    already fetchable."""
    from sqlalchemy.orm import Session

    from ingest.polygon_rest import backfill_symbol
    from ingest.universe import get_tradeable_universe

    today = _eastern_today()
    last_trading_day = _last_completed_trading_day(today)

    async def _run():
        from app.core.database import AsyncSessionLocal
        from app.core.watchlist_priority import prioritize_symbols
        with Session(sync_engine) as sync_sess:
            symbols = prioritize_symbols(get_tradeable_universe(today, sync_sess), 500)
        async with httpx.AsyncClient(timeout=30) as client:
            for symbol in symbols:
                try:
                    async with AsyncSessionLocal() as session:
                        await backfill_symbol(symbol, "1d", last_trading_day, last_trading_day,
                                              session, client=client)
                except Exception as exc:
                    logger.warning("Morning backfill failed for %s: %s", symbol, exc)

    asyncio.run(_run())
    logger.info("Morning historical backfill complete")


@celery_app.task(name="app.tasks.ingest_tasks.restate_split_history")
def restate_split_history():
    """Find new splits and fetch the affected symbols' stored history again."""
    from app.tasks.failure_handling import _on_failure
    from ingest import splits

    today = _eastern_today()

    async def _run() -> int:
        await splits.discover_splits(sync_engine, today)
        return await splits.restate_split_history(sync_engine, today)

    try:
        done = asyncio.run(_run())
    except Exception as exc:
        _on_failure("restate_split_history", exc)
        raise
    logger.info("Split history restated for %d symbol(s)", done)


# Mirrors frontend/src/pages/Overview.tsx's INDICES + SECTOR_ETFS — the fixed
# symbol set every Overview page load reads regardless of any user's
# watchlist, so it needs its own priority independent of
# app.core.watchlist_priority (which only covers user-added watchlist
# symbols). Keep in sync if that frontend list changes.
_OVERVIEW_SYMBOLS = frozenset({
    "QQQ", "SPY", "VOO",
    "XLK", "XLF", "XLE", "XLV", "XLI", "XLP", "XLY", "XLU", "XLB", "XLRE", "XLC",
})


# Named first in hourly_overview_priority_refresh's priority order — pulled
# out of _OVERVIEW_SYMBOLS so the three headline indexes always lead the
# fixed set, ahead of the sector ETFs.
_CORE_INDEX_SYMBOLS = ("QQQ", "SPY", "VOO")


def _has_fresh_daily_bar(symbol: str, last_trading_day: date) -> bool:
    from sqlalchemy import text
    with sync_engine.connect() as conn:
        latest = conn.execute(
            text("SELECT MAX(time) FROM ohlcv WHERE symbol = :s AND timeframe = '1d'"),
            {"s": symbol},
        ).scalar()
    return latest is not None and latest.date() >= last_trading_day


def _get_portfolio_symbols() -> set[str]:
    """Live broker positions — there's no local positions table (the broker
    is the source of truth), so this calls Alpaca directly. Empty, not an
    error, when broker creds aren't configured or the call fails."""
    from execution.broker import broker_enabled
    if not broker_enabled():
        return set()
    try:
        from execution.broker import AlpacaBroker
        return {p["symbol"] for p in AlpacaBroker().get_positions()}
    except Exception as exc:
        logger.warning("Could not fetch portfolio positions for priority refresh: %s", exc)
        return set()


def _dedupe_ordered(*groups) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for group in groups:
        for symbol in group:
            if symbol not in seen:
                seen.add(symbol)
                ordered.append(symbol)
    return ordered


@celery_app.task(name="app.tasks.ingest_tasks.hourly_overview_priority_refresh")
def hourly_overview_priority_refresh():
    """Keeps the highest-attention symbols at the freshest achievable price
    at least once an hour, and once at process startup (see worker.py's
    worker_ready hook) — independent of where they'd otherwise sit in the
    13k+-symbol universe's stalest-first catch-up queue
    (scheduled_ohlcv_ingest / morning_historical_backfill, which only run
    once a day for daily bars). Priority order: the three headline indexes,
    then the rest of the fixed Overview set (sector ETFs), then every user's
    watchlist, then live portfolio positions, then the top 50
    Reddit-mentioned tickers — each tier deduped against the ones before it,
    so a symbol in two tiers is only ever fetched once, at its highest tier.
    Symbols further down the universe stay on the daily/5-minute catch-up
    tasks; this task doesn't attempt them.

    Two sources, cheapest-and-freshest first: one Alpaca call covering the
    whole priority list's *today* bar (same-day placeholder, no-ops outside
    market hours or before Alpaca has it — see ingest.alpaca_rest), then a
    per-symbol Polygon backfill of the last completed trading day for
    whichever symbols still don't have a fresh bar after that (rate-limited,
    so this is the expensive part — the priority order determines who gets
    caught up first). ohlcv_store.upsert_bars's source-aware conflict guard
    means Polygon's official close always wins over Alpaca's placeholder
    once both are in, regardless of which one lands first."""
    from app.core.watchlist_priority import get_priority_symbols
    from ingest.alpaca_rest import fetch_daily_bars
    from ingest.polygon_rest import backfill_symbol

    today = _eastern_today()
    last_trading_day = _last_completed_trading_day(today)

    async def _run():
        from app.core.database import AsyncSessionLocal

        reddit_top = await sentiment._get_reddit_top_symbols(50)
        symbols = _dedupe_ordered(
            _CORE_INDEX_SYMBOLS,
            sorted(_OVERVIEW_SYMBOLS - set(_CORE_INDEX_SYMBOLS)),
            sorted(get_priority_symbols()),
            sorted(_get_portfolio_symbols()),
            reddit_top,
        )

        async with AsyncSessionLocal() as session:
            try:
                await fetch_daily_bars(symbols, today, session)
            except Exception as exc:
                logger.warning("Same-day Alpaca fetch failed in priority refresh: %s", exc)

        stale = [s for s in symbols if not _has_fresh_daily_bar(s, last_trading_day)]
        async with httpx.AsyncClient(timeout=30) as client:
            for symbol in stale:
                try:
                    async with AsyncSessionLocal() as session:
                        await backfill_symbol(symbol, "1d", last_trading_day, last_trading_day,
                                              session, client=client)
                except Exception as exc:
                    logger.warning("Hourly priority refresh failed for %s: %s", symbol, exc)

        logger.info(
            "Hourly priority refresh complete: %d symbols, %d needed a Polygon backfill",
            len(symbols), len(stale),
        )

    asyncio.run(_run())


@celery_app.task(name="app.tasks.ingest_tasks.same_day_close_backfill")
def same_day_close_backfill():
    """Fills today's own daily close for the Overview/watchlist priority set
    right after the market closes, via Alpaca — Polygon can't deliver it
    until tomorrow morning (see _last_completed_trading_day). This is a
    same-day placeholder only: tomorrow's morning-backfill/hourly-overview
    refresh re-fetches this same date from Polygon once it's fetchable, and
    ingest.ohlcv_store.upsert_bars's on-conflict-update means that official
    consolidated close overwrites Alpaca's IEX-based approximation rather
    than sitting behind it forever."""
    from app.core.watchlist_priority import get_priority_symbols
    from ingest.alpaca_rest import fetch_daily_bars

    today = _eastern_today()
    symbols = sorted(_OVERVIEW_SYMBOLS | get_priority_symbols())

    async def _run():
        from app.core.database import AsyncSessionLocal
        async with AsyncSessionLocal() as session:
            return await fetch_daily_bars(symbols, today, session)

    try:
        count = asyncio.run(_run())
    except Exception as exc:
        logger.warning("Same-day close backfill failed: %s", exc)
        return
    logger.info("Same-day close backfill complete: %d bars for %d symbols", count, len(symbols))


@celery_app.task(name="app.tasks.ingest_tasks.detect_candle_gaps")
def detect_candle_gaps():
    """Alert, at most once a day, on watchlist symbols whose 5m bars for the
    last completed session never arrived."""
    from app.core.alerting import send_alert
    from app.core.redis_client import redis_client
    from ingest.ohlcv_store import watchlist_symbols_missing_5m

    now_et = datetime.now(ZoneInfo(settings.TZ))
    if now_et.weekday() >= 5 or not (dt_time(9, 30) <= now_et.time() <= dt_time(16, 0)):
        logger.debug("detect_candle_gaps: outside market hours, skipping")
        return

    try:
        missing = watchlist_symbols_missing_5m(now_et)
    except Exception as exc:
        logger.error("Gap detection query failed: %s", exc)
        return

    if missing and redis_client.set(f"candle_gap_alerted:{now_et.date()}", "1", nx=True, ex=86400):
        send_alert(f"No 5m bars from the last session for {len(missing)} watchlist symbol(s): "
                   f"{', '.join(missing)}", level="warning")


@celery_app.task(name="app.tasks.ingest_tasks.detect_feed_staleness")
def detect_feed_staleness():
    """
    Detect a stalled live quote feed during market hours (trading-audit
    2026-09-05): AlpacaFeed writes a heartbeat (ingest/alpaca_websocket.py's
    _process_quote) on every quote message it processes, regardless of
    symbol. The feed only streams symbols someone has open on screen
    (ingest/feed_interest.py), so silence means a stall only while at least
    one is being watched; two silent checks in a row are required, since a
    page opened a moment ago has no quotes yet. In that case
    RiskGate.check_spread's fail-open default for missing quotes was
    silently permitting market orders with no real spread visibility until
    the trading-audit 2026-09-05 fix made that fail-closed. This can't
    detect a stall while nobody is watching; that's a known limitation.
    """
    now_et = datetime.now(ZoneInfo(settings.TZ))
    if not is_market_day(now_et.date()) or not (dt_time(9, 30) <= now_et.time() <= dt_time(16, 0)):
        return

    from execution.broker import broker_enabled
    if not broker_enabled():
        return

    from app.core.redis_client import redis_client
    from ingest.feed_interest import active_symbols
    if not active_symbols(redis_client):
        return

    if redis_client.get("feed:heartbeat:alpaca") is not None:
        return

    # Outlives the 2-minute gap to the next check, but not two of them.
    silent_key = "feed:alpaca:silent"
    if not redis_client.get(silent_key):
        redis_client.setex(silent_key, 200, "1")
        return

    dedup_key = "feed:alpaca:stale_alerted"
    if redis_client.get(dedup_key):
        return
    redis_client.setex(dedup_key, 1800, "1")  # one alert per 30 min

    from app.core.alerting import send_alert
    send_alert(
        "Live quote feed appears stalled: no heartbeat from Alpaca's WebSocket "
        "in the last 90s during market hours. RiskGate.check_spread fails "
        "closed for market orders when no quote is cached — investigate "
        "immediately.",
        level="critical",
    )
