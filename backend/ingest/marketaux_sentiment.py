"""
Supplementary sentiment: Marketaux per-entity news sentiment.

Real per-entity `sentiment_score` (-1..1) from live financial news — but no
discrete bullish/bearish label (confirmed live: entities only carry a
numeric score), so this is a better-quality numeric signal than apewisdom's
upvote heuristic, not a true StockTwits-style tag like alpha_vantage_news
gives.

Unlike Alpha Vantage's `tickers=` filter (AND — see
ingest/alpha_vantage_sentiment.py), Marketaux's `symbols=` is OR: a request
for several symbols returns articles matching any of them, each tagged with
its own entities. Confirmed live with AAPL,XOM,MSFT — distinct articles came
back per symbol. That means one call can cover the whole watchlist at once.

Free tier: 100 requests/day, capped to 3 articles/page regardless of the
`limit` param requested.
"""
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal

import httpx
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.rate_limiter import check_daily_limit, record_daily_api_call
from app.models.market import Sentiment
from ingest.news_sentiment import aggregate_symbol_sentiment

_URL = "https://api.marketaux.com/v1/news/all"
_PROVIDER = "marketaux_news"
_DAILY_CALL_CAP = 90  # of the free tier's 100/day; hourly task at 1 page/run only needs ~24/day
_PAGES_PER_RUN = 1    # free tier returns 3 articles/page regardless of `limit`


def _extract_scores_by_symbol(articles: list[dict], symbols: set[str]) -> dict[str, list[float]]:
    """Group each article's per-entity sentiment_score by symbol, keeping
    only symbols we asked about (an article can carry unrelated entities)."""
    by_symbol: dict[str, list[float]] = defaultdict(list)
    for article in articles:
        for entity in article.get("entities", []):
            symbol = entity.get("symbol")
            score = entity.get("sentiment_score")
            if symbol in symbols and isinstance(score, (int, float)):
                by_symbol[symbol].append(float(score))
    return dict(by_symbol)


async def fetch_marketaux_sentiment(symbols: list[str]) -> dict[str, list[float]]:
    """
    Fetch up to _PAGES_PER_RUN pages of Marketaux news for `symbols`
    (OR-matched) and group per-entity sentiment_score by symbol. Returns {}
    if no key is set, no symbols given, or the daily budget is exhausted.
    """
    if not settings.MARKETAUX_API_KEY or not symbols:
        return {}

    symbol_set = set(symbols)
    merged: dict[str, list[float]] = defaultdict(list)
    async with httpx.AsyncClient(timeout=20) as client:
        for page in range(1, _PAGES_PER_RUN + 1):
            if not check_daily_limit(_PROVIDER, _DAILY_CALL_CAP):
                break
            record_daily_api_call(_PROVIDER)
            resp = await client.get(_URL, params={
                "symbols": ",".join(symbols),
                "filter_entities": "true",
                "language": "en",
                "page": page,
                "api_token": settings.MARKETAUX_API_KEY,
            })
            if resp.status_code == 429:
                break
            resp.raise_for_status()
            data = resp.json()
            for symbol, scores in _extract_scores_by_symbol(data.get("data", []), symbol_set).items():
                merged[symbol].extend(scores)
    return dict(merged)


async def ingest_marketaux_sentiment(symbols: list[str], session: AsyncSession) -> int:
    """
    Fetch Marketaux sentiment for a batch of symbols and persist one row per
    symbol that had at least one matching article. Returns the number of
    rows inserted.
    """
    by_symbol = await fetch_marketaux_sentiment(symbols)
    if not by_symbol:
        return 0

    now = datetime.now(timezone.utc)
    inserted = 0
    for symbol, scores in by_symbol.items():
        agg_0_100 = aggregate_symbol_sentiment([{"score": s} for s in scores])
        normalized = Decimal(str(round(agg_0_100 / 100.0, 4)))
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
        inserted += result.rowcount or 0
    return inserted
