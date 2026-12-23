from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest


def _make_5m_bars(n: int = 24) -> pd.DataFrame:
    """24 five-minute bars = 2 hours of data."""
    base_time = datetime(2024, 1, 8, 9, 0, 0, tzinfo=timezone.utc)
    rows = []
    price = 150.0
    for i in range(n):
        rows.append({
            "time": base_time + timedelta(minutes=5 * i),
            "open": price,
            "high": price + 0.5,
            "low": price - 0.3,
            "close": price + 0.2,
            "volume": 10_000,
        })
        price += 0.1
    return pd.DataFrame(rows)


def test_aggregate_bars_5m_to_1h_produces_correct_count():
    from analysis.aggregation import aggregate_bars
    df = _make_5m_bars(24)  # 2 hours
    result = aggregate_bars(df, "1h")
    assert len(result) == 2


def test_aggregate_bars_open_is_first_close_is_last():
    from analysis.aggregation import aggregate_bars
    df = _make_5m_bars(12)  # 1 hour of bars
    result = aggregate_bars(df, "1h")
    assert len(result) == 1
    assert result.iloc[0]["open"] == df.iloc[0]["open"]
    assert result.iloc[0]["close"] == df.iloc[-1]["close"]


def test_aggregate_bars_high_is_max_low_is_min():
    from analysis.aggregation import aggregate_bars
    df = _make_5m_bars(12)
    result = aggregate_bars(df, "1h")
    assert result.iloc[0]["high"] == df["high"].max()
    assert result.iloc[0]["low"] == df["low"].min()


def test_aggregate_bars_volume_is_sum():
    from analysis.aggregation import aggregate_bars
    df = _make_5m_bars(12)
    result = aggregate_bars(df, "1h")
    assert result.iloc[0]["volume"] == df["volume"].sum()


def test_aggregate_bars_to_1d():
    from analysis.aggregation import aggregate_bars
    # 78 five-minute bars cover exactly one trading day (6.5 hours)
    df = _make_5m_bars(78)
    result = aggregate_bars(df, "1d")
    assert len(result) == 1


def test_aggregate_bars_invalid_tf_raises():
    from analysis.aggregation import aggregate_bars
    df = _make_5m_bars(12)
    with pytest.raises(ValueError, match="Unsupported"):
        aggregate_bars(df, "3m")


def test_aggregate_bars_empty_df_returns_empty():
    from analysis.aggregation import aggregate_bars
    df = pd.DataFrame(columns=["time", "open", "high", "low", "close", "volume"])
    result = aggregate_bars(df, "1h")
    assert result.empty


def test_aggregate_bars_preserves_timezone():
    from analysis.aggregation import aggregate_bars
    df = _make_5m_bars(12)
    result = aggregate_bars(df, "1h")
    assert result.iloc[0]["time"].tzinfo is not None
