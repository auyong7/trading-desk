"""Dedicated quote-feed process: the single owner of the Alpaca WebSocket.
Run as `python -m ingest.feed_service`. Every few seconds it reconciles the
feed's subscriptions with the live interest leases API workers have recorded
(ingest/feed_interest.py), so N uvicorn workers share one upstream connection
and symbols nobody is watching get unsubscribed."""
import asyncio
import logging

from ingest.feed_interest import active_symbols

logger = logging.getLogger(__name__)

RECONCILE_INTERVAL = 2.0


async def reconcile_once(feed, redis_client) -> None:
    desired = await asyncio.to_thread(active_symbols, redis_client)
    if desired != feed._symbols:
        await feed.set_symbols(desired)
    elif desired:
        feed.ensure_started()  # e.g. credentials were configured after boot


async def run(feed=None, redis_client=None, interval: float = RECONCILE_INTERVAL) -> None:
    if feed is None:
        from ingest.alpaca_websocket import feed as default_feed
        feed = default_feed
    if redis_client is None:
        from app.core.redis_client import redis_client as default_redis
        redis_client = default_redis
    logger.info("Quote feed service started")
    while True:
        try:
            await reconcile_once(feed, redis_client)
        except Exception:
            logger.exception("Feed reconcile failed")
        await asyncio.sleep(interval)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run())
