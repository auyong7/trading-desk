"""/data endpoints: sentiment."""
import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Annotated, Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text

from app.api.data import _backfill
from app.core.auth import get_current_user
from app.core.config import settings
from app.core.database import sync_engine
from app.core.redis_client import redis_client
from ingest.social_sentiment import fetch_apewisdom, score_apewisdom

router = APIRouter()
logger = logging.getLogger(__name__)


@router.get("/sentiment/{symbol}")
def get_sentiment(
    symbol: str,
    days: int = Query(default=30, ge=1, le=365),
    _user: Annotated[Optional[str], Depends(get_current_user)] = None,
):
    """
    Return the sentiment timeline for a symbol (news, options flow, social).
    GET /data/sentiment/AAPL?days=30
    """
    symbol = symbol.upper()
    sql = text("""
        SELECT time, source, score, volume, raw_text, source_url
        FROM sentiment
        WHERE symbol = :symbol AND time > NOW() - make_interval(days => :days)
        ORDER BY time ASC
    """)
    with sync_engine.connect() as conn:
        rows = conn.execute(sql, {"symbol": symbol, "days": days}).fetchall()

    freshness_sql = text("""
        SELECT MAX(time) FROM sentiment WHERE symbol = :symbol AND source = 'polygon_news'
    """)
    with sync_engine.connect() as conn:
        latest_news = conn.execute(freshness_sql, {"symbol": symbol}).scalar()

    stale = latest_news is None or latest_news < datetime.now(timezone.utc) - timedelta(hours=_backfill._NEWS_STALE_HOURS)
    backfilling = stale and _backfill._polygon_ondemand_available()
    if backfilling and _backfill._try_reserve_news_backfill(symbol):
        from app.tasks.ingest_tasks import ondemand_news_backfill
        _backfill._dispatch_ondemand_backfill(
            ondemand_news_backfill, symbol, release_keys=[f"news_backfill_tried:{symbol}"])

    return {
        "symbol": symbol,
        "days": days,
        "count": len(rows),
        "backfilling": backfilling,
        "points": [
            {
                "time": r[0].isoformat() if isinstance(r[0], datetime) else str(r[0]),
                "source": r[1],
                "score": float(r[2]) if r[2] is not None else None,
                "volume": r[3],
                "raw_text": r[4],
                "source_url": r[5],
            }
            for r in rows
        ],
    }


_SOCIAL_BUZZ_CACHE_KEY = "social_buzz:top50"


_SOCIAL_BUZZ_CACHE_TTL_SECONDS = 3600  # smooths repeated frontend refreshes across requests/workers


_SOCIAL_BUZZ_TOP_N = 50


# Broad-market index ETFs swamp the mention count without saying anything
# about single-stock sentiment — always excluded from the heatmap.
_SOCIAL_BUZZ_EXCLUDED_SYMBOLS = {"SPY", "VOO", "QQQ"}


@router.get("/social-buzz")
def get_social_buzz(_user: Annotated[Optional[str], Depends(get_current_user)] = None):
    """
    Top 50 tickers by Reddit mention volume, live from ApeWisdom (see
    ingest/social_sentiment.py — same source and scoring heuristic as the
    hourly_social_sentiment ingest task). Cached in Redis for an hour so
    repeated page refreshes don't re-hit ApeWisdom. GET /data/social-buzz
    """
    import json

    cached = redis_client.get(_SOCIAL_BUZZ_CACHE_KEY)
    if cached is not None:
        payload = json.loads(cached)
        rows = [r for r in payload["rows"] if r["symbol"] not in _SOCIAL_BUZZ_EXCLUDED_SYMBOLS]
        return {"rows": rows, "fetched_at": payload["fetched_at"]}

    async def _run():
        return await fetch_apewisdom()

    by_ticker = asyncio.run(_run())
    ranked = sorted(
        (row for row in by_ticker.values() if row["ticker"] not in _SOCIAL_BUZZ_EXCLUDED_SYMBOLS),
        key=lambda row: row.get("mentions") or 0, reverse=True)[:_SOCIAL_BUZZ_TOP_N]
    rows = [
        {
            "rank": i + 1,
            "symbol": row["ticker"],
            "mentions": row.get("mentions") or 0,
            "upvotes": row.get("upvotes") or 0,
            "score": score_apewisdom(row),
        }
        for i, row in enumerate(ranked)
    ]
    fetched_at = datetime.now(ZoneInfo(settings.TZ)).isoformat()
    redis_client.setex(_SOCIAL_BUZZ_CACHE_KEY, _SOCIAL_BUZZ_CACHE_TTL_SECONDS,
                        json.dumps({"rows": rows, "fetched_at": fetched_at}))
    return {"rows": rows, "fetched_at": fetched_at}
