import json
import logging
import os
from datetime import datetime, timezone
from datetime import time as dt_time
from itertools import islice
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import text

from app.core import alerting
from app.core.auth import get_current_user
from app.core.config import settings
from app.core.database import sync_engine
from app.core.deps import get_current_user_row
from app.core.redis_client import redis_client
from app.models.user import User

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/health", tags=["health"])


def _check_db() -> bool:
    try:
        with sync_engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


def _is_market_hours() -> bool:
    """True if current time is M–F 09:30–16:00 America/New_York."""
    now_et = datetime.now(ZoneInfo(settings.TZ))
    if now_et.weekday() >= 5:
        return False
    return dt_time(9, 30) <= now_et.time() <= dt_time(16, 0)


def _detect_candle_gaps() -> list[dict]:
    """Watchlist symbols whose 5m bars for the last completed session are missing."""
    from ingest.ohlcv_store import watchlist_symbols_missing_5m
    if not _is_market_hours():
        return []
    try:
        now_et = datetime.now(ZoneInfo(settings.TZ))
        return [{"symbol": s} for s in watchlist_symbols_missing_5m(now_et)]
    except Exception as exc:
        logger.warning("Candle gap check failed: %s", exc)
        return [{"error": "gap check failed"}]  # details stay in the log, not the response


def _get_data_health_stats() -> dict:
    try:
        with sync_engine.connect() as conn:
            count = conn.execute(text(
                "SELECT COUNT(DISTINCT symbol) FROM ohlcv WHERE time > NOW() - INTERVAL '1 day'"
            )).scalar()
            last_row = conn.execute(text(
                "SELECT time FROM ohlcv ORDER BY time DESC LIMIT 1"
            )).fetchone()
    except Exception:
        count, last_row = 0, None

    feed_status = "unknown"
    try:
        # scan_iter is incremental; KEYS would block Redis on a large keyspace
        has_quote = next(redis_client.scan_iter(match="quote:*", count=100), None) is not None
        feed_status = "live" if has_quote else "down"
    except Exception:
        feed_status = "down"

    return {
        "symbols_tracked": count or 0,
        "last_ingestion": last_row[0].isoformat() if last_row and last_row[0] else None,
        "feed_status": feed_status,
        "missing_candle_alerts": _detect_candle_gaps(),
    }


@router.get("")
def health_check():
    db_ok = _check_db()
    try:
        redis_ok = redis_client.ping()
    except Exception:
        redis_ok = False

    return {
        "status": "ok" if db_ok and redis_ok else "degraded",
        "db": "ok" if db_ok else "error",
        "redis": "ok" if redis_ok else "error",
        "timestamp": datetime.now(tz=timezone.utc).isoformat(),
    }


@router.get("/data")
def data_health(_user: Annotated[str, Depends(get_current_user)]):
    # Authenticated: it runs ohlcv aggregates on every call (cheap to abuse on
    # the 1 GB droplet) and has no external consumer — /health stays public.
    return _get_data_health_stats()


# ── /health/system: admin-only operational snapshot ─────────────────────────
# Queues app.worker routes tasks to (see task_routes there) plus the default.
_CELERY_QUEUES = ("celery", "trading", "bulk", "backfill", "ondemand", "backtest")
_TASK_RESULT_SAMPLE = 300  # newest-ish result keys to inspect; results expire on their own


def _require_admin(user: Annotated[User, Depends(get_current_user_row)]) -> User:
    # Read-only status, so unlike get_current_admin_user this does not also
    # demand 2FA — it only needs to keep non-admin accounts out.
    if not user.is_admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin privileges required")
    return user


def _section(fn):
    """Run one snapshot section; a failure becomes {"error": ...} so the
    other sections still render."""
    try:
        return fn()
    except Exception as exc:
        logger.warning("system status section %s failed: %s", getattr(fn, "__name__", fn), exc)
        return {"error": str(exc)[:200] or exc.__class__.__name__}


def _read_meminfo(path: str = "/proc/meminfo") -> dict:
    # Inside a container /proc/meminfo reports the host's memory.
    kb: dict[str, int] = {}
    with open(path) as f:
        for line in f:
            key, _, rest = line.partition(":")
            kb[key] = int(rest.split()[0])
    mb = lambda k: round(kb[k] / 1024)  # noqa: E731
    return {
        "mem_total_mb": mb("MemTotal"),
        "mem_available_mb": mb("MemAvailable"),
        "swap_total_mb": mb("SwapTotal"),
        "swap_used_mb": round((kb["SwapTotal"] - kb["SwapFree"]) / 1024),
    }


def _api_section() -> dict:
    db_ok = _check_db()
    try:
        redis_ok = bool(redis_client.ping())
    except Exception:
        redis_ok = False
    return {
        "status": "ok" if db_ok and redis_ok else "degraded",
        "db": "ok" if db_ok else "error",
        "redis": "ok" if redis_ok else "error",
    }


def _celery_section() -> dict:
    from app.worker import celery_app
    inspect = celery_app.control.inspect(timeout=1.5)
    pong = inspect.ping() or {}
    if not pong:
        return {"online": 0, "workers": []}
    queues = inspect.active_queues() or {}
    active = inspect.active() or {}
    workers = [
        {
            "name": name,
            "queues": [q["name"] for q in queues.get(name, [])],
            "active_tasks": len(active.get(name, [])),
        }
        for name in sorted(pong)
    ]
    return {"online": len(workers), "workers": workers}


def _queues_section() -> dict:
    return {"depth": {q: int(redis_client.llen(q)) for q in _CELERY_QUEUES}}


def _tasks_section() -> dict:
    """Recent task outcomes from the Celery result backend (Redis). Celery
    beat itself keeps no heartbeat, so 'last task finished' is the practical
    signal that beat + a worker are both alive."""
    keys = list(islice(redis_client.scan_iter(match="celery-task-meta-*", count=200), _TASK_RESULT_SAMPLE))
    metas = []
    for raw in (redis_client.mget(keys) if keys else []):
        try:
            metas.append(json.loads(raw))
        except (TypeError, ValueError):
            continue
    finished = [m["date_done"] for m in metas if m.get("date_done")]
    failures = sorted((m for m in metas if m.get("status") == "FAILURE"),
                      key=lambda m: m.get("date_done") or "", reverse=True)
    last_failure = None
    if failures:
        res = failures[0].get("result") or {}
        msg = res.get("exc_message", "")
        last_failure = {
            "exc_type": str(res.get("exc_type", "Error")),
            "exc_message": (" ".join(map(str, msg)) if isinstance(msg, list) else str(msg))[:200],
            "date_done": failures[0].get("date_done"),
        }
    return {
        "sampled": len(metas),
        "success": sum(1 for m in metas if m.get("status") == "SUCCESS"),
        "failure": len(failures),
        "last_finished": max(finished) if finished else None,
        "last_failure": last_failure,
    }


def _host_section() -> dict:
    load = os.getloadavg()
    return {**_read_meminfo(), "load_1m": load[0], "load_5m": load[1], "load_15m": load[2]}


def _symbols_on_latest_bar() -> int:
    # "Symbols updated in the last 24 h" reads 0 overnight and whenever the newest
    # (daily) bar is older than a day, so anchor to the newest bar instead.
    with sync_engine.connect() as conn:
        return int(conn.execute(text("""
            SELECT COUNT(DISTINCT symbol) FROM ohlcv
            WHERE time > (SELECT MAX(time) FROM ohlcv) - INTERVAL '1 day'
        """)).scalar() or 0)


def _data_section() -> dict:
    return {**_get_data_health_stats(), "symbols_latest_bar": _symbols_on_latest_bar()}


@router.get("/system")
def system_status(_admin: Annotated[User, Depends(_require_admin)]) -> dict:
    return {
        "api": _section(_api_section),
        "celery": _section(_celery_section),
        "queues": _section(_queues_section),
        "tasks": _section(_tasks_section),
        "host": _section(_host_section),
        "data": _section(_data_section),
        "alerts": _section(alerting.channel_status),
        "timestamp": datetime.now(tz=timezone.utc).isoformat(),
    }


@router.post("/alerts/test")
def test_alert_channels(_admin: Annotated[User, Depends(_require_admin)]) -> dict:
    return alerting.send_test_alert()
