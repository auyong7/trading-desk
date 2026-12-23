"""Tests for the ATR and swing levels given to the trade-setup prompt."""
import pytest

from ai.context import technical_levels


def _bars(closes, spread=1.0):
    return [(c + spread, c - spread, c) for c in closes]


def test_atr_of_constant_range_bars():
    levels = technical_levels(_bars([100.0] * 30))
    assert levels["atr_14"] == pytest.approx(2.0)
    assert levels["atr_14_pct"] == pytest.approx(2.0)


def test_swings_are_nearest_first_on_their_side_of_the_close():
    # peaks at 120 and 112, troughs at 90 and 96, last close 105
    closes = [100, 107, 114, 120, 110, 100, 95, 90, 97, 104, 108, 112,
              106, 100, 98, 96, 99, 102, 104, 105]
    levels = technical_levels(_bars([float(c) for c in closes]))
    assert levels["swing_highs_above"] == [113.0, 121.0]
    assert levels["swing_lows_below"] == [95.0, 89.0]


def test_latest_bars_are_not_confirmed_swings():
    levels = technical_levels(_bars([100.0 + i for i in range(20)] + [110.0]))
    assert levels["swing_highs_above"] == []


def test_too_few_bars_gives_none():
    assert technical_levels(_bars([100.0] * 10)) is None


def test_symbol_context_includes_levels_from_daily_bars(db_ok, mocker):
    from datetime import datetime, timedelta, timezone

    from sqlalchemy import text

    from ai.context import build_symbol_context
    from app.core.database import sync_engine

    mocker.patch("ai.context._cached_score", return_value=None)
    mocker.patch("ai.context._cached_vix", return_value=None)
    mocker.patch("ai.context.get_cached_regime", return_value=None)
    symbol = "ZZLVL"
    start = datetime.now(timezone.utc) - timedelta(days=30)
    with sync_engine.begin() as conn:
        for i in range(30):
            conn.execute(text("""
                INSERT INTO ohlcv (time, symbol, timeframe, open, high, low, close, volume)
                VALUES (:t, :s, '1d', 100, 101, 99, 100, 1000)
            """), {"t": start + timedelta(days=i), "s": symbol})
    try:
        context = build_symbol_context(symbol)
    finally:
        with sync_engine.begin() as conn:  # scratch database, see conftest.py
            conn.execute(text("DELETE FROM ohlcv WHERE symbol = :s"), {"s": symbol})
    assert context["technical_levels"]["atr_14"] == pytest.approx(2.0)
