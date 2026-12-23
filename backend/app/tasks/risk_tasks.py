"""
Phase 7 risk monitor task: the §10.1 sixty-second loop during market hours.
Skips cleanly outside market hours or without broker credentials.
"""
import logging

import httpx

from app.core.config import settings
from app.core.redaction import redact_sensitive_data
from app.tasks.failure_handling import _on_failure
from app.worker import celery_app

logger = logging.getLogger(__name__)
# httpx logs every request URL at INFO, and the heartbeat URL is a secret.
logging.getLogger("httpx").setLevel(logging.WARNING)


def _alert_settings_unreadable(exc: Exception) -> None:
    """Critical alert, at most hourly (the monitor runs every minute)."""
    from app.core.alerting import send_alert
    from app.core.redis_client import redis_client
    try:
        if not redis_client.set("risk:alerted:broker_settings", "1", nx=True, ex=3600):
            return
    except Exception:
        logger.warning("Alert dedup unavailable, alerting anyway", exc_info=True)
    send_alert(f"Broker settings can't be read, so the circuit breakers are not running: "
               f"{redact_sensitive_data(exc)}", level="critical")


def _heartbeat() -> None:
    if not settings.HEARTBEAT_URL:
        return
    try:
        httpx.get(settings.HEARTBEAT_URL, timeout=5)
    except Exception as exc:
        # Type only: the message can contain the URL, which is a secret.
        logger.warning("Heartbeat ping failed: %s", type(exc).__name__)


@celery_app.task(name="app.tasks.risk_tasks.risk_monitor")
def risk_monitor():
    """One monitor cycle: snapshot, threshold alerts, breakers, equity history."""
    from execution.broker import broker_configured
    try:
        configured = broker_configured()
    except Exception as exc:
        _alert_settings_unreadable(exc)
        raise
    if not configured:
        logger.debug("risk_monitor skipped: Alpaca credentials not configured")
        return

    from risk.monitor import run_monitor_cycle
    try:
        from execution.broker import AlpacaBroker
        broker = AlpacaBroker()
        if not broker.get_clock()["is_open"]:
            logger.debug("risk_monitor skipped: market closed")
            _heartbeat()
            return

        snapshot = run_monitor_cycle(broker)
        breached = [name for name, m in snapshot["metrics"].items() if m.get("breached")]
        logger.info("Risk monitor cycle: equity=%s breached=%s halted=%s",
                    snapshot["equity"], breached or "none", snapshot["halted"])
    except Exception as exc:
        _on_failure("risk_monitor", exc)
        raise
    _heartbeat()
