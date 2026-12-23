"""
Phase 8 journal tasks: nightly auto-journal sync from the orders audit trail
and the Monday-morning AI performance digest (cached + webhook-delivered).
"""
import json
import logging
from datetime import datetime, timezone

from app.core.redaction import redact_sensitive_data
from app.tasks.failure_handling import _on_failure
from app.worker import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(name="app.tasks.journal_tasks.nightly_journal_sync")
def nightly_journal_sync():
    """FIFO-pair the day's filled orders into journal trades (idempotent)."""
    import asyncio

    from app.core.database import sync_engine
    from execution.broker import broker_enabled
    from ingest.splits import refresh_traded_splits
    from journal.builder import sync_trades
    if broker_enabled():
        try:
            # fills placed outside the platform (or missed legs) — without
            # them FIFO pairing drops sells as unmatched
            from datetime import timedelta

            from execution.broker import AlpacaBroker
            from execution.reconcile import backfill_filled_orders
            backfill_filled_orders(AlpacaBroker(),
                                   after=datetime.now(timezone.utc) - timedelta(days=7))
        except Exception as exc:
            from app.core.alerting import send_alert
            send_alert(f"Broker fill backfill failed, journaling local orders only: "
                       f"{redact_sensitive_data(exc)}", level="warning")
    try:
        # best-effort: a Polygon outage shouldn't block journaling; pairing
        # then uses whatever splits are already stored
        asyncio.run(refresh_traded_splits(sync_engine))
    except Exception as exc:
        logger.warning("Split refresh failed, journaling with stored splits: %s", exc)
    try:
        with sync_engine.begin() as conn:
            created = sync_trades(conn)
        logger.info("Journal sync: %d new trade(s)", created)
        return created
    except Exception as exc:
        _on_failure("nightly_journal_sync", exc)
        raise


@celery_app.task(name="app.tasks.journal_tasks.weekly_performance_digest")
def weekly_performance_digest(manual: bool = False, user_email: str | None = None):
    """Weekly (Monday 06:00 ET) §11.4 digest over the whole journal → Redis cache + webhook."""
    from ai.base import ai_enabled, get_analyst
    if not ai_enabled():
        logger.info("weekly_performance_digest skipped: ANTHROPIC_API_KEY not configured")
        return
    if not manual:
        from app.core import market_calendar
        today = market_calendar.eastern_today()
        if not market_calendar.is_market_day(today):
            logger.info("weekly_performance_digest skipped: %s is not a US market day", today)
            return
        from app.core.system_settings import get_effective_bool
        if not get_effective_bool("AI_JOB_WEEKLY_DIGEST_ENABLED"):
            logger.info("weekly_performance_digest skipped: AI_JOB_WEEKLY_DIGEST_ENABLED is disabled")
            return

    from app.core.alerting import send_alert
    from app.core.redis_client import redis_client
    from journal import analytics as journal_analytics
    from journal.repository import DIGEST_KEY, DIGEST_TTL, load_trades

    trades = load_trades()
    if not trades:
        logger.info("weekly_performance_digest skipped: no journaled trades")
        return
    try:
        stats = journal_analytics.overall_stats(trades)
        slices = {d: journal_analytics.slice_pnl(trades, d)
                  for d in journal_analytics.DIMENSIONS}
        findings = journal_analytics.edge_report(trades)["findings"]
        analyst = get_analyst(user_email=user_email if manual else None,
                               source="manual_run" if manual else "celery_beat")
        digest = analyst.weekly_digest(stats, slices, findings)
        payload = {"digest": digest, "stats": stats,
                   "generated_at": datetime.now(timezone.utc).isoformat()}
        redis_client.setex(DIGEST_KEY, DIGEST_TTL, json.dumps(payload))
        send_alert(
            f"Weekly performance digest ready — {stats['num_trades']} trades, "
            f"win rate {stats['win_rate_pct']}%, total P&L ${stats['total_pnl']:,}",
            level="info")
        logger.info("Weekly digest generated over %d trades", stats["num_trades"])
    except Exception as exc:
        _on_failure("weekly_performance_digest", exc)
        raise
