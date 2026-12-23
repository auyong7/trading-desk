from ingest.marketaux_sentiment import _extract_scores_by_symbol


def test_groups_scores_by_symbol():
    articles = [
        {"entities": [
            {"symbol": "AAPL", "sentiment_score": 0.3},
            {"symbol": "MSFT", "sentiment_score": -0.2},
        ]},
        {"entities": [
            {"symbol": "AAPL", "sentiment_score": 0.5},
        ]},
    ]
    result = _extract_scores_by_symbol(articles, {"AAPL", "MSFT"})
    assert result == {"AAPL": [0.3, 0.5], "MSFT": [-0.2]}


def test_ignores_symbols_not_requested():
    articles = [{"entities": [{"symbol": "XOM", "sentiment_score": 0.1}]}]
    assert _extract_scores_by_symbol(articles, {"AAPL"}) == {}


def test_ignores_missing_or_non_numeric_score():
    articles = [{"entities": [
        {"symbol": "AAPL"},
        {"symbol": "AAPL", "sentiment_score": None},
        {"symbol": "AAPL", "sentiment_score": "not-a-number"},
    ]}]
    assert _extract_scores_by_symbol(articles, {"AAPL"}) == {}


def test_empty_articles():
    assert _extract_scores_by_symbol([], {"AAPL"}) == {}
