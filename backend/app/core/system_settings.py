"""
DB-backed resolver for the six operational values (backend/app/models/
system_setting.py) that moved off .env: ANTHROPIC_API_KEY,
AI_RATE_LIMIT_PER_MINUTE, AUTO_EXECUTE_AI_SETUPS, ALPACA_API_KEY,
ALPACA_SECRET_KEY, ALPACA_PAPER. A row in system_settings always wins; the
matching settings.* env value is a defensive fallback only, so an existing
deployment doesn't break the moment the migration runs, before anyone has
opened Settings → System Settings.
"""
import time

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import sync_engine
from app.core.encryption import decrypt
from app.models.system_setting import SystemSetting

SETTING_KEYS = (
    "ANTHROPIC_API_KEY", "AI_RATE_LIMIT_PER_MINUTE", "AUTO_EXECUTE_AI_SETUPS",
    "ALPACA_API_KEY", "ALPACA_SECRET_KEY", "ALPACA_PAPER",
    "AI_PROVIDER", "OPENAI_API_KEY", "AI_MODEL",
    "AI_JOB_AUTO_TRADE_SETUPS_ENABLED", "AI_JOB_WEEKLY_DIGEST_ENABLED",
)

# Placing one order previously cost ~7 DB round-trips through
# get_effective_setting (broker_enabled() alone reads it twice). A short TTL
# cuts that down within a single request/task without meaningfully delaying
# how fast a Settings-page edit takes effect. Per-process only — writers
# (app/api/system_settings.py) call invalidate_effective_setting_cache() so
# the process that made the change sees it immediately; other processes
# (Celery worker/beat) pick it up within the TTL.
_CACHE_TTL_SECONDS = 5.0
_cache: dict[str, tuple[float, str]] = {}


def invalidate_effective_setting_cache(key: str | None = None) -> None:
    """Drop a cached value (or, with no key, everything) so the next read
    goes to the database. Call this right after writing a row directly —
    normally via PUT/DELETE /settings/system/{key}."""
    if key is None:
        _cache.clear()
    else:
        _cache.pop(key, None)


def get_effective_setting(key: str) -> str:
    cached = _cache.get(key)
    now = time.monotonic()
    if cached is not None and now - cached[0] < _CACHE_TTL_SECONDS:
        return cached[1]
    with Session(sync_engine) as session:
        row = session.execute(
            select(SystemSetting).where(SystemSetting.key == key)
        ).scalar_one_or_none()
    value = decrypt(row.encrypted_value) if row is not None else str(getattr(settings, key, ""))
    _cache[key] = (now, value)
    return value


def get_effective_bool(key: str) -> bool:
    return get_effective_setting(key).strip().lower() in ("1", "true", "yes", "on")


def get_effective_int(key: str) -> int:
    raw = get_effective_setting(key)
    try:
        return int(raw)
    except (TypeError, ValueError):
        pass
    try:
        return int(getattr(settings, key, 0) or 0)
    except (TypeError, ValueError):
        return 0
