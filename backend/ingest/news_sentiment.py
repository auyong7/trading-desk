"""
News sentiment ingest: Polygon /v2/reference/news → per-symbol sentiment score.

Scores each headline with a financial keyword lexicon (no ML dependencies).
Score range: -1.0 (very bearish) to +1.0 (very bullish), stored normalized to 0-1.
"""
from datetime import datetime, timezone
from decimal import Decimal

import httpx
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from tenacity import retry, stop_after_attempt, wait_exponential

from app.models.market import Sentiment
from ingest.polygon_keys import acquire_news_ondemand_key, acquire_polygon_key

_BULLISH = {
    "beat", "beats", "surge", "surges", "rally", "rallies", "record",
    "upgrade", "upgraded", "buy", "outperform", "strong", "growth",
    "profit", "profits", "revenue", "raised", "raises", "upside",
    "positive", "breakout", "bullish", "expand", "expansion", "wins",
    "award", "partnership", "dividend", "buyback", "acquisition",
}
_BEARISH = {
    "miss", "misses", "missed", "slump", "slumps", "decline", "declines",
    "downgrade", "downgraded", "sell", "underperform", "weak", "loss",
    "losses", "cut", "cuts", "downside", "negative", "bearish", "warning",
    "recall", "lawsuit", "fine", "layoff", "layoffs", "restructure",
    "fraud", "investigation", "subpoena", "bankruptcy", "debt",
}


def _score_headline(title: str) -> float:
    """Return a sentiment score in [-1, 1] by counting lexicon hits."""
    words = title.lower().split()
    bull = sum(1 for w in words if w.strip(".,!?\"'") in _BULLISH)
    bear = sum(1 for w in words if w.strip(".,!?\"'") in _BEARISH)
    total = bull + bear
    if total == 0:
        return 0.0
    return round((bull - bear) / total, 4)


@retry(stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=10))
async def fetch_news_sentiment(
    symbol: str,
    limit: int = 50,
    ondemand: bool = False,
) -> list[dict]:
    """
    Fetch recent news headlines from Polygon for a symbol and score each one.
    Returns list of {symbol, published_utc, title, score} dicts.
    """
    acquire = acquire_news_ondemand_key if ondemand else acquire_polygon_key
    api_key = await acquire()
    url = "https://api.polygon.io/v2/reference/news"
    async with httpx.AsyncClient(timeout=20) as client:
        resp = await client.get(url, params={
            "ticker": symbol,
            "limit": limit,
            "sort": "published_utc",
            "order": "desc",
            "apiKey": api_key,
        })
        resp.raise_for_status()
        data = resp.json()

    results = []
    for item in data.get("results", []):
        title = item.get("title", "")
        published = item.get("published_utc", "")
        score = _score_headline(title)
        results.append({
            "symbol": symbol,
            "published_utc": published,
            "title": title,
            "score": score,
            "article_url": item.get("article_url"),
        })
    return results


async def ingest_news_sentiment(
    symbol: str,
    session: AsyncSession,
    limit: int = 50,
    ondemand: bool = False,
) -> int:
    """
    Fetch and persist news sentiment scores for a symbol.
    Returns count of rows inserted.
    """
    articles = await fetch_news_sentiment(symbol, limit=limit, ondemand=ondemand)
    if not articles and ondemand:
        # See ingest/polygon_rest.py's backfill_symbol for why: zero
        # articles for a never-covered symbol can mean it was renamed
        # rather than genuinely uncovered.
        from ingest.ticker_aliases import resolve_renamed_ticker
        current = await resolve_renamed_ticker(symbol, session)
        if current:
            articles = await fetch_news_sentiment(current, limit=limit, ondemand=ondemand)
            for art in articles:
                art["symbol"] = symbol
    if not articles:
        return 0

    rows = []
    for art in articles:
        try:
            published = datetime.fromisoformat(art["published_utc"].replace("Z", "+00:00"))
        except (ValueError, AttributeError):
            published = datetime.now(timezone.utc)

        raw_score = art["score"]
        normalized = Decimal(str(round((raw_score + 1.0) / 2.0, 4)))

        rows.append({
            "time": published,
            "symbol": art["symbol"],
            "source": "polygon_news",
            "score": normalized,
            "volume": 1,
            "raw_text": art["title"][:500] if art["title"] else None,
            "source_url": art.get("article_url"),
        })

    stmt = insert(Sentiment).values(rows).on_conflict_do_nothing(
        index_elements=["time", "symbol", "source"]
    )
    result = await session.execute(stmt)
    await session.commit()
    return result.rowcount or 0


def aggregate_symbol_sentiment(articles: list[dict]) -> float:
    """
    Compute a single 0-100 sentiment score from a list of scored articles.
    Recency-weighted: most recent article has weight 1.0, each older one decays by 0.85.
    """
    if not articles:
        return 50.0
    weighted_sum = 0.0
    weight_total = 0.0
    weight = 1.0
    for art in articles:
        weighted_sum += art["score"] * weight
        weight_total += weight
        weight *= 0.85
    raw = weighted_sum / weight_total if weight_total > 0 else 0.0
    return round((raw + 1.0) / 2.0 * 100.0, 2)
