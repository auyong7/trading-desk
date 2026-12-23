"""Engine tests: fill timing, frictions, stops/targets, sizing, portfolio limits."""
import pandas as pd
import pytest

from backtest.engine import run_backtest
from backtest.slippage import BacktestConfig
from tests.backtest_fixtures import make_frame

FLAT = BacktestConfig(use_tier_slippage=False)  # deterministic 0.002 slippage


def _signals(df, entry_idx=(), exit_idx=()):
    entries = pd.Series(False, index=df.index)
    exits = pd.Series(False, index=df.index)
    for i in entry_idx:
        entries.iloc[i] = True
    for i in exit_idx:
        exits.iloc[i] = True
    return entries, exits


def test_entry_fills_next_open_with_slippage_and_commission():
    df = make_frame(closes=[100, 101, 102, 103, 104],
                    opens=[100, 100, 101, 102, 103],
                    highs=[101]*5, lows=[99]*5)
    result = run_backtest({"XYZ": df}, lambda d: _signals(d, entry_idx=[0]), FLAT)
    assert len(result.trades) == 1
    trade = result.trades[0]
    # signal at bar0 close → fill at bar1 open 100 * (1 + 0.002)
    assert trade["entry_price"] == pytest.approx(100.2)
    assert trade["entry_date"] == df.index[1]
    # budget 5% of 100k = 5000; shares = int(5000 / (100.2 * 1.001)) = 49
    assert trade["shares"] == 49


def test_exit_signal_fills_next_open():
    df = make_frame(closes=[100, 100, 110, 110, 110],
                    opens=[100, 100, 100, 110, 111],
                    highs=[112]*5, lows=[99]*5)
    result = run_backtest(
        {"XYZ": df}, lambda d: _signals(d, entry_idx=[0], exit_idx=[3]), FLAT)
    trade = result.trades[0]
    assert trade["exit_reason"] == "signal"
    assert trade["exit_date"] == df.index[4]
    assert trade["exit_price"] == pytest.approx(111 * 0.998)
    # full round-trip P&L: proceeds(49 × 110.778 × 0.999) − cost(49 × 100.2 × 1.001)
    assert trade["pnl"] == pytest.approx(49 * 110.778 * 0.999 - 49 * 100.2 * 1.001, abs=0.01)


def test_stop_loss_triggers_at_stop_price():
    # entry fill 100.2 → stop = 100.2 * 0.93 = 93.186
    df = make_frame(closes=[100, 100, 98, 92, 92],
                    opens=[100, 100, 99, 98, 92],
                    highs=[101, 101, 100, 99, 93],
                    lows=[99, 99, 97, 90, 91])
    result = run_backtest({"XYZ": df}, lambda d: _signals(d, entry_idx=[0]), FLAT)
    trade = result.trades[0]
    assert trade["exit_reason"] == "stop_loss"
    assert trade["exit_date"] == df.index[3]
    assert trade["exit_price"] == pytest.approx(93.186 * 0.998)


def test_gap_below_stop_fills_at_open():
    df = make_frame(closes=[100, 100, 88, 88, 88],
                    opens=[100, 100, 90, 88, 88],
                    highs=[101, 101, 91, 89, 89],
                    lows=[99, 99, 87, 87, 87])
    result = run_backtest({"XYZ": df}, lambda d: _signals(d, entry_idx=[0]), FLAT)
    trade = result.trades[0]
    assert trade["exit_reason"] == "stop_loss"
    assert trade["exit_price"] == pytest.approx(90 * 0.998)  # open, not the stop


def test_stop_triggers_on_the_entry_bar():
    """External audit BT-3: a 50% fall on the entry day went through unstopped."""
    df = make_frame(closes=[100, 50, 50], opens=[100, 100, 50],
                    highs=[101, 101, 51], lows=[99, 49, 49])
    trade, = run_backtest({"XYZ": df}, lambda d: _signals(d, entry_idx=[0]), FLAT).trades
    assert trade["exit_reason"] == "stop_loss"
    assert trade["entry_date"] == trade["exit_date"] == df.index[1]
    assert trade["exit_price"] == pytest.approx(93.186 * 0.998)


def test_target_triggers_on_the_entry_bar_but_the_stop_wins_a_tie():
    df = make_frame(closes=[100, 110, 110], opens=[100, 100, 110],
                    highs=[101, 125, 111], lows=[99, 99, 109])
    trade, = run_backtest({"XYZ": df}, lambda d: _signals(d, entry_idx=[0]), FLAT).trades
    assert trade["exit_reason"] == "take_profit"
    assert trade["exit_price"] == pytest.approx(120.24 * 0.998)
    df.iloc[1, df.columns.get_loc("low")] = 90
    trade, = run_backtest({"XYZ": df}, lambda d: _signals(d, entry_idx=[0]), FLAT).trades
    assert trade["exit_reason"] == "stop_loss"


def test_entry_bar_exit_does_not_free_a_slot_at_the_same_open():
    """The stop is hit after the open, so another entry can't use its slot."""
    crash = make_frame(closes=[100, 50, 50], opens=[100, 100, 50],
                       highs=[101, 101, 51], lows=[99, 49, 49])
    calm = make_frame(closes=[100, 100, 100])
    config = BacktestConfig(use_tier_slippage=False, max_positions=1)
    result = run_backtest({"A": crash, "B": calm}, lambda d: _signals(d, entry_idx=[0]), config)
    assert [t["symbol"] for t in result.trades] == ["A"]


def test_take_profit_triggers_at_target():
    # target = 100.2 * 1.20 = 120.24
    df = make_frame(closes=[100, 100, 110, 122, 122],
                    opens=[100, 100, 105, 112, 122],
                    highs=[101, 101, 111, 125, 123],
                    lows=[99, 99, 104, 111, 121])
    result = run_backtest({"XYZ": df}, lambda d: _signals(d, entry_idx=[0]), FLAT)
    trade = result.trades[0]
    assert trade["exit_reason"] == "take_profit"
    assert trade["exit_price"] == pytest.approx(120.24 * 0.998)


def test_open_position_closed_at_end_of_data():
    df = make_frame(closes=[100, 102, 104], opens=[100, 100, 103],
                    highs=[105]*3, lows=[99]*3)
    result = run_backtest({"XYZ": df}, lambda d: _signals(d, entry_idx=[0]), FLAT)
    assert len(result.trades) == 1
    assert result.trades[0]["exit_reason"] == "end_of_data"
    assert result.equity_curve.iloc[-1] > 0


def test_max_positions_respected():
    frames = {f"S{i}": make_frame(closes=[100, 101, 102, 103, 104],
                                  highs=[110]*5, lows=[95]*5) for i in range(5)}
    config = BacktestConfig(use_tier_slippage=False, max_positions=2, position_size=0.05)
    result = run_backtest(frames, lambda d: _signals(d, entry_idx=[0]), config)
    # entries all pend on the same bar; only 2 can open
    assert len(result.trades) == 2


def test_no_signal_produces_no_trades_and_flat_equity():
    df = make_frame(closes=[100, 101, 102])
    result = run_backtest({"XYZ": df}, lambda d: _signals(d), FLAT)
    assert result.trades == []
    assert (result.equity_curve == FLAT.initial_capital).all()


def test_equity_curve_marks_open_positions_to_market():
    df = make_frame(closes=[100, 100, 120, 120],
                    opens=[100, 100, 100, 120],
                    highs=[100, 100, 120, 120],  # high == target-ish but keep below
                    lows=[99]*4)
    config = BacktestConfig(use_tier_slippage=False, take_profit_pct=1.0)  # no TP
    result = run_backtest({"XYZ": df}, lambda d: _signals(d, entry_idx=[0]), config)
    # bar2 close 120 vs entry 100.2 → unrealized gain visible in curve
    assert result.equity_curve.iloc[2] > config.initial_capital
