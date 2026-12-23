"""
Supplementary sentiment: Alpha Vantage NEWS_SENTIMENT.

Real Bullish/Bearish ticker tags from financial news, unlike apewisdom's
mention-volume heuristic (ingest/social_sentiment.py) — see
docs/PLATFORM_STATUS.md for why StockTwits, Reddit, and Finnhub's
social-sentiment endpoint aren't options.

Alpha Vantage's `tickers=` filter is AND, not OR: a request for two tickers
only returns articles mentioning both, so per-symbol coverage needs one call
per symbol. That's expensive against a free tier key's 25-requests/day cap,
also spent by ingest/edgar.py's daily earnings-calendar refresh (1
call/weekday) — both draw from the same rotating key pool, see
ingest/alpha_vantage_keys.py. So this runs once a day for a small,
watchlist-prioritized batch of symbols rather than the full universe.
"""
from datetime import datetime, timezone
from decimal import Decimal

import httpx
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.rate_limiter import check_daily_limit, record_daily_api_call
from app.models.market import Sentiment
from ingest.alpha_vantage_keys import get_alpha_vantage_key
from ingest.news_sentiment import aggregate_symbol_sentiment

_URL = "https://www.alphavantage.co/query"
_PROVIDER = "alpha_vantage_news"
_DAILY_CALL_CAP = 20  # of the free tier's 25/day; leaves headroom for edgar.py's earnings call + retries


def _extract_symbol_scores(feed: list[dict], symbol: str) -> list[float]:
    """
    Pull per-article ticker_sentiment_score for `symbol` out of an Alpha
    Vantage NEWS_SENTIMENT feed. Feed order is most-recent-first (AV's
    default), which aggregate_symbol_sentiment relies on for recency
    weighting.
    """
    scores = []
    for article in feed:
        for ts in article.get("ticker_sentiment", []):
            if ts.get("ticker") == symbol:
                try:
                    scores.append(float(ts["ticker_sentiment_score"]))
                except (KeyError, ValueError, TypeError):
                    continue
    return scores


async def fetch_alpha_vantage_sentiment(symbol: str) -> list[float]:
    """
    Fetch NEWS_SENTIMENT for one symbol, claiming a slot in this feature's
    own daily budget first, then in whichever configured key still has
    room. Returns per-article scores (empty if no budget remains on any
    key, no key is set, or there are no matching articles).
    """
    if not check_daily_limit(_PROVIDER, _DAILY_CALL_CAP):
        return []
    api_key = get_alpha_vantage_key()
    if not api_key:
        return []

    record_daily_api_call(_PROVIDER)
    async with httpx.AsyncClient(timeout=20) as client:
        resp = await client.get(_URL, params={
            "function": "NEWS_SENTIMENT",
            "tickers": symbol,
            "limit": 50,
            "apikey": api_key,
        })
        resp.raise_for_status()
        data = resp.json()

    return _extract_symbol_scores(data.get("feed", []), symbol)


async def ingest_alpha_vantage_sentiment(symbol: str, session: AsyncSession) -> int:
    """
    Fetch, aggregate, and persist Alpha Vantage news sentiment for one
    symbol. Returns 1 if a row was inserted, 0 otherwise (no budget left, no
    matching articles, or the key is unset).
    """
    scores = await fetch_alpha_vantage_sentiment(symbol)
    if not scores:
        return 0

    agg_0_100 = aggregate_symbol_sentiment([{"score": s} for s in scores])
    normalized = Decimal(str(round(agg_0_100 / 100.0, 4)))

    now = datetime.now(timezone.utc)
    stmt = insert(Sentiment).values([{
        "time": now,
        "symbol": symbol,
        "source": _PROVIDER,
        "score": normalized,
        "volume": len(scores),
        "raw_text": None,
    }]).on_conflict_do_nothing(index_elements=["time", "symbol", "source"])

    result = await session.execute(stmt)
    await session.commit()
    return result.rowcount or 0
