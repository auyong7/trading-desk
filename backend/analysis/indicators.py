"""
Technical indicators module.

Computes RSI, MACD, Bollinger Bands, ATR, EMA, SMA — plus ADX, Stochastic,
OBV, rolling VWAP, Keltner Channels, 52-week proximity, and candlestick
patterns (§5.1) — with column names matching the pandas-ta convention used
by the rest of the platform.
"""
import numpy as np
import pandas as pd

_INDICATOR_COLS = [
    "RSI_14",
    "MACD_12_26_9", "MACDh_12_26_9", "MACDs_12_26_9",
    "BBL_20_2.0", "BBM_20_2.0", "BBU_20_2.0", "BBP_20_2.0",
    "ATRr_14",
    "EMA_9", "EMA_21",
    "SMA_50", "SMA_200",
    "ADX_14",
    "STOCHk_14_3", "STOCHd_14_3",
    "OBV", "OBV_SLOPE_20",
    "VWAP_20",
    "KCL_20_2", "KCU_20_2",
    "DIST_52W_HIGH",
    "close",
]


def _ema(series: pd.Series, length: int) -> pd.Series:
    return series.ewm(span=length, adjust=False, min_periods=length).mean()


def _rsi(close: pd.Series, length: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = delta.clip(upper=0).abs()
    avg_gain = gain.ewm(com=length - 1, adjust=False, min_periods=length).mean()
    avg_loss = loss.ewm(com=length - 1, adjust=False, min_periods=length).mean()
    # When avg_loss == 0, RSI is 100 (all gains, no losses)
    rsi = pd.Series(
        np.where(avg_loss == 0, 100.0, 100.0 - (100.0 / (1.0 + avg_gain / avg_loss))),
        index=close.index,
    )
    # Preserve NaN where EWM hasn't warmed up yet
    rsi = rsi.where(avg_gain.notna())
    return rsi


def _macd(close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9):
    ema_fast = close.ewm(span=fast, adjust=False, min_periods=fast).mean()
    ema_slow = close.ewm(span=slow, adjust=False, min_periods=slow).mean()
    macd_line = ema_fast - ema_slow
    # NaN where ema_slow is NaN
    macd_line = macd_line.where(ema_slow.notna())
    signal_line = macd_line.ewm(span=signal, adjust=False, min_periods=signal).mean()
    histogram = macd_line - signal_line
    return macd_line, signal_line, histogram


def _bbands(close: pd.Series, length: int = 20, std: float = 2.0):
    mid = close.rolling(window=length, min_periods=length).mean()
    stddev = close.rolling(window=length, min_periods=length).std(ddof=0)
    upper = mid + std * stddev
    lower = mid - std * stddev
    # BB %B: (close - lower) / (upper - lower)
    band_width = upper - lower
    pct_b = (close - lower) / band_width.replace(0, np.nan)
    return lower, mid, upper, pct_b


def _true_range(high: pd.Series, low: pd.Series, close: pd.Series) -> pd.Series:
    prev_close = close.shift(1)
    return pd.concat([
        high - low,
        (high - prev_close).abs(),
        (low - prev_close).abs(),
    ], axis=1).max(axis=1)


def _atr(high: pd.Series, low: pd.Series, close: pd.Series, length: int = 14) -> pd.Series:
    tr = _true_range(high, low, close)
    atr = tr.ewm(com=length - 1, adjust=False, min_periods=length).mean()
    return atr


def _adx(high: pd.Series, low: pd.Series, close: pd.Series, length: int = 14) -> pd.Series:
    up = high.diff()
    down = -low.diff()
    plus_dm = pd.Series(np.where((up > down) & (up > 0), up, 0.0), index=high.index)
    minus_dm = pd.Series(np.where((down > up) & (down > 0), down, 0.0), index=high.index)
    atr = _atr(high, low, close, length)
    plus_di = 100 * plus_dm.ewm(com=length - 1, adjust=False, min_periods=length).mean() / atr
    minus_di = 100 * minus_dm.ewm(com=length - 1, adjust=False, min_periods=length).mean() / atr
    di_sum = (plus_di + minus_di).replace(0, np.nan)
    dx = 100 * (plus_di - minus_di).abs() / di_sum
    return dx.ewm(com=length - 1, adjust=False, min_periods=length).mean()


def _stochastic(high: pd.Series, low: pd.Series, close: pd.Series,
                length: int = 14, smooth: int = 3):
    ll = low.rolling(window=length, min_periods=length).min()
    hh = high.rolling(window=length, min_periods=length).max()
    span = (hh - ll).replace(0, np.nan)
    k_raw = 100 * (close - ll) / span
    k = k_raw.rolling(window=smooth, min_periods=smooth).mean()
    d = k.rolling(window=smooth, min_periods=smooth).mean()
    return k, d


def _obv(close: pd.Series, volume: pd.Series) -> pd.Series:
    direction = np.sign(close.diff()).fillna(0.0)
    return (direction * volume.fillna(0)).cumsum()


def _vwap_rolling(high: pd.Series, low: pd.Series, close: pd.Series,
                  volume: pd.Series, length: int = 20) -> pd.Series:
    typical = (high + low + close) / 3
    vol = volume.fillna(0)
    pv = (typical * vol).rolling(window=length, min_periods=length).sum()
    v = vol.rolling(window=length, min_periods=length).sum().replace(0, np.nan)
    return pv / v


def compute_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """
    Compute technical indicators on OHLCV data.

    Input: DataFrame with columns [time, open, high, low, close, volume].
    Returns: same DataFrame with indicator columns appended. NaN for rows
    with insufficient history (e.g., SMA_200 needs 200 rows).
    """
    if df.empty or len(df) < 2:
        return df

    df = df.copy()
    close = df["close"]
    high = df["high"]
    low = df["low"]

    df["RSI_14"] = _rsi(close, length=14)

    macd, sig, hist = _macd(close, fast=12, slow=26, signal=9)
    df["MACD_12_26_9"] = macd
    df["MACDs_12_26_9"] = sig
    df["MACDh_12_26_9"] = hist

    bbl, bbm, bbu, bbp = _bbands(close, length=20, std=2.0)
    df["BBL_20_2.0"] = bbl
    df["BBM_20_2.0"] = bbm
    df["BBU_20_2.0"] = bbu
    df["BBP_20_2.0"] = bbp

    df["ATRr_14"] = _atr(high, low, close, length=14)

    df["EMA_9"] = _ema(close, length=9)
    df["EMA_21"] = _ema(close, length=21)
    df["SMA_50"] = close.rolling(window=50, min_periods=50).mean()
    df["SMA_200"] = close.rolling(window=200, min_periods=200).mean()

    df["ADX_14"] = _adx(high, low, close, length=14)

    stoch_k, stoch_d = _stochastic(high, low, close, length=14, smooth=3)
    df["STOCHk_14_3"] = stoch_k
    df["STOCHd_14_3"] = stoch_d

    volume = df["volume"] if "volume" in df.columns else pd.Series(np.nan, index=df.index)
    obv = _obv(close, volume)
    df["OBV"] = obv
    df["OBV_SLOPE_20"] = obv.diff(20)

    df["VWAP_20"] = _vwap_rolling(high, low, close, volume, length=20)

    kc_mid = _ema(close, length=20)
    kc_atr = _atr(high, low, close, length=20)
    df["KCL_20_2"] = kc_mid - 2 * kc_atr
    df["KCU_20_2"] = kc_mid + 2 * kc_atr

    # % below the 52-week (252-bar) high; 0 = at the high
    high_52w = high.rolling(window=252, min_periods=60).max()
    df["DIST_52W_HIGH"] = (high_52w - close) / high_52w.replace(0, np.nan) * 100

    return df


# ─── candlestick patterns (§5.1) ─────────────────────────────────────────────

BULLISH_PATTERNS = {"hammer", "bullish_engulfing", "morning_star"}
BEARISH_PATTERNS = {"shooting_star", "bearish_engulfing", "evening_star"}


def detect_candlestick_patterns(df: pd.DataFrame) -> list[str]:
    """
    Detect single/multi-bar candlestick patterns on the LAST bar of the frame.
    Shape-based (no trend filter); returns pattern names, possibly empty.
    """
    if df is None or len(df) < 3:
        return []
    last3 = df.iloc[-3:][["open", "high", "low", "close"]].astype(float)
    (o1, h1, l1, c1), (o2, h2, l2, c2), (o3, h3, l3, c3) = last3.values

    patterns: list[str] = []
    body = abs(c3 - o3)
    span = h3 - l3
    upper = h3 - max(o3, c3)
    lower = min(o3, c3) - l3

    if span > 0 and body <= 0.1 * span:
        patterns.append("doji")
    if body > 0 and lower >= 2 * body and upper <= body:
        patterns.append("hammer")
    if body > 0 and upper >= 2 * body and lower <= body:
        patterns.append("shooting_star")

    prev_body = abs(c2 - o2)
    if prev_body > 0 and body > 0:
        if c2 < o2 and c3 > o3 and c3 >= o2 and o3 <= c2:
            patterns.append("bullish_engulfing")
        if c2 > o2 and c3 < o3 and o3 >= c2 and c3 <= o2:
            patterns.append("bearish_engulfing")

    body1 = abs(c1 - o1)
    mid1 = (o1 + c1) / 2
    small_middle = prev_body <= 0.5 * body1 if body1 > 0 else False
    if body1 > 0 and small_middle:
        if c1 < o1 and c3 > o3 and c3 >= mid1:
            patterns.append("morning_star")
        if c1 > o1 and c3 < o3 and c3 <= mid1:
            patterns.append("evening_star")

    return patterns


def latest_indicator_snapshot(df: pd.DataFrame) -> dict:
    """
    Return the most recent row's indicator values as {column: float | None}.
    Input df must have been processed by compute_indicators().
    """
    if df.empty:
        return {}
    last = df.iloc[-1]
    return {
        col: (None if pd.isna(last[col]) else float(last[col]))
        for col in _INDICATOR_COLS
        if col in df.columns
    }


def _weighted(parts: list[tuple[float, float]]) -> float | None:
    """Weighted average of (score, weight) pairs; None when empty."""
    total = sum(w for _, w in parts)
    if not parts or total == 0:
        return None
    return sum(s * w for s, w in parts) / total


def technical_score(snapshot: dict, patterns: list[str] | None = None) -> float:
    """
    Convert an indicator snapshot to a 0–100 bull/bear score using the §5.1
    component weighting: trend 30%, momentum 25%, volume 20%, volatility/
    support-resistance 15%, patterns 10%. Components without data are excluded
    and weights redistribute. Returns 50.0 if nothing is usable.
    """
    # ── trend (30%): EMA cross, SMA cross, ADX strength as direction amplifier
    trend_parts: list[tuple[float, float]] = []
    ema9, ema21 = snapshot.get("EMA_9"), snapshot.get("EMA_21")
    trend_up = None
    if ema9 is not None and ema21 is not None:
        trend_up = ema9 > ema21
        trend_parts.append((70.0 if trend_up else 30.0, 0.4))
    sma50, sma200 = snapshot.get("SMA_50"), snapshot.get("SMA_200")
    if sma50 is not None and sma200 is not None:
        trend_parts.append((70.0 if sma50 > sma200 else 30.0, 0.3))
    adx = snapshot.get("ADX_14")
    if adx is not None and trend_up is not None:
        if adx >= 25:   # strong trend: amplify the EMA direction
            trend_parts.append((80.0 if trend_up else 20.0, 0.3))
        elif adx < 20:  # no trend
            trend_parts.append((50.0, 0.3))

    # ── momentum (25%): RSI, MACD histogram, stochastic
    mom_parts: list[tuple[float, float]] = []
    rsi = snapshot.get("RSI_14")
    if rsi is not None:
        mom_parts.append((float(rsi), 0.5))
    macd_hist = snapshot.get("MACDh_12_26_9")
    if macd_hist is not None:
        mom_parts.append((75.0 if macd_hist > 0 else 25.0, 0.3))
    stoch_k = snapshot.get("STOCHk_14_3")
    if stoch_k is not None:
        # oversold = mean-reversion bullish, overbought = bearish
        stoch_score = 70.0 if stoch_k < 20 else 30.0 if stoch_k > 80 else 50.0
        mom_parts.append((stoch_score, 0.2))

    # ── volume confirmation (20%): OBV slope, price vs rolling VWAP
    vol_parts: list[tuple[float, float]] = []
    obv_slope = snapshot.get("OBV_SLOPE_20")
    if obv_slope is not None:
        vol_parts.append((70.0 if obv_slope > 0 else 30.0, 0.6))
    vwap = snapshot.get("VWAP_20")
    close = snapshot.get("close")
    if vwap is not None and close is not None:
        vol_parts.append((65.0 if close > vwap else 35.0, 0.4))

    # ── volatility / support-resistance (15%): BB %B, 52-week proximity
    vola_parts: list[tuple[float, float]] = []
    bb_pct = snapshot.get("BBP_20_2.0")
    if bb_pct is not None:
        vola_parts.append((max(0.0, min(100.0, 100.0 - bb_pct * 70.0)), 0.6))
    dist_high = snapshot.get("DIST_52W_HIGH")
    if dist_high is not None:
        # at the 52w high → 75 (breakout zone); 50%+ below → 25
        vola_parts.append((max(25.0, 75.0 - float(dist_high)), 0.4))

    # ── candlestick patterns (10%)
    pattern_score = None
    if patterns:
        bull = sum(1 for p in patterns if p in BULLISH_PATTERNS)
        bear = sum(1 for p in patterns if p in BEARISH_PATTERNS)
        pattern_score = max(20.0, min(80.0, 50.0 + 15.0 * (bull - bear)))

    components: list[tuple[float, float]] = []
    for score, weight in [(_weighted(trend_parts), 0.30),
                          (_weighted(mom_parts), 0.25),
                          (_weighted(vol_parts), 0.20),
                          (_weighted(vola_parts), 0.15),
                          (pattern_score, 0.10)]:
        if score is not None:
            components.append((score, weight))

    result = _weighted(components)
    return round(result, 2) if result is not None else 50.0
