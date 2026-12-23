"""Automatic backtest universe: chosen only from data known on the start date."""
from datetime import date

import pytest
from sqlalchemy import text

from backtest.data import liquid_universe, risk_free_pct


@pytest.fixture
def liquidity_rows(db_ok):
    from app.core.database import sync_engine
    assert sync_engine.url.database.endswith("_test")

    def clean(conn):
        for table in ("ohlcv", "universe_events"):
            conn.execute(text(f"DELETE FROM {table} WHERE symbol LIKE 'ZZLQ%'"))

    with sync_engine.begin() as conn:
        clean(conn)
        for symbol in ("ZZLQA", "ZZLQB", "ZZLQC", "ZZLQD"):
            conn.execute(text("""
                INSERT INTO universe_events (event_date, symbol, event_type, processed)
                VALUES ('2024-01-01', :s, 'added', true)"""), {"s": symbol})
        for symbol, day, close, volume in [
            ("ZZLQA", "2024-05-20", 10, 10**12),    # small, and its data stops first
            ("ZZLQB", "2024-05-30", 500, 10**12),   # most money traded
            ("ZZLQC", "2024-05-30", 100, 10**12),
            ("ZZLQC", "2024-06-03", 900, 10**14),   # after the start date: not known yet
            ("ZZLQD", "2024-02-01", 900, 10**14),   # too long ago
        ]:
            conn.execute(text("""
                INSERT INTO ohlcv (symbol, time, timeframe, open, high, low, close, volume)
                VALUES (:s, :t, '1d', :c, :c, :c, :c, :v)"""),
                {"s": symbol, "t": day, "c": close, "v": volume})
    yield
    with sync_engine.begin() as conn:
        clean(conn)


def test_liquid_universe_ranks_by_money_traded_before_the_start(liquidity_rows):
    """External audit BT-4: the automatic universe took the stalest symbols."""
    assert liquid_universe(date(2024, 6, 1), 3) == ["ZZLQB", "ZZLQC", "ZZLQA"]
    assert liquid_universe(date(2024, 6, 1), 1) == ["ZZLQB"]


def test_risk_free_rate_is_the_two_year_yield_over_the_period(db_ok):
    from app.core.database import sync_engine
    assert sync_engine.url.database.endswith("_test")
    with sync_engine.begin() as conn:
        conn.execute(text("DELETE FROM fundamentals WHERE symbol = 'DGS2'"))
        for day, value in (("2024-01-02", 4.0), ("2024-01-03", 5.0), ("2024-06-03", 9.0)):
            conn.execute(text("""INSERT INTO fundamentals (symbol, report_date, period, eps)
                                 VALUES ('DGS2', :d, 'D', :v)"""), {"d": day, "v": value})
    try:
        assert risk_free_pct(date(2024, 1, 1), date(2024, 2, 1)) == 4.5
        assert risk_free_pct(date(2020, 1, 1), date(2020, 2, 1)) == 0.0  # nothing stored
    finally:
        with sync_engine.begin() as conn:
            conn.execute(text("DELETE FROM fundamentals WHERE symbol = 'DGS2'"))
