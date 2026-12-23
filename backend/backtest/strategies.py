"""
Pre-built strategy templates (master plan §7.2).

Each template is a pure function `fn(df, **params) -> (entries, exits)` where
entries/exits are boolean Series aligned to the frame's index. Signals fire on
bar close; the engine fills at the next bar's open. All templates are
long/flat — short support arrives with the Phase 5 execution engine.

Event-driven templates require the earnings columns added by
`backtest.data.attach_earnings_events`; without them they stay flat.
Options-strategy templates (category 5) are deferred: the options_chain table
only holds snapshots from Phase 2 onward, so there is no historical surface
to backtest against.
"""
import pandas as pd

from analysis.indicators import compute_indicators, technical_score

_SCORE_COLS = ["RSI_14", "MACDh_12_26_9", "EMA_9", "EMA_21",
               "SMA_50", "SMA_200", "BBP_20_2.0"]


def rolling_technical_score(df: pd.DataFrame) -> pd.Series:
    """Per-bar 0-100 technical score using the canonical Phase 2 scorer."""
    idf = compute_indicators(df)
    cols = [c for c in _SCORE_COLS if c in idf.columns]
    if not cols:
        return pd.Series(50.0, index=df.index)
    records = idf[cols].to_dict("records")
    scores = [
        technical_score({k: (None if pd.isna(v) else float(v)) for k, v in row.items()})
        for row in records
    ]
    return pd.Series(scores, index=df.index)


def _crossover(a: pd.Series, b: pd.Series) -> pd.Series:
    """True where a crosses above b."""
    return (a > b) & (a.shift(1) <= b.shift(1))


def _flat(df: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    empty = pd.Series(False, index=df.index)
    return empty, empty.copy()


def _exit_after(entries: pd.Series, hold_days: int) -> pd.Series:
    """Time-based exit: N bars after each entry signal."""
    return entries.shift(hold_days, fill_value=False)


# ─── Category 1: Trend following ─────────────────────────────────────────────

def ema_crossover(df, fast: int = 9, slow: int = 21):
    ema_fast = df["close"].ewm(span=fast, adjust=False, min_periods=fast).mean()
    ema_slow = df["close"].ewm(span=slow, adjust=False, min_periods=slow).mean()
    return _crossover(ema_fast, ema_slow), _crossover(ema_slow, ema_fast)


def momentum_breakout(df, lookback: int = 252, volume_mult: float = 1.5):
    prior_high = df["close"].rolling(lookback, min_periods=lookback // 2).max().shift(1)
    avg_volume = df["volume"].rolling(20, min_periods=20).mean()
    entries = (df["close"] > prior_high) & (df["volume"] > volume_mult * avg_volume)
    sma50 = df["close"].rolling(50, min_periods=50).mean()
    exits = df["close"] < sma50
    return entries.fillna(False), exits.fillna(False)


def trend_rsi_pullback(df, rsi_entry: float = 40.0, rsi_exit: float = 60.0):
    idf = compute_indicators(df)
    if "RSI_14" not in idf.columns:
        return _flat(df)
    uptrend = idf["SMA_50"] > idf["SMA_200"]
    entries = uptrend & (idf["RSI_14"] < rsi_entry)
    exits = idf["RSI_14"] > rsi_exit
    return entries.fillna(False), exits.fillna(False)


# ─── Category 2: Mean reversion ──────────────────────────────────────────────

def bollinger_reversion(df):
    idf = compute_indicators(df)
    if "BBL_20_2.0" not in idf.columns:
        return _flat(df)
    entries = idf["close"] < idf["BBL_20_2.0"]
    exits = idf["close"] >= idf["BBM_20_2.0"]
    return entries.fillna(False), exits.fillna(False)


def rsi_extremes(df, rsi_entry: float = 30.0, rsi_exit: float = 55.0):
    idf = compute_indicators(df)
    if "RSI_14" not in idf.columns:
        return _flat(df)
    entries = idf["RSI_14"] < rsi_entry
    exits = idf["RSI_14"] > rsi_exit
    return entries.fillna(False), exits.fillna(False)


def gap_fade(df, gap_pct: float = 4.0, hold_days: int = 3):
    gap = df["open"] / df["close"].shift(1) - 1
    entries = (gap <= -gap_pct / 100).fillna(False)
    return entries, _exit_after(entries, hold_days)


# ─── Category 3: Event-driven ────────────────────────────────────────────────

def post_earnings_breakout(df, hold_days: int = 20, breakout_window: int = 20):
    if "earnings_report" not in df.columns:
        return _flat(df)
    beat = df["eps_beat_pct"].where(df["earnings_report"]).ffill(limit=5) > 0
    recent_report = df["earnings_report"].rolling(5, min_periods=1).max().astype(bool)
    prior_high = df["high"].rolling(breakout_window, min_periods=breakout_window).max().shift(1)
    entries = (recent_report & beat & (df["close"] > prior_high)).fillna(False)
    return entries, _exit_after(entries, hold_days)


def pre_earnings_runup(df, days_before: int = 14):
    if "days_to_earnings" not in df.columns:
        return _flat(df)
    days = df["days_to_earnings"]
    entries = ((days <= days_before) & (days.shift(1) > days_before)).fillna(False)
    exits = (days <= 1).fillna(False)
    return entries, exits


# ─── Category 4: AI / score-driven ───────────────────────────────────────────

def _composite_or_technical(df: pd.DataFrame) -> pd.Series:
    """Prefer the persisted per-day composite (attach_score_history) and fall
    back to the rolling technical score on bars before history began."""
    technical = rolling_technical_score(df)
    if "composite_score" in df.columns and df["composite_score"].notna().any():
        return df["composite_score"].fillna(technical)
    return technical


def score_threshold(df, score_entry: float = 75.0, score_exit: float = 50.0):
    score = _composite_or_technical(df)
    return score > score_entry, score < score_exit


def score_with_confirmation(df, score_entry: float = 70.0, score_exit: float = 50.0):
    idf = compute_indicators(df)
    score = _composite_or_technical(df)
    macd_hist = idf.get("MACDh_12_26_9", pd.Series(0.0, index=df.index))
    entries = ((score > score_entry) & (macd_hist > 0)).fillna(False)
    exits = score < score_exit
    return entries, exits


# External audit 2026-12-22 BT-2. To bring these back, attach_earnings_events
# needs real announcement dates and eps_beat_pct filled in.
_NO_EARNINGS_DATA = ("the platform stores fiscal quarter-ends, not announcement dates, "
                     "and no EPS surprises, so results would be meaningless")

STRATEGY_REGISTRY: dict[str, dict] = {
    "ema_crossover": {
        "fn": ema_crossover, "category": "trend_following",
        "description": "Long on fast/slow EMA cross up, exit on cross down",
        "params": {"fast": 9, "slow": 21},
    },
    "momentum_breakout": {
        "fn": momentum_breakout, "category": "trend_following",
        "description": "52-week-high breakout with volume confirmation, exit below SMA50",
        "params": {"lookback": 252, "volume_mult": 1.5},
    },
    "trend_rsi_pullback": {
        "fn": trend_rsi_pullback, "category": "trend_following",
        "description": "Uptrend (SMA50>SMA200) + RSI pullback entry, RSI recovery exit",
        "params": {"rsi_entry": 40.0, "rsi_exit": 60.0},
    },
    "bollinger_reversion": {
        "fn": bollinger_reversion, "category": "mean_reversion",
        "description": "Buy closes below the lower Bollinger band, exit at the mid band",
        "params": {},
    },
    "rsi_extremes": {
        "fn": rsi_extremes, "category": "mean_reversion",
        "description": "Buy RSI oversold, exit on recovery",
        "params": {"rsi_entry": 30.0, "rsi_exit": 55.0},
    },
    "gap_fade": {
        "fn": gap_fade, "category": "mean_reversion",
        "description": "Fade large down gaps, time-based exit",
        "params": {"gap_pct": 4.0, "hold_days": 3},
    },
    "post_earnings_breakout": {
        "fn": post_earnings_breakout, "category": "event_driven",
        "description": "EPS beat + technical breakout within 5 days of the report",
        "params": {"hold_days": 20, "breakout_window": 20},
        "withdrawn": _NO_EARNINGS_DATA,
    },
    "pre_earnings_runup": {
        "fn": pre_earnings_runup, "category": "event_driven",
        "description": "Enter ~14 days before a scheduled report, exit the day before",
        "params": {"days_before": 14},
        "withdrawn": _NO_EARNINGS_DATA,
    },
    "score_threshold": {
        "fn": score_threshold, "category": "score_driven",
        "description": "Long when the rolling technical score crosses the bullish threshold",
        "params": {"score_entry": 75.0, "score_exit": 50.0},
    },
    "score_with_confirmation": {
        "fn": score_with_confirmation, "category": "score_driven",
        "description": "Technical score threshold with MACD histogram confirmation",
        "params": {"score_entry": 70.0, "score_exit": 50.0},
    },
}


def available_strategies() -> dict[str, dict]:
    return {name: meta for name, meta in sorted(STRATEGY_REGISTRY.items())
            if "withdrawn" not in meta}


def get_strategy(name: str) -> dict:
    if name not in STRATEGY_REGISTRY:
        raise KeyError(f"Unknown strategy '{name}'. Available: {list(available_strategies())}")
    meta = STRATEGY_REGISTRY[name]
    if "withdrawn" in meta:
        raise KeyError(f"Strategy '{name}' is withdrawn: {meta['withdrawn']}")
    return meta
