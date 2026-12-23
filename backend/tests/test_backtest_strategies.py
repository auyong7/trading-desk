"""Strategy template tests: registry integrity + each template fires on an engineered pattern."""
import numpy as np
import pytest

from backtest.strategies import (
    STRATEGY_REGISTRY,
    bollinger_reversion,
    ema_crossover,
    gap_fade,
    get_strategy,
    momentum_breakout,
    post_earnings_breakout,
    pre_earnings_runup,
    rolling_technical_score,
    rsi_extremes,
    score_threshold,
    trend_rsi_pullback,
)
from tests.backtest_fixtures import make_frame, trending_frame


def test_registry_has_ten_templates_across_four_categories():
    assert len(STRATEGY_REGISTRY) == 10
    categories = {meta["category"] for meta in STRATEGY_REGISTRY.values()}
    assert categories == {"trend_following", "mean_reversion", "event_driven", "score_driven"}
    for meta in STRATEGY_REGISTRY.values():
        assert callable(meta["fn"]) and isinstance(meta["params"], dict)


def test_get_strategy_unknown_raises():
    with pytest.raises(KeyError):
        get_strategy("does_not_exist")


def _assert_signal_shape(df, entries, exits):
    assert entries.index.equals(df.index) and exits.index.equals(df.index)
    assert entries.dtype == bool and exits.dtype == bool


def test_ema_crossover_fires_on_v_shape():
    closes = np.concatenate([np.linspace(100, 60, 60), np.linspace(60, 120, 60)])
    df = make_frame(closes)
    entries, exits = ema_crossover(df)
    _assert_signal_shape(df, entries, exits)
    assert entries.any()  # fast crosses above slow during the recovery


def test_momentum_breakout_fires_on_new_high_with_volume():
    closes = np.concatenate([np.full(40, 100.0), [112.0]])
    df = make_frame(closes)
    df.loc[df.index[-1], "volume"] = 10_000_000  # 10x the 1M baseline
    entries, _ = momentum_breakout(df, lookback=30)
    assert bool(entries.iloc[-1])


def test_trend_rsi_pullback_stays_flat_without_uptrend():
    closes = np.linspace(100, 40, 250)  # persistent downtrend: SMA50 < SMA200
    df = make_frame(closes)
    entries, _ = trend_rsi_pullback(df)
    assert not entries.any()


def test_bollinger_reversion_fires_on_plunge():
    closes = np.concatenate([np.full(30, 100.0), [80.0]])
    df = make_frame(closes)
    entries, _ = bollinger_reversion(df)
    assert bool(entries.iloc[-1])


def test_rsi_extremes_fires_after_persistent_selling():
    closes = np.linspace(100, 70, 30)
    df = make_frame(closes)
    entries, _ = rsi_extremes(df)
    assert entries.any()


def test_gap_fade_fires_on_down_gap_and_exits_after_hold():
    closes = [100.0, 100.0, 94.0, 94.0, 94.0, 94.0]
    opens = [100.0, 100.0, 93.0, 94.0, 94.0, 94.0]  # -7% open gap on bar 2
    df = make_frame(closes, opens=opens)
    entries, exits = gap_fade(df, gap_pct=4.0, hold_days=3)
    assert bool(entries.iloc[2])
    assert bool(exits.iloc[5])


@pytest.mark.parametrize("name", ["post_earnings_breakout", "pre_earnings_runup"])
def test_earnings_strategies_are_withdrawn(name):
    """External audit BT-2: no announcement dates or EPS surprises to test them on."""
    with pytest.raises(KeyError, match="withdrawn"):
        get_strategy(name)


def test_event_strategies_flat_without_earnings_columns():
    df = make_frame(np.full(50, 100.0))
    for fn in (post_earnings_breakout, pre_earnings_runup):
        entries, exits = fn(df)
        assert not entries.any() and not exits.any()


def test_post_earnings_breakout_fires_on_beat_plus_breakout():
    closes = np.concatenate([np.full(40, 100.0), [115.0]])
    df = make_frame(closes)
    df["earnings_report"] = False
    df["eps_beat_pct"] = float("nan")
    df.loc[df.index[-1], "earnings_report"] = True
    df.loc[df.index[-1], "eps_beat_pct"] = 5.0
    entries, _ = post_earnings_breakout(df)
    assert bool(entries.iloc[-1])


def test_pre_earnings_runup_enters_and_exits_around_report():
    df = make_frame(np.full(30, 100.0))
    report = df.index[-1]
    df["days_to_earnings"] = [(report - d).days for d in df.index]
    entries, exits = pre_earnings_runup(df, days_before=14)
    assert entries.sum() == 1
    assert bool(exits.iloc[-1])
    # the entry lands on the first bar with ≤14 calendar days to the report
    assert (df.loc[entries, "days_to_earnings"] <= 14).all()


def test_rolling_technical_score_bounded():
    score = rolling_technical_score(trending_frame(260))
    assert ((score >= 0) & (score <= 100)).all()


def test_score_threshold_signals_are_boolean_and_exclusive():
    df = trending_frame(260)
    entries, exits = score_threshold(df, score_entry=60.0, score_exit=45.0)
    _assert_signal_shape(df, entries.astype(bool), exits.astype(bool))
    assert not (entries & exits).any()  # entry/exit thresholds don't overlap
