import json
from unittest.mock import AsyncMock

import pytest

from ingest.news_sentiment import (
    _score_headline,
    aggregate_symbol_sentiment,
    fetch_news_sentiment,
    ingest_news_sentiment,
)


def test_score_headline_bullish():
    score = _score_headline("Apple beats earnings expectations with record profit")
    assert score > 0


def test_score_headline_bearish():
    score = _score_headline("Stock slumps on weak earnings miss")
    assert score < 0


def test_score_headline_neutral():
    score = _score_headline("Apple announces new product")
    assert score == 0.0


def test_aggregate_sentiment_bullish():
    articles = [{"score": 1.0}, {"score": 0.5}, {"score": 0.8}]
    result = aggregate_symbol_sentiment(articles)
    assert result > 50.0


def test_aggregate_sentiment_bearish():
    articles = [{"score": -1.0}, {"score": -0.5}]
    result = aggregate_symbol_sentiment(articles)
    assert result < 50.0


def test_aggregate_sentiment_empty():
    assert aggregate_symbol_sentiment([]) == 50.0


def test_aggregate_sentiment_recency_weighted():
    # Most recent article (index 0) is strongly bullish; next one bearish.
    # Weight[0]=1.0 bull, weight[1]=0.85 bear → net positive → score > 50.
    articles = [{"score": 1.0}, {"score": -1.0}]
    result = aggregate_symbol_sentiment(articles)
    assert result > 50.0


@pytest.mark.asyncio
async def test_fetch_news_sentiment_parses_response(mocker):
    with open("tests/fixtures/polygon_news_AAPL.json") as f:
        fixture = json.load(f)

    # Bypass the shared Polygon key pool (real Redis-backed, shared with
    # ingest/polygon_rest.py and any live Celery workers on the same Redis
    # instance) — this test verifies response parsing, not rate limiting.
    mocker.patch("ingest.news_sentiment.acquire_polygon_key", return_value="fake-key")

    mock_resp = mocker.MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = fixture
    mock_resp.raise_for_status = mocker.MagicMock()

    mock_client = mocker.AsyncMock()
    mock_client.get = mocker.AsyncMock(return_value=mock_resp)
    mock_client.__aenter__ = mocker.AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = mocker.AsyncMock(return_value=False)
    mocker.patch("ingest.news_sentiment.httpx.AsyncClient", return_value=mock_client)

    results = await fetch_news_sentiment("AAPL")
    assert len(results) == 3
    assert results[0]["symbol"] == "AAPL"
    assert "score" in results[0]
    assert results[0]["score"] > 0  # "beats ... record profit" → bullish
    assert results[1]["score"] < 0  # "slumps ... weak" → bearish


def _article(symbol):
    return {"symbol": symbol, "published_utc": "2026-01-01T00:00:00Z", "title": "News", "score": 0.0}


@pytest.mark.asyncio
async def test_ingest_news_sentiment_retries_via_resolved_alias_when_empty(mocker):
    """Same rename-recovery path as OHLCV's backfill_symbol — a renamed
    symbol's articles must land under the originally-requested symbol."""
    fetch = mocker.patch(
        "ingest.news_sentiment.fetch_news_sentiment",
        AsyncMock(side_effect=[[], [_article("EG")]]))
    mocker.patch("ingest.ticker_aliases.resolve_renamed_ticker", AsyncMock(return_value="EG"))
    session = mocker.AsyncMock()
    session.execute.return_value.rowcount = 1

    count = await ingest_news_sentiment("RE", session, ondemand=True)

    assert count == 1
    assert fetch.call_args_list[0].args[0] == "RE"
    assert fetch.call_args_list[1].args[0] == "EG"


@pytest.mark.asyncio
async def test_ingest_news_sentiment_skips_alias_lookup_when_not_ondemand(mocker):
    mocker.patch("ingest.news_sentiment.fetch_news_sentiment", AsyncMock(return_value=[]))
    resolve = mocker.patch("ingest.ticker_aliases.resolve_renamed_ticker")
    session = mocker.AsyncMock()

    count = await ingest_news_sentiment("RE", session, ondemand=False)

    assert count == 0
    resolve.assert_not_called()


@pytest.mark.asyncio
async def test_ingest_news_sentiment_no_alias_found_returns_zero(mocker):
    fetch = mocker.patch("ingest.news_sentiment.fetch_news_sentiment", AsyncMock(return_value=[]))
    mocker.patch("ingest.ticker_aliases.resolve_renamed_ticker", AsyncMock(return_value=None))
    session = mocker.AsyncMock()

    count = await ingest_news_sentiment("BOGUS", session, ondemand=True)

    assert count == 0
    fetch.assert_called_once()
