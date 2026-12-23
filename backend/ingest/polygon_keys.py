"""
Shared Polygon key rotation for the platform's ingest pipeline.

Unlike Alpha Vantage's per-day cap (see alpha_vantage_keys.py), Polygon's
free-tier cap (POLYGON_RATE_LIMIT_PER_MINUTE) is per-minute and tracked
separately per API key.

Two lanes draw from that per-key budget:
  - acquire_polygon_key(): the bulk/scheduled-ingest lane. Round-robins
    across both keys' "bulk" buckets, each capped at
    POLYGON_RATE_LIMIT_PER_MINUTE minus _RESERVED_PER_MINUTE, so a scheduled
    task saturating both keys for minutes at a stretch (see app/worker.py's
    task_routes comment) can never eat the slots reserved below.
  - acquire_ohlcv_ondemand_key() / acquire_news_ondemand_key(): reserved
    lanes for frontend-triggered requests (app/api/data/'s on-demand
    backfills), pinned one per key so the two on-demand paths never contend
    with each other in the common case. Each gets _RESERVED_PER_MINUTE of
    that key's cap that the bulk lane never touches. If a lane's own key is
    unconfigured, rate-limited, or otherwise can't serve, it falls back to
    borrowing the other lane's reserved slot rather than starving the
    request — a slower shared slot beats failing outright.
"""
import asyncio

from app.core.config import settings
from app.core.rate_limiter import consume_rate_limit

_KEYS = [
    ("polygon_key1", "POLYGON_API_KEY"),
    ("polygon_key2", "POLYGON_API_KEY_2"),
]
_RESERVED_PER_MINUTE = 1  # slot reserved per key for its on-demand lane


async def _acquire_with_fallback(
    primary_bucket: str, primary_key: str, primary_label: str,
    fallback_bucket: str, fallback_key: str, fallback_label: str,
    cap: int, max_wait_seconds: int,
) -> str:
    """Tries the pinned key's own reserved bucket first on every pass; only
    when that key is unconfigured or its bucket has no capacity does it try
    borrowing the other lane's reserved bucket. Only raises once neither key
    can serve at all — a rate-limited or down primary key falls back instead
    of starving the caller."""
    if not primary_key and not fallback_key:
        raise RuntimeError(
            f"Polygon on-demand {primary_label} lane: neither {primary_label} "
            f"nor {fallback_label} is configured"
        )
    for _ in range(max_wait_seconds):
        if primary_key and consume_rate_limit(primary_bucket, cap):
            return primary_key
        if fallback_key and consume_rate_limit(fallback_bucket, cap):
            return fallback_key
        await asyncio.sleep(1)
    raise RuntimeError(
        f"Polygon rate limit: no on-demand capacity for {primary_label} (primary "
        f"or {fallback_label} fallback) within {max_wait_seconds}s (cap {cap}/min)"
    )


async def acquire_polygon_key(max_wait_seconds: int = 70) -> str:
    """
    Bulk/scheduled-ingest lane. Round-robins to whichever configured key's
    bulk bucket has capacity, then claims that slot. Ingest runs in
    background tasks, so waiting beats dropping the fetch.
    """
    bulk_cap = max(0, settings.POLYGON_RATE_LIMIT_PER_MINUTE - _RESERVED_PER_MINUTE)
    for _ in range(max_wait_seconds):
        for provider, attr in _KEYS:
            key = getattr(settings, attr)
            if not key:
                continue
            bucket = f"{provider}_bulk"
            if consume_rate_limit(bucket, bulk_cap):
                return key
        await asyncio.sleep(1)
    raise RuntimeError(
        f"Polygon rate limit: no bulk capacity within {max_wait_seconds}s "
        f"(cap {bulk_cap}/min per key)"
    )


async def acquire_ohlcv_ondemand_key(max_wait_seconds: int = 70) -> str:
    """
    Reserved lane for the frontend-triggered /data/ohlcv backfill
    (app/api/data/) — prefers POLYGON_API_KEY's own reserved slot so a
    symbol page view normally never contends with the news lane, but falls
    back to borrowing POLYGON_API_KEY_2's reserved slot if key 1 is
    unconfigured or rate-limited, so one dead/throttled key can't starve
    on-demand OHLCV backfills outright.
    """
    return await _acquire_with_fallback(
        "polygon_key1_ondemand_ohlcv", settings.POLYGON_API_KEY, "POLYGON_API_KEY",
        "polygon_key2_ondemand_news", settings.POLYGON_API_KEY_2, "POLYGON_API_KEY_2",
        _RESERVED_PER_MINUTE, max_wait_seconds,
    )


async def acquire_news_ondemand_key(max_wait_seconds: int = 70) -> str:
    """
    Reserved lane for the frontend-triggered /data/sentiment news backfill
    (app/api/data/) — prefers POLYGON_API_KEY_2's own reserved slot, but
    falls back to borrowing POLYGON_API_KEY's reserved slot if key 2 is
    unconfigured or rate-limited, so one dead/throttled key can't starve
    on-demand news backfills outright.
    """
    return await _acquire_with_fallback(
        "polygon_key2_ondemand_news", settings.POLYGON_API_KEY_2, "POLYGON_API_KEY_2",
        "polygon_key1_ondemand_ohlcv", settings.POLYGON_API_KEY, "POLYGON_API_KEY",
        _RESERVED_PER_MINUTE, max_wait_seconds,
    )
