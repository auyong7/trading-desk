"""Metric math on deterministic series."""
import pandas as pd
import pytest

from backtest.metrics import compute_metrics, max_drawdown_pct


def _equity(values, start="2024-01-02"):
    return pd.Series(values, index=pd.bdate_range(start, periods=len(values)), dtype=float)


def test_max_drawdown():
    equity = _equity([100, 110, 99, 105, 120])
    # peak 110 → trough 99: 10% drawdown
    assert max_drawdown_pct(equity) == pytest.approx(10.0)


def test_total_and_annual_return():
    equity = _equity([100_000] + [100_000] * 250 + [120_000])
    m = compute_metrics(equity, [])
    assert m["total_return_pct"] == pytest.approx(20.0)
    assert m["annual_return_pct"] > 0


def test_trade_statistics():
    trades = [
        {"pnl": 200.0, "holding_days": 5},
        {"pnl": 100.0, "holding_days": 3},
        {"pnl": -50.0, "holding_days": 2},
        {"pnl": -50.0, "holding_days": 2},
    ]
    m = compute_metrics(_equity([100, 101, 102]), trades)
    assert m["num_trades"] == 4
    assert m["win_rate_pct"] == pytest.approx(50.0)
    assert m["profit_factor"] == pytest.approx(300.0 / 100.0)
    assert m["avg_win_loss_ratio"] == pytest.approx(150.0 / 50.0)
    assert m["avg_holding_days"] == pytest.approx(3.0)


def test_sharpe_positive_for_steady_gains():
    equity = _equity([100 * (1.001 ** i) for i in range(100)])
    m = compute_metrics(equity, [])
    assert m["sharpe_ratio"] > 5  # near-riskless steady climb


def test_ratios_are_measured_above_the_risk_free_rate():
    """Earning exactly the bill rate is no skill: both ratios are about zero."""
    daily = 0.05 / 252
    values = [100_000.0]
    for i in range(252):
        values.append(values[-1] * (1 + daily + (0.001 if i % 2 else -0.001)))
    equity = _equity(values)
    assert compute_metrics(equity, [])["sharpe_ratio"] > 2
    m = compute_metrics(equity, [], risk_free_pct=5.0)
    assert m["sharpe_ratio"] == pytest.approx(0.0, abs=0.01)
    assert m["sortino_ratio"] == pytest.approx(0.0, abs=0.1)


def test_a_flat_curve_has_no_ratios_even_with_a_risk_free_rate():
    m = compute_metrics(_equity([100.0] * 50), [], risk_free_pct=4.3)
    assert (m["sharpe_ratio"], m["sortino_ratio"]) == (0.0, 0.0)


def test_benchmark_comparison():
    equity = _equity([100, 105, 110, 121])
    benchmark = _equity([100, 101, 102, 103])
    m = compute_metrics(equity, [], benchmark)
    assert m["benchmark_return_pct"] == pytest.approx(3.0)
    assert m["alpha_pct"] > 0


def test_no_losses_yields_finite_json_safe_ratios():
    """Regression: an all-gains window must not produce float('inf') (breaks JSON)."""
    import math
    equity = _equity([100, 101, 102, 103, 104])   # no down days
    trades = [{"pnl": 100.0, "holding_days": 2}, {"pnl": 50.0, "holding_days": 3}]
    m = compute_metrics(equity, trades)
    assert math.isfinite(m["sortino_ratio"])
    assert math.isfinite(m["profit_factor"])


def test_empty_inputs_are_safe():
    m = compute_metrics(pd.Series(dtype=float), [])
    assert m["num_trades"] == 0
    assert m["total_return_pct"] == 0.0
