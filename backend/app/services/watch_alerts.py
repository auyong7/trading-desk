"""
Watchlist alert evaluation (§9.1 module 2 / audit roadmap P2-13).

Alerts are one-shot: when the condition holds, the row is deactivated with
the triggering value recorded, and the alert fans out through send_alert
(webhook/email; SMS stays reserved for critical events per §8.6).
"""
import json
import logging
from datetime import datetime, timezone

from sqlalchemy import text

from app.core.alerting import send_alert
from app.core.redis_client import redis_client

logger = logging.getLogger(__name__)


def latest_price(conn, symbol: str) -> float | None:
    """Live quote midpoint when the WebSocket cache has one, else last close."""
    raw = redis_client.get(f"quote:{symbol}")
    if raw is not None:
        try:
            quote = json.loads(raw)
            bid, ask = float(quote["bid"]), float(quote["ask"])
            if bid > 0 and ask > 0:
                return round((bid + ask) / 2, 4)
        except (KeyError, ValueError, TypeError, json.JSONDecodeError):
            pass
    row = conn.execute(text("""
        SELECT close FROM ohlcv
        WHERE symbol = :sym AND timeframe = '1d' AND close IS NOT NULL
        ORDER BY time DESC LIMIT 1
    """), {"sym": symbol}).fetchone()
    return float(row[0]) if row and row[0] is not None else None


def latest_score(symbol: str) -> float | None:
    raw = redis_client.get(f"score:{symbol}")
    try:
        return float(raw) if raw is not None else None
    except (ValueError, TypeError):
        return None


def _condition_met(kind: str, value: float, threshold: float) -> bool:
    if kind == "price_above" or kind == "score_above":
        return value >= threshold
    if kind == "price_below" or kind == "score_below":
        return value <= threshold
    return False


def evaluate_alerts(conn) -> int:
    """Check every active alert against live data; trigger and deactivate the
    ones whose condition holds. Returns the number triggered."""
    rows = conn.execute(text("""
        SELECT id, user_email, symbol, kind, threshold FROM watch_alerts
        WHERE active ORDER BY id
    """)).fetchall()

    triggered = 0
    price_cache: dict[str, float | None] = {}
    for alert_id, user_email, symbol, kind, threshold in rows:
        if kind.startswith("price"):
            if symbol not in price_cache:
                price_cache[symbol] = latest_price(conn, symbol)
            value = price_cache[symbol]
        else:
            value = latest_score(symbol)
        if value is None:
            continue
        if not _condition_met(kind, value, float(threshold)):
            continue

        conn.execute(text("""
            UPDATE watch_alerts
            SET active = false, triggered_at = :now, triggered_value = :val
            WHERE id = :id AND active
        """), {"now": datetime.now(timezone.utc), "val": value, "id": alert_id})
        send_alert(
            f"Watchlist alert: {symbol} {kind.replace('_', ' ')} "
            f"{float(threshold):g} (now {value:g}) — set by {user_email}",
            level="warning",
        )
        triggered += 1
    return triggered
