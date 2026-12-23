"""/data endpoints: _backfill."""
import asyncio
import logging
from datetime import date

from fastapi import APIRouter
from sqlalchemy import text

from app.core.config import settings
from app.core.database import sync_engine
from app.core.market_calendar import eastern_today, last_completed_trading_day
from app.core.redis_client import redis_client

router = APIRouter()
logger = logging.getLogger(__name__)


# How far back to backfill on first view of a symbol the scheduled ingest
# hasn't reached yet — one Polygon range call covers the whole window.
_ON_DEMAND_LOOKBACK_DAYS = {"1d": 365, "1h": 60, "5m": 10, "1m": 5}


_SCORE_RETRY_SECONDS = 60  # short retry for a symbol with no OHLCV to score yet
_BACKFILL_COOLDOWN_SECONDS = 3600  # don't retry a bad/delisted symbol every page view
_SCORE_MAX_FAILURES = 3  # compute errors per cooldown window before we stop releasing it


def _polygon_ondemand_available() -> bool:
    """True if either Polygon key is configured. ingest/polygon_keys.py's
    on-demand lanes each prefer their own pinned key but fall back to
    borrowing the other lane's reserved slot, so either key alone is enough
    to serve an on-demand OHLCV or news backfill — gating on just the
    lane's usual key would refuse to even try the fallback."""
    return bool(settings.POLYGON_API_KEY or settings.POLYGON_API_KEY_2)


# hourly_news_sentiment (app/tasks/ingest_tasks/) refreshes every hour, so
# treat a symbol with no polygon_news row newer than this as needing an
# on-demand refresh attempt.
_NEWS_STALE_HOURS = 24


# The symbol-meta backfill tries SEC EDGAR first (ingest/sectors.py) and only
# falls back to FMP — never Polygon — for symbols SEC has no CIK for, so it
# never competes with the often-saturated Polygon 5-calls/minute budget. It
# still runs as a FastAPI background task (see symbols.get_symbol_meta) rather than
# inline in the request, so neither lookup adds to response latency. A
# failure (SEC lookup error, or FMP's shared daily budget exhausted) is
# usually transient, not a confirmed-absent symbol, so it gets a short retry
# cooldown instead of the full hour used for other on-demand backfills.
_SYMBOL_META_RETRY_COOLDOWN_SECONDS = 60


# The scheduled ingest tasks only ever append one day's bar at a time for
# whichever symbols made that day's top-500 cut, so a symbol that drops out
# of the cut for a while ends up with a handful of stray rows rather than
# zero — which used to defeat the "rows empty" check below and leave it
# permanently short of real history. Treat "too few rows to be useful" the
# same as "no rows" so the full-window backfill still kicks in.
_MIN_ROWS_BEFORE_ON_DEMAND_BACKFILL = 10


def _eastern_today() -> date:
    return eastern_today()


def _last_completed_trading_day(today: date) -> date:
    return last_completed_trading_day(today)


def _dispatch_ondemand_backfill(task, *args, release_keys: list[str] | None = None) -> None:
    """Best-effort enqueue for an on-demand backfill Celery task. Unlike
    FastAPI's BackgroundTasks.add_task (which never raises at registration
    time — only the task's own later execution could fail), `.delay()` does
    real network I/O to the broker and can raise immediately (e.g. Redis
    briefly unreachable). That must not turn into a 500 on the request it's
    attached to — the cooldown reservation already claimed by the caller
    is released (release_keys) so a later page view/poll can retry instead of
    waiting out the full cooldown."""
    try:
        task.delay(*args)
    except Exception as exc:
        logger.warning("Failed to enqueue on-demand backfill %s%r: %s", task.name, args, exc)
        try:
            if release_keys:
                redis_client.delete(*release_keys)
        except Exception:
            logger.warning("Could not release backfill cooldown %s", release_keys)


def _reserve_cooldown(key: str, ttl_seconds: int) -> bool:
    """Atomically claim a cooldown slot (SET NX EX); only the one caller that
    wins the write should dispatch the backfill. The plain GET first is a
    cheap read-only fast path for the common already-cooling-down case."""
    if redis_client.get(key):
        return False
    return bool(redis_client.set(key, "1", nx=True, ex=ttl_seconds))


def _try_reserve_ohlcv_backfill(symbol: str, timeframe: str) -> bool:
    """Fast, synchronous (no network) check: is an on-demand OHLCV backfill
    worth dispatching for this symbol right now? Sets the cooldown key
    immediately, before the slow Polygon fetch even starts, so concurrent
    requests for the same symbol don't each queue their own background
    fetch."""
    if not _polygon_ondemand_available():
        return False
    cooldown_key = f"ohlcv_backfill_tried:{symbol}:{timeframe}"
    return _reserve_cooldown(cooldown_key, _BACKFILL_COOLDOWN_SECONDS)


def _try_reserve_news_backfill(symbol: str) -> bool:
    """Mirrors _try_reserve_ohlcv_backfill for the on-demand news lane."""
    if not _polygon_ondemand_available():
        return False
    cooldown_key = f"news_backfill_tried:{symbol}"
    return _reserve_cooldown(cooldown_key, _BACKFILL_COOLDOWN_SECONDS)


def _try_reserve_fundamentals_backfill(symbol: str) -> bool:
    """Fast, synchronous (no network) check mirroring
    _try_reserve_ohlcv_backfill: reserves the retry-cooldown slot upfront so
    concurrent requests for the same symbol don't each queue their own
    background fetch. No API key gate — EDGAR needs none."""
    cooldown_key = f"fundamentals_backfill_tried:{symbol}"
    return _reserve_cooldown(cooldown_key, _BACKFILL_COOLDOWN_SECONDS)


async def _backfill_missing_fmp_ratios(symbol: str) -> None:
    """Fetch FMP's pe_ratio/ev_ebitda/eps_beat_pct for a symbol not yet
    cached today. ingest.fmp_ratios caches one row per (symbol, day), so
    this is a cheap DB read on every view after the first each day.
    Cooldown-gated like the other on-demand backfills so a bad symbol or an
    exhausted daily FMP budget isn't retried on every page view.

    Unlike the other on-demand backfills (see app/tasks/ingest_tasks/'s
    ondemand_* Celery tasks), this one stays inline rather than fire-and-
    forget: fundamentals.get_fundamentals wants to merge freshly-fetched ratios into the
    response it's about to return, not just kick off a background job the
    client polls for later. Awaited directly by fundamentals.get_fundamentals (itself
    async) on the app's event loop — no asyncio.run() of its own — matches
    the precedent already used elsewhere for a brief inline DB round trip
    (see app/api/auth.py's upload_avatar), and avoids the exact cross-loop
    hang the ondemand_* Celery tasks were introduced to fix."""
    if not settings.FMP_API_KEY:
        return
    cooldown_key = f"fmp_ratios_backfill_tried:{symbol}"
    if not _reserve_cooldown(cooldown_key, _BACKFILL_COOLDOWN_SECONDS):
        return

    from app.core.database import FastAPISessionLocal
    from ingest.fmp_ratios import ingest_fmp_ratios

    try:
        async with FastAPISessionLocal() as session:
            await ingest_fmp_ratios(symbol, session)
    except Exception as exc:
        logger.warning("On-demand FMP ratios backfill failed for %s: %s", symbol, exc)


def _fmp_ratios_today(symbol: str) -> dict | None:
    """Read-only lookup of today's cached FMP ratios row, if any."""
    sql = text("""
        SELECT pe_ratio, ev_ebitda, eps_estimate, eps_beat_pct
        FROM fmp_ratios_cache WHERE symbol = :symbol AND day = CURRENT_DATE
    """)
    with sync_engine.connect() as conn:
        row = conn.execute(sql, {"symbol": symbol}).fetchone()
    if row is None:
        return None
    return {"pe_ratio": row[0], "ev_ebitda": row[1], "eps_estimate": row[2], "eps_beat_pct": row[3]}


def _try_reserve_symbol_meta_backfill(symbol: str) -> bool:
    """Fast, synchronous (no network) check mirroring
    _try_reserve_ohlcv_backfill: reserves the retry-cooldown slot upfront so
    concurrent requests for the same never-before-seen symbol don't each
    queue their own background fetch. A successful fetch makes the cooldown
    moot anyway — the next request finds the row populated and never gets
    here — so reserving unconditionally (rather than only after a failure)
    costs nothing. No POLYGON_API_KEY gate: the backfill itself tries SEC
    EDGAR first (see ingest/sectors.py), which needs no key."""
    cooldown_key = f"symbol_meta_backfill_tried:{symbol}"
    return _reserve_cooldown(cooldown_key, _SYMBOL_META_RETRY_COOLDOWN_SECONDS)


# ─── Screener ────────────────────────────────────────────────────────────────

def _backfill_missing_scores(symbols: list[str], regime: str) -> None:
    """On-demand compute-and-cache for requested symbols whose score isn't
    cached yet, instead of waiting for the nightly batch refresh (whose
    Redis cache — 26h TTL, no other durable store — is gone the moment
    Redis restarts). Pure internal computation (OHLCV/fundamentals/
    sentiment already in the DB): no external API calls, so no rate-limit
    or plan concerns. Cooldown-gated per symbol so a permanently
    unscoreable symbol (no OHLCV yet) isn't recomputed on every request."""
    from analysis.score_engine import compute_and_cache_score

    to_compute = []
    for symbol in symbols:
        if redis_client.get(f"score:{symbol}") is not None:
            continue
        if _reserve_cooldown(f"score_backfill_tried:{symbol}", _BACKFILL_COOLDOWN_SECONDS):
            to_compute.append(symbol)
    if not to_compute:
        return

    async def _run():
        for symbol in to_compute:
            cooldown_key = f"score_backfill_tried:{symbol}"
            try:
                score = await compute_and_cache_score(symbol, regime)
            except Exception as exc:
                logger.warning("On-demand score compute failed for %s: %s", symbol, exc)
                failures_key = f"score_backfill_failures:{symbol}"
                failures = redis_client.incr(failures_key)
                redis_client.expire(failures_key, _BACKFILL_COOLDOWN_SECONDS)
                if failures < _SCORE_MAX_FAILURES:
                    redis_client.delete(cooldown_key)  # transient: allow the next poll to retry
                continue
            if score is None:
                # No OHLCV yet (its own backfill may land any moment): retry
                # soon rather than blocking for the full cooldown.
                redis_client.expire(cooldown_key, _SCORE_RETRY_SECONDS)

    asyncio.run(_run())
