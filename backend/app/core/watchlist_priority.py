"""
Background-ingestion priority: symbols on any user's watchlist (the
watchlists / watchlist_symbols tables — app/models/watchlist.py) get
fetched before the broad volume/staleness-ranked scan. The priority set
itself lives in Redis (read on every ingest task run via
get_priority_symbols/prioritize_symbols); watchlist_symbols is the actual
source of truth, so restore_priority_symbols_from_db() re-derives Redis
from it — on backend startup (a Redis wipe shouldn't silently fall back to
default ordering) and after any watchlist mutation that adds or removes a
symbol (app/api/data.py).
"""
from sqlalchemy import text

from app.core.database import sync_engine
from app.core.redis_client import redis_client

_KEY = "watchlist:priority_symbols"


def _write_redis(symbols: set[str]) -> None:
    pipe = redis_client.pipeline()
    pipe.delete(_KEY)
    if symbols:
        pipe.sadd(_KEY, *symbols)
    pipe.execute()


def restore_priority_symbols_from_db() -> None:
    """(Re)derive the Redis priority set from every user's watchlist_symbols."""
    with sync_engine.connect() as conn:
        rows = conn.execute(text("SELECT DISTINCT symbol FROM watchlist_symbols")).fetchall()
    _write_redis({row[0] for row in rows})


def get_priority_symbols() -> set[str]:
    return set(redis_client.smembers(_KEY))


def prioritize_symbols(candidates: list[str], limit: int, force_include: bool = True) -> list[str]:
    """Put watchlist symbols first.

    force_include=True (default) — right for "top N by volume/activity" scans,
    which always re-fetch regardless — adds watchlist symbols even if they
    weren't in `candidates` at all (e.g. too low-volume to rank).

    force_include=False — right for "needs a refresh" selectors (already
    filtered to stale/missing rows), where forcing in an already-fresh
    watchlist symbol would just waste a re-fetch — only reorders symbols
    already present in `candidates`.
    """
    priority = get_priority_symbols()
    if not priority:
        return candidates[:limit]
    if force_include:
        ordered = list(priority) + [s for s in candidates if s not in priority]
    else:
        ordered = ([s for s in candidates if s in priority]
                   + [s for s in candidates if s not in priority])
    return ordered[:limit]
