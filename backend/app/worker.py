import logging
import os
import sys
from functools import lru_cache
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

from celery import Celery
from celery.schedules import crontab
from celery.signals import after_setup_logger, after_setup_task_logger, worker_ready

from app.core.config import settings

# Daily-rotating file logs for worker/beat, alongside Celery's normal console
# output — so errors/warnings from after market close can be checked back on
# without needing to have had a terminal open at the time. TimedRotatingFileHandler
# rotates at midnight *process-local* time (stdlib time.localtime, independent
# of celery_app.conf.timezone below) — this lines up with market close only
# because the platform pins the OS TZ env var to settings.TZ everywhere it
# runs (see README's Timezone section). Each process has its own file, named
# after its --hostname ("trading.log"), else "worker.log"/"beat.log"; prior
# days roll over to "worker.log.YYYY-MM-DD". The Docker image sets LOG_DIR to
# the mounted folder.
LOG_DIR = Path(os.environ.get("LOG_DIR") or Path(__file__).resolve().parent.parent.parent / "logs")
_PROCESS_NAME = next((a.removeprefix("--hostname=").split("@")[0] for a in sys.argv
                      if a.startswith("--hostname=")), "beat" if "beat" in sys.argv else "worker")


@lru_cache(maxsize=1)
def _file_handler() -> logging.Handler:
    # One handler shared by both loggers: with two on one file, the second
    # keeps writing to the previous day's file after midnight.
    LOG_DIR.mkdir(exist_ok=True)
    handler = TimedRotatingFileHandler(
        LOG_DIR / f"{_PROCESS_NAME}.log", when="midnight", backupCount=30, encoding="utf-8",
    )
    handler.suffix = "%Y-%m-%d"
    handler.setFormatter(logging.Formatter("[%(asctime)s: %(levelname)s/%(processName)s] %(message)s"))
    return handler


def _add_file_handler(logger: logging.Logger, **_kwargs) -> None:
    logger.addHandler(_file_handler())


after_setup_logger.connect(_add_file_handler)
after_setup_task_logger.connect(_add_file_handler)

celery_app = Celery(
    "trading_platform",
    broker=settings.REDIS_URL,
    backend=settings.REDIS_URL,
    include=["app.tasks.ingest_tasks", "app.tasks.ai_tasks",
             "app.tasks.execution_tasks", "app.tasks.auto_trade_tasks", "app.tasks.risk_tasks",
             "app.tasks.journal_tasks", "app.tasks.backtest_tasks"],
)

celery_app.conf.timezone = settings.TZ
celery_app.conf.broker_connection_retry_on_startup = True
# Any task that loops over many symbols through the shared Polygon rate
# limit (5/min per key on the free tier — see POLYGON_RATE_LIMIT_PER_MINUTE,
# and ingest/polygon_keys.py's acquire_polygon_key, which polygon_rest.py,
# news_sentiment.py, options_flow.py, options_chain.py, and universe.py all
# draw from — round-robining across POLYGON_API_KEY/POLYGON_API_KEY_2's
# separate Redis counters if a second key is configured) takes tens of
# minutes to hours per run. Left on the default queue, that permanently
# occupies worker slots and starves everything else sharing it — confirmed
# live: hourly_overview_priority_refresh went three scheduled ticks without
# running because no worker was ever free, leaving QQQ/VOO on a two-day-old
# close, and risk_monitor got zero successful runs on several separate days
# despite firing every minute all day. Routed to their own queue so a
# dedicated low-concurrency worker absorbs them without blocking the rest —
# see scripts/start-dev.sh's bulk worker. Add any future task here that
# loops symbols against a shared rate-limited provider; the tell is a
# for-loop over a prioritize_symbols(..., N) list wrapping an
# acquire_polygon_key (or equivalent) call.
celery_app.conf.task_routes = {
    # CPU/memory-bound simulations must never share the API/default worker.
    "app.tasks.backtest_tasks.run_backtest_job": {"queue": "backtest"},
    "app.tasks.ingest_tasks.scheduled_ohlcv_ingest": {"queue": "bulk"},
    "app.tasks.ingest_tasks.morning_historical_backfill": {"queue": "backfill"},
    "app.tasks.ingest_tasks.restate_split_history": {"queue": "backfill"},
    "app.tasks.ingest_tasks.hourly_news_sentiment": {"queue": "bulk"},
    "app.tasks.ingest_tasks.options_flow_scan": {"queue": "bulk"},
    "app.tasks.ingest_tasks.hourly_overview_priority_refresh": {"queue": "bulk"},
    "app.tasks.ingest_tasks.nightly_score_refresh": {"queue": "bulk"},
    "app.tasks.execution_tasks.pre_open_split_refresh": {"queue": "bulk"},
    # Frontend-triggered backfills (a page view is waiting on them) each wait
    # on the reserved Polygon lane, so on the default queue a burst of them
    # sat behind each other and every scheduled task — confirmed live: a new
    # symbol's page showed "no data" for many minutes. Own queue + worker.
    "app.tasks.ingest_tasks.ondemand_ohlcv_backfill": {"queue": "ondemand"},
    "app.tasks.ingest_tasks.ondemand_news_backfill": {"queue": "ondemand"},
    "app.tasks.ingest_tasks.ondemand_fundamentals_backfill": {"queue": "ondemand"},
    "app.tasks.ingest_tasks.ondemand_symbol_meta_backfill": {"queue": "ondemand"},
    # Order placement, exits, fills and halts are time-of-day sensitive. On the
    # 1 GB droplet's single shared worker, ingest jobs held every thread and
    # execute_ai_setups (09:35 ET) ran ~8 h late, after the close — confirmed
    # live 2026-11-09..12. Own queue + worker so ingest can never delay them.
    **{name: {"queue": "trading"} for name in (
        "app.tasks.ai_tasks.auto_trade_setups",
        "app.tasks.execution_tasks.execute_ai_setups",
        "app.tasks.execution_tasks.execute_noob_mode_setups",
        "app.tasks.execution_tasks.enforce_noob_mode_exits",
        "app.tasks.execution_tasks.daily_circuit_reset",
        "app.tasks.execution_tasks.sync_order_status",
        "app.tasks.execution_tasks.sync_single_order",
        "app.tasks.risk_tasks.risk_monitor",
    )},
}
celery_app.conf.beat_schedule = {
    # ── Phase 1 ──────────────────────────────────────────────────────────────
    "nightly-universe-sync": {
        "task": "app.tasks.ingest_tasks.nightly_universe_sync",
        "schedule": crontab(hour=23, minute=0),
    },
    "ohlcv-5min-ingest": {
        "task": "app.tasks.ingest_tasks.scheduled_ohlcv_ingest",
        "schedule": crontab(minute="*/5", hour="9-16", day_of_week="1-5"),
    },
    "morning-backfill": {
        "task": "app.tasks.ingest_tasks.morning_historical_backfill",
        # Every day, not just weekdays: on a Saturday, _last_completed_trading_day
        # already correctly resolves to Friday — restricting this to weekdays only
        # left Friday's close sitting unfetched for ~2.5 days until Monday 6am.
        "schedule": crontab(hour=6, minute=0),
    },
    "restate-split-history": {
        "task": "app.tasks.ingest_tasks.restate_split_history",
        "schedule": crontab(hour=4, minute=30),  # before morning-backfill uses the same budget
    },
    "hourly-overview-priority-refresh": {
        "task": "app.tasks.ingest_tasks.hourly_overview_priority_refresh",
        # Every hour, every day (not just market hours/weekdays) — cheap:
        # it no-ops once the day's symbols are already at the freshest
        # achievable bar, so off-hours runs just skip everything.
        "schedule": crontab(minute=0),
    },
    "same-day-close-backfill": {
        "task": "app.tasks.ingest_tasks.same_day_close_backfill",
        # 4:15 PM ET, after close — Alpaca (unlike Polygon) already has
        # today's own daily bar by then; see same_day_close_backfill's
        # docstring.
        "schedule": crontab(hour=16, minute=15, day_of_week="1-5"),
    },
    "nightly-macro-refresh": {
        "task": "app.tasks.ingest_tasks.nightly_macro_refresh",
        "schedule": crontab(hour=20, minute=30, day_of_week="1-5"),
    },
    "hourly-yield-refresh": {
        "task": "app.tasks.ingest_tasks.hourly_yield_refresh",
        "schedule": crontab(minute=5, day_of_week="1-5"),
    },
    "hourly-vix-refresh": {
        "task": "app.tasks.ingest_tasks.hourly_vix_refresh",
        # Every hour, every day — nightly-macro-refresh's FRED-based VIX
        # pull only runs once a day; this keeps the Overview VIX card
        # intraday-fresh via FMP's live quote in between.
        "schedule": crontab(minute=0),
    },
    "hourly-regime-refresh": {
        "task": "app.tasks.ingest_tasks.hourly_regime_refresh",
        "schedule": crontab(minute=0),
    },
    # ── Phase 2 ──────────────────────────────────────────────────────────────
    "nightly-options-chain": {
        "task": "app.tasks.ingest_tasks.nightly_options_chain",
        "schedule": crontab(hour=17, minute=30, day_of_week="1-5"),  # 5:30 PM ET after close
    },
    "hourly-news-sentiment": {
        "task": "app.tasks.ingest_tasks.hourly_news_sentiment",
        "schedule": crontab(minute=15),  # :15 past every hour
    },
    "candle-gap-detection": {
        "task": "app.tasks.ingest_tasks.detect_candle_gaps",
        "schedule": crontab(minute="*/15", hour="9-16", day_of_week="1-5"),
    },
    "feed-staleness-check": {
        "task": "app.tasks.ingest_tasks.detect_feed_staleness",
        "schedule": crontab(minute="*/2", hour="9-16", day_of_week="1-5"),
    },
    "nightly-score-refresh": {
        "task": "app.tasks.ingest_tasks.nightly_score_refresh",
        "schedule": crontab(hour=21, minute=0, day_of_week="1-5"),  # 9 PM ET after macro refresh
        "kwargs": {"chain_setups": True},  # starts auto_trade_setups when done
    },
    "weekly-company-tickers-refresh": {
        "task": "app.tasks.ingest_tasks.weekly_company_tickers_refresh",
        "schedule": crontab(hour=5, minute=0, day_of_week="0"),  # Sunday, before the nightly sector/fundamentals chain
    },
    # ── Audit roadmap P1 ─────────────────────────────────────────────────────
    "nightly-sector-refresh": {
        "task": "app.tasks.ingest_tasks.nightly_sector_refresh",
        "schedule": crontab(hour=22, minute=0),  # nightly; symbols from recent OHLCV
    },
    "nightly-fundamentals-refresh": {
        "task": "app.tasks.ingest_tasks.nightly_fundamentals_refresh",
        "schedule": crontab(hour=22, minute=15),  # after sector refresh; SEC EDGAR, no shared budget
    },
    "nightly-fmp-ratios-cleanup": {
        "task": "app.tasks.ingest_tasks.nightly_fmp_ratios_cleanup",
        "schedule": crontab(hour=22, minute=20),  # after fundamentals refresh
    },
    "hourly-social-sentiment": {
        "task": "app.tasks.ingest_tasks.hourly_social_sentiment",
        "schedule": crontab(minute=45),  # :45 past every hour (news runs at :15)
    },
    "daily-av-news-sentiment": {
        "task": "app.tasks.ingest_tasks.daily_av_news_sentiment",
        "schedule": crontab(hour=20, minute=45, day_of_week="1-5"),  # after close; shares AV's 25/day budget with the 5:30am earnings-calendar call
    },
    "hourly-marketaux-sentiment": {
        "task": "app.tasks.ingest_tasks.hourly_marketaux_sentiment",
        "schedule": crontab(minute=30),  # :30 past every hour (news at :15, apewisdom at :45)
    },
    "options-flow-scan": {
        "task": "app.tasks.ingest_tasks.options_flow_scan",
        "schedule": crontab(minute="*/30", hour="9-16", day_of_week="1-5"),
    },
    "premarket-scan": {
        "task": "app.tasks.ingest_tasks.premarket_scan",
        "schedule": crontab(hour=6, minute=30, day_of_week="1-5"),  # §5.6 pre-market run
    },
    "nightly-insider-scan": {
        "task": "app.tasks.ingest_tasks.nightly_insider_scan",
        "schedule": crontab(hour=19, minute=0, day_of_week="1-5"),  # after EDGAR filing wave
    },
    "evaluate-watch-alerts": {
        "task": "app.tasks.ingest_tasks.evaluate_watch_alerts",
        "schedule": crontab(minute="*/5", hour="9-16", day_of_week="1-5"),
    },
    # ─── Phase 5 ──────────────────────────────────────────────────────────────
    "sync-order-status": {
        "task": "app.tasks.execution_tasks.sync_order_status",
        "schedule": crontab(minute="*/2", hour="9-16", day_of_week="1-5"),
    },
    "refresh-earnings-calendar": {
        "task": "app.tasks.execution_tasks.refresh_earnings_calendar",
        "schedule": crontab(hour=5, minute=30, day_of_week="1-5"),  # feeds blackout check
    },
    "pre-open-split-refresh": {
        "task": "app.tasks.execution_tasks.pre_open_split_refresh",
        "schedule": crontab(hour=8, minute=30, day_of_week="1-5"),  # feeds the breakers' split guard
    },
    "daily-circuit-reset": {
        "task": "app.tasks.execution_tasks.daily_circuit_reset",
        "schedule": crontab(hour=9, minute=25, day_of_week="1-5"),  # pre-open
    },
    "execute-ai-setups": {
        "task": "app.tasks.execution_tasks.execute_ai_setups",
        "schedule": crontab(hour=9, minute=35, day_of_week="1-5"),  # opt-in, paper only
    },
    "execute-noob-mode-setups": {
        "task": "app.tasks.execution_tasks.execute_noob_mode_setups",
        "schedule": crontab(hour=9, minute=36, day_of_week="1-5"),  # opt-in, paper only
    },
    "enforce-noob-mode-exits": {
        "task": "app.tasks.execution_tasks.enforce_noob_mode_exits",
        "schedule": crontab(minute="*/15", hour="9-16", day_of_week="1-5"),  # paper only
    },
    # ─── Phase 7 ──────────────────────────────────────────────────────────────
    "risk-monitor": {
        "task": "app.tasks.risk_tasks.risk_monitor",
        "schedule": crontab(minute="*", hour="9-16", day_of_week="1-5"),  # 60s loop; task gates on 9:30-16 ET
    },
    # ─── Phase 8 ──────────────────────────────────────────────────────────────
    "nightly-journal-sync": {
        "task": "app.tasks.journal_tasks.nightly_journal_sync",
        "schedule": crontab(hour=20, minute=15, day_of_week="1-5"),  # after order sync settles
    },
    "weekly-performance-digest": {
        "task": "app.tasks.journal_tasks.weekly_performance_digest",
        # Monday 6 AM ET: scheduled AI jobs only run on US market days, so not Sunday
        "schedule": crontab(hour=6, minute=0, day_of_week="1"),
    },
}

# Slow bulk-queue jobs (one Polygon-rate-limited worker slot) pile up in Redis
# whenever the worker is down or still busy with the previous run, and the
# backlog survives restarts — the next start then burns hours on stale
# duplicates while the daily backfill waits behind them. Seconds until a
# queued copy is dropped unseen (~ one schedule period).
for _name, _ttl in {
    "ohlcv-5min-ingest": 300,
    "options-flow-scan": 1800,
    "hourly-overview-priority-refresh": 3600,
    "hourly-news-sentiment": 3600,
    "restate-split-history": 43200,
    # Trading jobs: after an outage, skip the missed run rather than do it late.
    "execute-ai-setups": 900,
    "execute-noob-mode-setups": 900,
    "enforce-noob-mode-exits": 900,
    "sync-order-status": 120,
    "risk-monitor": 60,
}.items():
    if _name in celery_app.conf.beat_schedule:
        celery_app.conf.beat_schedule[_name].setdefault("options", {})["expires"] = _ttl

import app.tasks.ai_tasks  # noqa: E402, F401
import app.tasks.auto_trade_tasks  # noqa: E402, F401
import app.tasks.execution_tasks  # noqa: E402, F401
import app.tasks.ingest_tasks  # noqa: E402, F401
import app.tasks.journal_tasks  # noqa: E402, F401
import app.tasks.risk_tasks  # noqa: E402, F401


@worker_ready.connect
def _run_priority_refresh_on_startup(**_kwargs) -> None:
    """Fires once, in the main worker process, right after it finishes
    booting — including after a cold start or crash restart, when
    hourly-overview-priority-refresh's next scheduled tick could be up to an
    hour away and the priority symbols (indexes, watchlist, portfolio,
    Reddit top 50) may be sitting on a stale close from before the outage."""
    celery_app.send_task("app.tasks.ingest_tasks.hourly_overview_priority_refresh")


@worker_ready.connect
def _catchup_score_refresh_on_startup(**_kwargs) -> None:
    """If this box wasn't up at nightly-score-refresh's 21:00 ET slot (a dev
    machine that isn't kept running around the clock, say), the Scanner's
    full-universe view sits on whatever was last cached — often just a
    handful of symbols that happened to get on-demand-backfilled for a
    single-symbol view — until the next scheduled run, up to a day away.

    Unlike most of this file's other tasks, nightly_score_refresh is safe to
    catch up eagerly on any restart: it's read-only (Redis score cache plus
    an `ON CONFLICT (day, symbol) DO UPDATE` upsert into score_history, so a
    same-day rerun just overwrites with an equivalent result) and has no
    time-of-day assumption baked in, unlike the order-execution/circuit-reset
    tasks. `worker_ready` fires once per worker *process*, and this box runs
    two (the `celery` and `bulk` queue workers started by start-dev.sh) — the
    short-TTL NX lock below makes sure only one of them actually dispatches
    it when both come up together.
    """
    from sqlalchemy import text

    from app.core.database import sync_engine
    from app.core.redis_client import redis_client

    with sync_engine.connect() as conn:
        ran_today = conn.execute(
            text("SELECT 1 FROM score_history WHERE day = CURRENT_DATE LIMIT 1")
        ).fetchone()
    if ran_today:
        return
    if redis_client.set("score_refresh_catchup_claimed", "1", nx=True, ex=120):
        celery_app.send_task("app.tasks.ingest_tasks.nightly_score_refresh")


@worker_ready.connect
def _catchup_light_refreshes_on_startup(**_kwargs) -> None:
    """Brings the cheap hourly feeds (VIX, treasury yields, regime, news,
    social/Marketaux sentiment) current on every start instead of waiting up
    to an hour for the next tick. All are idempotent upserts/overwrites with
    no time-of-day assumptions. Deliberately excludes the nightly/daily-cap
    jobs (Alpha Vantage's 25/day, fundamentals, options). start-dev.sh runs
    several workers, so a short NX lock makes only one dispatch."""
    from celery import chain

    from app.core.redis_client import redis_client

    if not redis_client.set("light_refresh_catchup_claimed", "1", nx=True, ex=120):
        return
    p = "app.tasks.ingest_tasks."
    # Regime reads VIX/yields, so run it after them.
    chain(
        celery_app.signature(p + "hourly_vix_refresh", immutable=True),
        celery_app.signature(p + "hourly_yield_refresh", immutable=True),
        celery_app.signature(p + "hourly_regime_refresh", immutable=True),
    ).apply_async()
    for name in ("hourly_news_sentiment", "hourly_social_sentiment", "hourly_marketaux_sentiment"):
        celery_app.send_task(p + name)
