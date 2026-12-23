"""Indexed Redis access for ephemeral composite scores."""
from datetime import datetime, timezone

from app.core.redis_client import redis_client

SCORE_INDEX_KEY = "scores:index"


def store_score(symbol: str, score: float, ttl: int) -> None:
    """Store a score and its discovery index without a Redis key scan."""
    symbol = symbol.upper()
    pipe = redis_client.pipeline(transaction=False)
    pipe.setex(f"score:{symbol}", ttl, str(score))
    pipe.setex(f"score_ts:{symbol}", ttl, datetime.now(timezone.utc).isoformat())
    pipe.zadd(SCORE_INDEX_KEY, {symbol: score})
    pipe.expire(SCORE_INDEX_KEY, ttl)
    pipe.execute()


def load_scores(min_score: float = 0, max_score: float = 100) -> dict[str, float]:
    """Return live score keys in a score range using batched Redis reads."""
    symbols = redis_client.zrangebyscore(SCORE_INDEX_KEY, min_score, max_score)
    if not symbols:
        return {}
    normalized = [s.decode() if isinstance(s, bytes) else s for s in symbols]
    values = redis_client.mget([f"score:{symbol}" for symbol in normalized])
    scores: dict[str, float] = {}
    stale: list[str] = []
    for symbol, raw in zip(normalized, values):
        if raw is None:
            stale.append(symbol)
            continue
        try:
            scores[symbol] = float(raw)
        except (ValueError, TypeError):
            stale.append(symbol)
    if stale:
        redis_client.zrem(SCORE_INDEX_KEY, *stale)
    return scores
