import redis
import redis.asyncio

from app.core.config import settings

redis_client = redis.from_url(
    settings.REDIS_URL, decode_responses=True,
    socket_connect_timeout=2, socket_timeout=5,
)

# Async client for coroutine paths (e.g. the /ws/quotes push loop) so Redis
# round-trips don't block the event loop.
redis_async = redis.asyncio.from_url(
    settings.REDIS_URL, decode_responses=True,
    socket_connect_timeout=2, socket_timeout=5,
)
