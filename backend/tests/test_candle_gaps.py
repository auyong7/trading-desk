"""Candle-gap alert (external audit DQ-4): 5m bars only ever arrive for the
previous session, so "older than 30 minutes" was true of every symbol."""
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text

ET = ZoneInfo("America/New_York")
TUESDAY_1PM = datetime(2026, 12, 22, 13, 0, tzinfo=ET)


@pytest.fixture
def bars(db_ok, mocker):
    from app.core.database import sync_engine
    assert sync_engine.url.database.endswith("_test")
    mocker.patch("app.core.watchlist_priority.get_priority_symbols", return_value={"ZZGA", "ZZGB"})

    def clean():
        with sync_engine.begin() as conn:
            conn.execute(text("DELETE FROM ohlcv WHERE symbol LIKE 'ZZG%'"))

    def add(symbol, stamp, timeframe="5m"):
        with sync_engine.begin() as conn:
            conn.execute(text("""
                INSERT INTO ohlcv (symbol, time, timeframe, open, high, low, close, volume)
                VALUES (:s, :t, :tf, 1, 1, 1, 1, 1)"""), {"s": symbol, "t": stamp, "tf": timeframe})

    clean()
    yield add
    clean()


def test_a_complete_previous_session_is_not_a_gap(bars):
    from ingest.ohlcv_store import watchlist_symbols_missing_5m
    bars("ZZGA", "2026-12-21 15:55-05")
    bars("ZZGB", "2026-12-21 15:55-05")
    assert watchlist_symbols_missing_5m(TUESDAY_1PM) == []


def test_a_watchlist_symbol_without_the_previous_session_is_a_gap(bars):
    from ingest.ohlcv_store import watchlist_symbols_missing_5m
    bars("ZZGA", "2026-12-21 15:55-05")
    bars("ZZGB", "2026-12-18 15:55-05")
    bars("ZZGB", "2026-12-21 00:00-05", timeframe="1d")
    bars("ZZGC", "2026-12-18 15:55-05")  # not on a watchlist
    assert watchlist_symbols_missing_5m(TUESDAY_1PM) == ["ZZGB"]


def test_nothing_is_reported_while_the_ingest_is_still_running(bars):
    from ingest.ohlcv_store import watchlist_symbols_missing_5m
    assert watchlist_symbols_missing_5m(TUESDAY_1PM.replace(hour=12, minute=59)) == []


def test_alert_is_one_message_a_day(mocker):
    from app.core.redis_client import redis_client
    from app.tasks.ingest_tasks import detect_candle_gaps, ohlcv
    mocker.patch.object(ohlcv, "datetime").now.return_value = TUESDAY_1PM
    mocker.patch("ingest.ohlcv_store.watchlist_symbols_missing_5m", return_value=["ZZGA", "ZZGB"])
    send = mocker.patch("app.core.alerting.send_alert")
    redis_client.delete("candle_gap_alerted:2026-12-22")
    try:
        detect_candle_gaps()
        detect_candle_gaps()
    finally:
        redis_client.delete("candle_gap_alerted:2026-12-22")
    send.assert_called_once()
    assert "ZZGA, ZZGB" in send.call_args[0][0]


def test_health_reports_the_same_gaps(mocker):
    from app.api import health
    mocker.patch.object(health, "_is_market_hours", return_value=True)
    mocker.patch("ingest.ohlcv_store.watchlist_symbols_missing_5m", return_value=["ZZGB"])
    assert health._detect_candle_gaps() == [{"symbol": "ZZGB"}]
