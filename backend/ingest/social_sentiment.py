"""
Social sentiment ingest: ApeWisdom Reddit-mentions aggregator.

Replaces StockTwits, which sits behind a Cloudflare managed JS challenge
(403 on every request, plain HTTP clients can't pass it — see
docs/PLATFORM_STATUS.md). ApeWisdom is a free, unauthenticated API that
ranks tickers by Reddit mentions (r/wallstreetbets, r/stocks, etc.):
  https://apewisdom.io/api/v1.0/filter/all-stocks/page/{page}

It gives no explicit bullish/bearish label, so the score here is a
heuristic — net upvotes per mention, scaled and clamped to [-1, 1] — and
should be read as an attention/momentum signal more than true polarity.
"""
import time
from datetime import datetime, timezone
from decimal import Decimal

import httpx
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.market import Sentiment
from ingest.news_sentiment import aggregate_symbol_sentiment

_APEWISDOM_URL = "https://apewisdom.io/api/v1.0/filter/all-stocks/page/{page}"
_MAX_PAGES = 10
_CACHE_TTL_SECONDS = 300

_cache: dict[str, dict] = {}
_cache_time: float = 0.0


async def fetch_apewisdom() -> dict[str, dict]:
    """
    Fetch all pages of ApeWisdom's all-stocks mention ranking, indexed by
    ticker. Cached in-process for _CACHE_TTL_SECONDS: the hourly task calls
    this once per watchlist symbol, but the underlying ranking is the same
    for the whole run.
    """
    global _cache, _cache_time
    now = time.monotonic()
    if _cache and now - _cache_time < _CACHE_TTL_SECONDS:
        return _cache

    by_ticker: dict[str, dict] = {}
    async with httpx.AsyncClient(timeout=15) as client:
        page = 1
        total_pages = 1
        while page <= total_pages and page <= _MAX_PAGES:
            resp = await client.get(_APEWISDOM_URL.format(page=page))
            if resp.status_code in (404, 429):
                break
            resp.raise_for_status()
            data = resp.json()
            total_pages = data.get("pages", 1)
            for row in data.get("results", []):
                by_ticker[row["ticker"]] = row
            page += 1

    _cache = by_ticker
    _cache_time = now
    return by_ticker


def score_apewisdom(row: dict) -> float:
    """
    Heuristic polarity in [-1, 1] from net upvotes per mention, since
    ApeWisdom gives no bullish/bearish tag. Divided by 10 so a couple of
    net upvotes per mention reads near-neutral, and a heavily upvoted
    ticker saturates toward +/-1.
    """
    mentions = row.get("mentions") or 0
    upvotes = row.get("upvotes") or 0
    ratio = upvotes / max(mentions, 1)
    return max(-1.0, min(1.0, ratio / 10.0))


async def ingest_social_sentiment(
    symbol: str,
    session: AsyncSession,
) -> int:
    """
    Look up symbol in the ApeWisdom mention ranking, score it, and persist.
    Returns 1 if a row was inserted, 0 otherwise (symbol has no Reddit
    mentions today).
    """
    by_ticker = await fetch_apewisdom()
    row = by_ticker.get(symbol)
    if row is None:
        return 0

    score = score_apewisdom(row)
    agg_0_100 = aggregate_symbol_sentiment([{"score": score}])
    normalized = Decimal(str(round(agg_0_100 / 100.0, 4)))

    now = datetime.now(timezone.utc)
    stmt = insert(Sentiment).values([{
        "time": now,
        "symbol": symbol,
        "source": "apewisdom",
        "score": normalized,
        "volume": row.get("mentions") or 0,
        "raw_text": None,
    }]).on_conflict_do_nothing(index_elements=["time", "symbol", "source"])

    result = await session.execute(stmt)
    await session.commit()
    return result.rowcount or 0
