"""Shared synthetic OHLCV builders for the backtest test files (not a test module)."""
import numpy as np
import pandas as pd


def make_frame(closes, opens=None, highs=None, lows=None, volume=1_000_000,
               start="2024-01-02") -> pd.DataFrame:
    """Build an OHLCV frame from explicit close prices on business days."""
    closes = np.asarray(closes, dtype=float)
    index = pd.bdate_range(start, periods=len(closes))
    opens = np.asarray(opens, dtype=float) if opens is not None else closes * 0.999
    highs = np.asarray(highs, dtype=float) if highs is not None else np.maximum(opens, closes) * 1.005
    lows = np.asarray(lows, dtype=float) if lows is not None else np.minimum(opens, closes) * 0.995
    return pd.DataFrame({
        "open": opens, "high": highs, "low": lows, "close": closes,
        "volume": float(volume),
    }, index=index)


def trending_frame(n=300, start_price=100.0, drift=0.002, seed=42) -> pd.DataFrame:
    """A gently up-trending random walk — enough history for SMA200 etc."""
    rng = np.random.default_rng(seed)
    closes = start_price * np.cumprod(1 + rng.normal(drift, 0.01, n))
    return make_frame(closes)
