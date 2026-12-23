from ingest.alpha_vantage_sentiment import _extract_symbol_scores


def test_extract_scores_filters_by_ticker():
    feed = [
        {"ticker_sentiment": [
            {"ticker": "AAPL", "ticker_sentiment_score": "0.3"},
            {"ticker": "XOM", "ticker_sentiment_score": "-0.6"},
        ]},
        {"ticker_sentiment": [
            {"ticker": "AAPL", "ticker_sentiment_score": "0.5"},
        ]},
    ]
    assert _extract_symbol_scores(feed, "AAPL") == [0.3, 0.5]


def test_extract_scores_no_match():
    feed = [{"ticker_sentiment": [{"ticker": "XOM", "ticker_sentiment_score": "0.1"}]}]
    assert _extract_symbol_scores(feed, "AAPL") == []


def test_extract_scores_malformed_entry_skipped():
    feed = [{"ticker_sentiment": [{"ticker": "AAPL", "ticker_sentiment_score": "not-a-number"}]}]
    assert _extract_symbol_scores(feed, "AAPL") == []


def test_extract_scores_empty_feed():
    assert _extract_symbol_scores([], "AAPL") == []
