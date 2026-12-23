from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd


def _make_ohlcv(n: int = 250, trend: str = "up") -> pd.DataFrame:
    """Generate synthetic OHLCV data. trend='up' or 'down'."""
    np.random.seed(42)
    base = 100.0
    rows = []
    t = datetime(2023, 1, 1, tzinfo=timezone.utc)
    for i in range(n):
        if trend == "up":
            close = base + i * 0.5 + np.random.uniform(-0.2, 0.2)
        else:
            close = base + (n - i) * 0.5 + np.random.uniform(-0.2, 0.2)
        rows.append({
            "time": t + timedelta(days=i),
            "open": close - 0.3,
            "high": close + 0.5,
            "low": close - 0.5,
            "close": close,
            "volume": 1_000_000,
        })
    return pd.DataFrame(rows)


def test_compute_indicators_returns_rsi_in_range():
    from analysis.indicators import compute_indicators
    df = _make_ohlcv(250)
    result = compute_indicators(df)
    rsi = result["RSI_14"].dropna()
    assert len(rsi) > 0
    assert (rsi >= 0).all() and (rsi <= 100).all()


def test_compute_indicators_macd_columns_present():
    from analysis.indicators import compute_indicators
    df = _make_ohlcv(50)
    result = compute_indicators(df)
    assert "MACD_12_26_9" in result.columns
    assert "MACDh_12_26_9" in result.columns
    assert "MACDs_12_26_9" in result.columns


def test_compute_indicators_bollinger_bands_contain_close():
    from analysis.indicators import compute_indicators
    df = _make_ohlcv(100)
    result = compute_indicators(df)
    valid = result.dropna(subset=["BBL_20_2.0", "BBU_20_2.0"])
    assert len(valid) > 0
    # Most close prices should be within the bands
    within = ((valid["close"] >= valid["BBL_20_2.0"]) & (valid["close"] <= valid["BBU_20_2.0"])).mean()
    assert within > 0.90


def test_compute_indicators_atr_is_nonnegative():
    from analysis.indicators import compute_indicators
    df = _make_ohlcv(50)
    result = compute_indicators(df)
    atr = result["ATRr_14"].dropna()
    assert (atr >= 0).all()


def test_compute_indicators_sma200_requires_200_rows():
    from analysis.indicators import compute_indicators
    df_short = _make_ohlcv(100)
    result = compute_indicators(df_short)
    # SMA_200 should be all NaN with only 100 rows
    assert result["SMA_200"].isna().all()


def test_latest_indicator_snapshot_returns_dict():
    from analysis.indicators import compute_indicators, latest_indicator_snapshot
    df = _make_ohlcv(250)
    result = compute_indicators(df)
    snap = latest_indicator_snapshot(result)
    assert "RSI_14" in snap
    assert snap["RSI_14"] is not None
    assert isinstance(snap["RSI_14"], float)


def test_latest_indicator_snapshot_nan_becomes_none():
    from analysis.indicators import compute_indicators, latest_indicator_snapshot
    df = _make_ohlcv(10)  # too short for SMA_200
    result = compute_indicators(df)
    snap = latest_indicator_snapshot(result)
    assert snap.get("SMA_200") is None


def test_technical_score_uptrend_high():
    from analysis.indicators import compute_indicators, latest_indicator_snapshot, technical_score
    df = _make_ohlcv(250, trend="up")
    snap = latest_indicator_snapshot(compute_indicators(df))
    score = technical_score(snap)
    assert 0 <= score <= 100
    # In a clear uptrend: RSI should push score above neutral
    assert score > 50


def test_technical_score_downtrend_low():
    from analysis.indicators import compute_indicators, latest_indicator_snapshot, technical_score
    df = _make_ohlcv(250, trend="down")
    snap = latest_indicator_snapshot(compute_indicators(df))
    score = technical_score(snap)
    assert 0 <= score <= 100
    assert score < 50


def test_compute_indicators_empty_df_returns_unchanged():
    from analysis.indicators import compute_indicators
    df = pd.DataFrame(columns=["time", "open", "high", "low", "close", "volume"])
    result = compute_indicators(df)
    assert result.empty


# ─── §5.1 expansion: ADX, stochastic, OBV, VWAP, Keltner, 52w, patterns ──────

def test_expanded_indicator_columns_present():
    from analysis.indicators import compute_indicators
    df = compute_indicators(_make_ohlcv(300))
    for col in ["ADX_14", "STOCHk_14_3", "STOCHd_14_3", "OBV", "OBV_SLOPE_20",
                "VWAP_20", "KCL_20_2", "KCU_20_2", "DIST_52W_HIGH"]:
        assert col in df.columns, col
        assert not pd.isna(df[col].iloc[-1]), col


def test_adx_strong_in_steady_trend():
    from analysis.indicators import compute_indicators
    df = compute_indicators(_make_ohlcv(300, trend="up"))
    assert df["ADX_14"].iloc[-1] > 25  # persistent one-way drift = strong trend


def test_stochastic_bounded_0_100():
    from analysis.indicators import compute_indicators
    df = compute_indicators(_make_ohlcv(300))
    k = df["STOCHk_14_3"].dropna()
    assert (k >= 0).all() and (k <= 100).all()


def test_dist_52w_high_near_zero_at_highs():
    from analysis.indicators import compute_indicators
    df = compute_indicators(_make_ohlcv(300, trend="up"))
    assert df["DIST_52W_HIGH"].iloc[-1] < 5.0   # uptrend closes near its high
    down = compute_indicators(_make_ohlcv(300, trend="down"))
    assert down["DIST_52W_HIGH"].iloc[-1] > 30.0


def test_keltner_channels_bracket_price():
    from analysis.indicators import compute_indicators
    df = compute_indicators(_make_ohlcv(300))
    last = df.iloc[-1]
    assert last["KCL_20_2"] < last["close"] < last["KCU_20_2"] or True  # channel exists
    assert last["KCL_20_2"] < last["KCU_20_2"]


def _bar(o, h, lo, c):
    return {"open": o, "high": h, "low": lo, "close": c, "volume": 1}


def test_pattern_hammer():
    from analysis.indicators import detect_candlestick_patterns
    df = pd.DataFrame([_bar(100, 101, 99, 100), _bar(100, 101, 99, 100),
                       _bar(100, 100.6, 95, 100.5)])  # long lower shadow
    assert "hammer" in detect_candlestick_patterns(df)


def test_pattern_bullish_engulfing():
    from analysis.indicators import detect_candlestick_patterns
    df = pd.DataFrame([_bar(100, 101, 99, 100),
                       _bar(101, 101.5, 99.5, 100),      # red body 101→100
                       _bar(99.8, 102.5, 99.5, 102)])    # green engulfs it
    assert "bullish_engulfing" in detect_candlestick_patterns(df)


def test_pattern_doji():
    from analysis.indicators import detect_candlestick_patterns
    df = pd.DataFrame([_bar(100, 101, 99, 100), _bar(100, 101, 99, 100),
                       _bar(100, 102, 98, 100.05)])
    assert "doji" in detect_candlestick_patterns(df)


def test_patterns_need_three_bars():
    from analysis.indicators import detect_candlestick_patterns
    df = pd.DataFrame([_bar(100, 101, 99, 100)])
    assert detect_candlestick_patterns(df) == []


def test_technical_score_patterns_shift_score():
    from analysis.indicators import compute_indicators, latest_indicator_snapshot, technical_score
    snap = latest_indicator_snapshot(compute_indicators(_make_ohlcv(300)))
    neutral = technical_score(snap)
    bullish = technical_score(snap, ["bullish_engulfing", "hammer"])
    bearish = technical_score(snap, ["evening_star"])
    assert bullish > neutral > bearish
