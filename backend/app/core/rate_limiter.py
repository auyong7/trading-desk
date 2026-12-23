"""
Redis-based API call rate limiter.

Tracks calls per provider per 60-second sliding window using an atomic
Redis counter with 61-second TTL. Callers check before making API requests.

Usage:
    from app.core.rate_limiter import check_rate_limit, record_api_call

    if not check_rate_limit("polygon", max_per_minute=5):
        raise Exception("Polygon rate limit reached")
    record_api_call("polygon")
"""
import logging

from app.core.redis_client import redis_client

logger = logging.getLogger(__name__)

_CONSUME_RATE_LIMIT_LUA = """
local count = redis.call('INCR', KEYS[1])
if count == 1 then redis.call('EXPIRE', KEYS[1], ARGV[1]) end
if count > tonumber(ARGV[2]) then return 0 end
return 1
"""


def _key(provider: str) -> str:
    return f"rate_limit:{provider}"


def get_call_count(provider: str) -> int:
    """Return the number of API calls made in the current 60-second window."""
    raw = redis_client.get(_key(provider))
    return int(raw) if raw else 0


def record_api_call(provider: str) -> int:
    """
    Increment the call counter for provider. Sets a 61-second TTL on first call.
    Returns the new count.
    """
    key = _key(provider)
    count = redis_client.incr(key)
    if count == 1:
        redis_client.expire(key, 61)
    return count


def check_rate_limit(provider: str, max_per_minute: int) -> bool:
    """Return True if the provider has capacity remaining (count < max_per_minute)."""
    return get_call_count(provider) < max_per_minute


def consume_rate_limit(provider: str, max_per_minute: int) -> bool:
    """Atomically reserve one request slot in the current rate window."""
    return bool(redis_client.eval(
        _CONSUME_RATE_LIMIT_LUA, 1, _key(provider), 61, max_per_minute,
    ))


def reset_rate_limit(provider: str) -> None:
    """Delete the counter (for testing or manual override)."""
    redis_client.delete(_key(provider))


def _daily_key(provider: str) -> str:
    from datetime import datetime, timezone
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return f"rate_limit_daily:{provider}:{day}"


def get_daily_call_count(provider: str) -> int:
    """Return the number of API calls made in the current UTC day."""
    raw = redis_client.get(_daily_key(provider))
    return int(raw) if raw else 0


def record_daily_api_call(provider: str) -> int:
    """
    Increment the daily call counter for provider. Sets a ~25h TTL on first
    call so it naturally rolls over into the next UTC day.
    """
    key = _daily_key(provider)
    count = redis_client.incr(key)
    if count == 1:
        redis_client.expire(key, 90000)
    return count


def consume_daily_limit(provider: str, max_per_day: int) -> bool:
    """Atomically reserve one request slot in the current UTC day."""
    return bool(redis_client.eval(
        _CONSUME_RATE_LIMIT_LUA, 1, _daily_key(provider), 90000, max_per_day,
    ))


def check_daily_limit(provider: str, max_per_day: int) -> bool:
    """Return True if the provider has capacity remaining in the current UTC day."""
    count = get_daily_call_count(provider)
    if count >= max_per_day:
        logger.warning("Daily API budget exhausted for %s: %d/%d calls used", provider, count, max_per_day)
        return False
    return True
