"""Subscription refcounting between API workers and the feed service.

Each /ws/quotes connection holds a lease per symbol it watches: a member
"SYMBOL|conn_id" in one Redis ZSET scored by its expiry time. The feed
service subscribes to every symbol with at least one live lease (the refcount
is the number of leases). Connections refresh their leases while open and
release them on unsubscribe/disconnect; a crashed API worker's leases just
expire, so counts can't leak."""
import logging
import time

import redis.exceptions

logger = logging.getLogger(__name__)

KEY = "feed:interest"
LEASE_TTL = 30       # seconds a lease lives without a refresh
REFRESH_EVERY = 10   # seconds between refreshes by an open connection


def _member(symbol: str, conn_id: str) -> str:
    return f"{symbol}|{conn_id}"


async def touch(redis_async, conn_id: str, symbols) -> None:
    """Create or refresh this connection's leases. Best effort."""
    symbols = list(symbols)
    if not symbols:
        return
    expiry = time.time() + LEASE_TTL
    try:
        await redis_async.zadd(KEY, {_member(s, conn_id): expiry for s in symbols})
    except redis.exceptions.RedisError as exc:
        logger.warning("Could not record feed interest: %s", exc)


async def release(redis_async, conn_id: str, symbols) -> None:
    """Drop this connection's leases. Best effort (expiry is the backstop)."""
    members = [_member(s, conn_id) for s in symbols]
    if not members:
        return
    try:
        await redis_async.zrem(KEY, *members)
    except redis.exceptions.RedisError as exc:
        logger.warning("Could not release feed interest: %s", exc)


def active_symbols(redis_client) -> set[str]:
    """Prune expired leases and return symbols with at least one live lease."""
    redis_client.zremrangebyscore(KEY, "-inf", time.time())
    return {m.rsplit("|", 1)[0] for m in redis_client.zrange(KEY, 0, -1)}
