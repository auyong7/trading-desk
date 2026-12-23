"""Journal analytics tests: overall stats, slicing, rolling metrics, edge report."""
from datetime import datetime, timedelta

import numpy as np
import pytest

from journal.analytics import (
    DIMENSIONS,
    edge_report,
    overall_stats,
    rolling_performance,
    slice_pnl,
)


def _trade(pnl, strategy="momentum", holding_days=3, entry_hour=10, **overrides):
    base = {"realized_pnl": pnl, "strategy": strategy, "symbol": "AAPL",
            "cap_tier": "large_cap", "market_regime": "bull", "sector": None,
            "holding_days": holding_days,
            "entry_date": datetime(2026, 6, 1, entry_hour, 0)}
    base.update(overrides)
    return base


def test_overall_stats_math():
    trades = [_trade(100.0), _trade(50.0), _trade(-50.0)]
    stats = overall_stats(trades)
    assert stats["num_trades"] == 3
    assert stats["total_pnl"] == 100.0
    assert stats["win_rate_pct"] == pytest.approx(66.67, abs=0.01)
    assert stats["avg_win"] == 75.0
    assert stats["avg_loss"] == -50.0
    assert stats["profit_factor"] == 3.0          # 150 gains / 50 losses
    assert stats["expectancy"] == pytest.approx(33.33, abs=0.01)


def test_overall_stats_all_wins_caps_profit_factor():
    stats = overall_stats([_trade(10.0), _trade(20.0)])
    assert stats["profit_factor"] == 999.0        # JSON-safe sentinel, not inf
    assert overall_stats([])["num_trades"] == 0


def test_slice_buckets_holding_and_session():
    trades = [_trade(10.0, holding_days=0), _trade(20.0, holding_days=5),
              _trade(-5.0, holding_days=30)]
    buckets = {r["bucket"] for r in slice_pnl(trades, "holding_bucket")}
    assert buckets == {"day (<2d)", "swing (2-15d)", "position (>15d)"}

    sessions = {r["bucket"] for r in slice_pnl(
        [_trade(1.0, entry_hour=9), _trade(1.0, entry_hour=14)], "entry_session")}
    assert sessions == {"morning", "afternoon"}

    unknown = slice_pnl([_trade(1.0)], "sector")
    assert unknown[0]["bucket"] == "unknown"


def test_slice_rejects_unknown_dimension():
    with pytest.raises(KeyError):
        slice_pnl([_trade(1.0)], "moon_phase")


def test_rolling_performance_from_equity_series():
    rng = np.random.default_rng(7)
    start = datetime(2025, 6, 1)
    equity, spy = 100_000.0, 500.0
    points = []
    for i in range(300):
        spy_ret = rng.normal(0.0004, 0.01)
        spy *= 1 + spy_ret
        equity *= 1 + 0.8 * spy_ret + rng.normal(0.0002, 0.004)
        points.append({"time": start + timedelta(days=i),
                       "equity": equity, "spy_close": spy})
    result = rolling_performance(points)
    assert result["days"] == 299
    assert result["beta"] == pytest.approx(0.8, abs=0.15)
    assert result["information_ratio"] is not None
    assert set(result["windows"]) == {"63d", "126d", "252d"}
    assert result["windows"]["252d"]["sharpe"] is not None


def test_rolling_ratios_are_measured_above_the_risk_free_rate():
    points = [{"time": datetime(2025, 6, 1), "equity": 100_000.0, "spy_close": None}]
    for i in range(1, 80):
        ret = 0.05 / 252 + (0.001 if i % 2 else -0.001)
        points.append({"time": datetime(2025, 6, 1) + timedelta(days=i),
                       "equity": points[-1]["equity"] * (1 + ret), "spy_close": None})
    assert rolling_performance(points)["windows"]["252d"]["sharpe"] > 2
    entry = rolling_performance(points, risk_free_pct=5.0)["windows"]["252d"]
    assert entry["sharpe"] == pytest.approx(0.0, abs=0.3)
    assert entry["sortino"] is None or abs(entry["sortino"]) < 1


def test_rolling_performance_handles_empty_series():
    assert rolling_performance([])["days"] == 0


def test_edge_report_flags_deviating_cohorts():
    # base: 10 momentum trades at 50% win rate; cohort: 5 breakout all winners
    trades = [_trade(10.0 if i % 2 else -10.0, strategy="momentum") for i in range(10)]
    trades += [_trade(10.0, strategy="breakout") for _ in range(5)]
    report = edge_report(trades)
    edges = [f for f in report["findings"]
             if f["dimension"] == "strategy" and f["bucket"] == "breakout"]
    assert edges and edges[0]["type"] == "edge"

    # negative-expectancy cohort surfaces as a leak even without the win-rate delta
    leaky = [_trade(-1.0, strategy="fade") if i < 3 else _trade(1.0, strategy="fade")
             for i in range(5)]
    base = [_trade(1.0 if i % 2 else -1.0) for i in range(10)]
    leaks = [f for f in edge_report(base + leaky)["findings"]
             if f["bucket"] == "fade" and f["type"] == "leak"]
    assert leaks


def test_edge_report_needs_minimum_sample():
    report = edge_report([_trade(1.0)])
    assert report["findings"] == []
    assert "at least" in report["note"]


def test_all_dimensions_sliceable():
    trades = [_trade(1.0)]
    for dim in DIMENSIONS:
        assert slice_pnl(trades, dim)


def test_exit_reason_is_sliceable_but_not_an_edge_finding():
    """A stop loses and a target wins by definition, so neither is a pattern."""
    trades = [_trade(-10.0, exit_reason="stop_loss") for _ in range(5)]
    trades += [_trade(10.0, exit_reason="take_profit") for _ in range(5)]
    assert {r["bucket"] for r in slice_pnl(trades, "exit_reason")} == {"stop_loss", "take_profit"}
    assert not [f for f in edge_report(trades)["findings"] if f["dimension"] == "exit_reason"]
