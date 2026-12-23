import json
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text


@pytest.mark.asyncio
async def test_compute_and_cache_score_returns_none_without_ohlcv(mocker):
    from analysis.score_engine import compute_and_cache_score

    mock_session = mocker.AsyncMock()
    mock_session.execute.return_value.fetchall = mocker.MagicMock(return_value=[])
    mock_ctx = mocker.MagicMock()
    mock_ctx.__aenter__ = mocker.AsyncMock(return_value=mock_session)
    mock_ctx.__aexit__ = mocker.AsyncMock(return_value=False)
    mock_session_local = mocker.patch("app.core.database.AsyncSessionLocal", return_value=mock_ctx)

    result = await compute_and_cache_score("NODATA", "RANGE_BOUND")

    assert result is None
    mock_session_local.assert_called_once()


@pytest.mark.asyncio
async def test_compute_and_cache_score_caches_rsi_and_macd(mocker):
    from analysis import score_engine

    price_result = mocker.MagicMock()
    price_result.fetchall.return_value = [
        ("2026-01-01", 100.0, 101.0, 99.0, 100.5, 1000),
    ]
    empty_result = mocker.MagicMock()
    empty_result.fetchall.return_value = []

    mock_session = mocker.AsyncMock()
    mock_session.execute = mocker.AsyncMock(side_effect=[
        price_result,   # daily OHLCV
        empty_result,   # hourly OHLCV
        empty_result,   # fundamentals
        empty_result,   # sentiment
        mocker.MagicMock(),  # score_history insert
    ])
    mock_ctx = mocker.MagicMock()
    mock_ctx.__aenter__ = mocker.AsyncMock(return_value=mock_session)
    mock_ctx.__aexit__ = mocker.AsyncMock(return_value=False)
    mocker.patch("app.core.database.AsyncSessionLocal", return_value=mock_ctx)

    mocker.patch.object(score_engine, "compute_mtf", return_value={
        "composite": 55.0, "by_timeframe": {}, "alignment": "mixed"})
    mocker.patch.object(score_engine, "compute_indicators", side_effect=lambda df: df)
    mocker.patch.object(score_engine, "latest_indicator_snapshot", return_value={
        "RSI_14": 62.5, "MACD_12_26_9": 1.2,
        "MACDs_12_26_9": 0.8, "MACDh_12_26_9": 0.4,
    })
    mocker.patch.object(score_engine, "compute_composite_score", return_value=70.0)
    mock_redis = mocker.patch.object(score_engine, "redis_client")

    score = await score_engine.compute_and_cache_score("AAPL", "RANGE_BOUND")

    assert score == 70.0
    indicator_calls = [c for c in mock_redis.setex.call_args_list
                       if c.args[0] == "indicators:AAPL"]
    assert len(indicator_calls) == 1
    payload = json.loads(indicator_calls[0].args[2])
    assert payload == {"rsi_14": 62.5, "macd": 1.2,
                       "macd_signal": 0.8, "macd_hist": 0.4}


@pytest.fixture
def scored_symbol(db_ok, mocker):
    """Returns score(fundamentals, ratios): runs the real engine against the
    test DB and gives back the record handed to score_fundamentals."""
    import asyncio

    from analysis import score_engine
    from app.core.database import sync_engine
    assert sync_engine.url.database.endswith("_test")
    tables = ("ohlcv", "fundamentals", "fmp_ratios_cache", "score_history")

    def clean():
        with sync_engine.begin() as conn:
            for table in tables:
                conn.execute(text(f"DELETE FROM {table} WHERE symbol = 'ZZSCR'"))

    mocker.patch.object(score_engine, "compute_mtf", return_value={
        "composite": 55.0, "by_timeframe": {}, "alignment": "mixed"})
    mocker.patch.object(score_engine, "redis_client")
    mocker.patch.object(score_engine, "store_score")
    spy = mocker.spy(score_engine, "score_fundamentals")

    def score(fundamentals, ratios=()):
        with sync_engine.begin() as conn:
            conn.execute(text("""
                INSERT INTO ohlcv (symbol, time, timeframe, open, high, low, close, volume)
                VALUES ('ZZSCR', NOW(), '1d', 10, 10, 10, 10, 100)"""))
            for report_date, period, revenue, pe in fundamentals:
                conn.execute(text("""
                    INSERT INTO fundamentals (symbol, report_date, period, revenue, pe_ratio)
                    VALUES ('ZZSCR', :d, :p, :r, :pe)"""),
                    {"d": report_date, "p": period, "r": revenue, "pe": pe})
            for days_old, pe in ratios:
                conn.execute(text("""
                    INSERT INTO fmp_ratios_cache (symbol, day, fetched_at, pe_ratio, ev_ebitda, eps_beat_pct)
                    VALUES ('ZZSCR', :d, NOW(), :pe, 12, 3)"""),
                    {"d": datetime.now(timezone.utc).date() - timedelta(days=days_old), "pe": pe})
        asyncio.run(score_engine.compute_and_cache_score("ZZSCR", "RANGE_BOUND"))
        return spy.call_args[0][0]

    clean()
    yield score
    clean()


def test_score_uses_the_newest_cached_ratios(scored_symbol):
    """External audit DQ-2. The nightly run is at 21:00 ET, already the next
    UTC day, so a row from an earlier day must count."""
    record = scored_symbol([("2026-09-30", "Q", 100, None)], [(1, 20), (3, 30)])
    assert (record["pe_ratio"], record["ev_ebitda"], record["eps_beat_pct"]) == (20.0, 12.0, 3.0)


def test_score_ignores_ratios_past_the_retention_window(scored_symbol):
    assert scored_symbol([("2026-09-30", "Q", 100, None)], [(9, 20)])["pe_ratio"] is None


def test_stored_ratio_wins_over_the_cache(scored_symbol):
    assert scored_symbol([("2026-09-30", "Q", 100, 15)], [(0, 20)])["pe_ratio"] == 15.0


def test_revenue_growth_compares_the_same_quarter_a_year_ago(scored_symbol):
    """With a fourth-quarter row on file as well as the annual one, the fifth
    row back is not the year-ago quarter."""
    record = scored_symbol([
        ("2026-09-30", "Q", 120, None), ("2026-06-30", "Q", 110, None),
        ("2026-03-31", "Q", 105, None), ("2025-12-31", "Q", 104, None),
        ("2025-12-31", "A", 400, None), ("2025-09-30", "Q", 100, None)])
    assert record["revenue_yoy_pct"] == 20.0


def test_revenue_growth_is_left_out_when_the_year_ago_quarter_is_missing(scored_symbol):
    record = scored_symbol([
        ("2026-09-30", "Q", 120, None), ("2026-06-30", "Q", 110, None),
        ("2025-06-30", "Q", 90, None), ("2025-03-31", "Q", 80, None),
        ("2024-12-31", "A", 300, None)])
    assert "revenue_yoy_pct" not in record
