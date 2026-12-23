"""
Shared Celery task-failure handling: push a dead-letter record to Redis and
send an alert. Deliberately has no dependency on app.worker/celery_app —
ingest_tasks.py, ai_tasks.py, execution_tasks.py, risk_tasks.py, and
journal_tasks.py all import _on_failure from here. That used to live in
ingest_tasks.py itself, which every other task module imported it from at
module level; since ingest_tasks.py also imports celery_app from app.worker
(to register its own @celery_app.task decorators), and app.worker imports
all task modules at the bottom of its own file to register them, whichever
of those task modules happened to be imported *first* in a fresh process
determined whether the cycle resolved cleanly or raised "cannot import name
'_on_failure' from partially initialized module" — harmless in production
(the real Celery entry point is app.worker, which always resolves it), but
fragile for anything that imports a task module directly first (e.g.
`pytest tests/test_ingest_tasks.py` in isolation, or a different test
collection order). Extracting the shared helper here removes the cycle
entirely rather than depending on import order to paper over it.
"""
import json
import logging
import time

from app.core.redaction import redact_sensitive_data

logger = logging.getLogger(__name__)

_DLQ_KEY = "celery:dlq"
_DLQ_MAX = 500  # cap dead-letter list size


def _push_dlq(task_name: str, exc: Exception, args: tuple, kwargs: dict) -> None:
    """Push a failed task record to the Redis dead-letter list."""
    from app.core.redis_client import redis_client
    entry = json.dumps({
        "task": task_name,
        "error": redact_sensitive_data(exc),
        "args": list(args),
        "kwargs": kwargs,
        "ts": time.time(),
    })
    redis_client.lpush(_DLQ_KEY, entry)
    redis_client.ltrim(_DLQ_KEY, 0, _DLQ_MAX - 1)


def _on_failure(task_name: str, exc: Exception, alert_msg: str | None = None) -> None:
    from app.core.alerting import send_alert
    try:
        _push_dlq(task_name, exc, (), {})
    except Exception:  # Redis down or full: the alert matters more
        logger.exception("Could not record the failure of %s", task_name)
    msg = alert_msg or f"{task_name} failed: {redact_sensitive_data(exc)}"
    send_alert(msg, level="error")
