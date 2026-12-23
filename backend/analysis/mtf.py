"""
Multi-timeframe (MTF) score aggregation (master plan §5.4).

Daily bars are resampled to weekly/monthly (and hourly bars to 4H when
intraday data exists); each frame gets the standard technical score, then
higher timeframes vote with more weight. Frames without enough history are
skipped and their weight redistributes, so a symbol with only a year of
dailies still scores on 1D + 1W.
"""
import pandas as pd

from analysis.indicators import (
    compute_indicators,
    detect_candlestick_patterns,
    latest_indicator_snapshot,
    technical_score,
)

WEIGHTS = {"1M": 0.30, "1W": 0.30, "1D": 0.25, "4H": 0.15}
_MIN_BARS = {"1M": 24, "1W": 30, "1D": 60, "4H": 60}
_RESAMPLE_RULES = {"1W": "W-FRI", "1M": "ME", "4H": "4h"}


def resample_ohlcv(df: pd.DataFrame, rule: str) -> pd.DataFrame:
    """Aggregate an OHLCV frame (with a `time` column) to a larger timeframe."""
    out = (df.set_index("time")
             .resample(rule)
             .agg({"open": "first", "high": "max", "low": "min",
                   "close": "last", "volume": "sum"})
             .dropna(subset=["close"])
             .reset_index())
    return out


def timeframe_score(df: pd.DataFrame, min_bars: int) -> float | None:
    """Technical score for one frame, or None when history is too short."""
    if df is None or len(df) < min_bars:
        return None
    ind = compute_indicators(df.copy())
    snapshot = latest_indicator_snapshot(ind)
    return technical_score(snapshot, detect_candlestick_patterns(ind))


def compute_mtf(daily: pd.DataFrame,
                hourly: pd.DataFrame | None = None) -> dict:
    """
    §5.4 MTF result: weighted composite, per-timeframe scores, and alignment.

    Alignment: aligned_bull/bear when ≥75% of scored frames agree direction
    (score >60 bullish, <40 bearish) — the plan's "3 of 4 timeframes" rule,
    generalized to however many frames had enough data. Mixed = wait.
    """
    frames: dict[str, pd.DataFrame] = {"1D": daily}
    if daily is not None and not daily.empty:
        frames["1W"] = resample_ohlcv(daily, _RESAMPLE_RULES["1W"])
        frames["1M"] = resample_ohlcv(daily, _RESAMPLE_RULES["1M"])
    if hourly is not None and not hourly.empty:
        frames["4H"] = resample_ohlcv(hourly, _RESAMPLE_RULES["4H"])

    scores: dict[str, float] = {}
    for tf, frame in frames.items():
        score = timeframe_score(frame, _MIN_BARS[tf])
        if score is not None:
            scores[tf] = score

    if not scores:
        return {"composite": 50.0, "by_timeframe": {}, "alignment": "mixed"}

    total_weight = sum(WEIGHTS[tf] for tf in scores)
    composite = round(sum(s * WEIGHTS[tf] for tf, s in scores.items()) / total_weight, 2)

    n = len(scores)
    bull = sum(1 for s in scores.values() if s > 60)
    bear = sum(1 for s in scores.values() if s < 40)
    if n >= 2 and bull / n >= 0.75:
        alignment = "aligned_bull"
    elif n >= 2 and bear / n >= 0.75:
        alignment = "aligned_bear"
    else:
        alignment = "mixed"

    return {"composite": composite, "by_timeframe": scores, "alignment": alignment}
