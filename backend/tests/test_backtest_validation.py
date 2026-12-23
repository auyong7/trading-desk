"""Validation suite: walk-forward windows, Monte Carlo, Optuna optimizer, approval, slippage tiers."""
import numpy as np
import pandas as pd

from backtest.approval import evaluate_approval
from backtest.engine import run_backtest
from backtest.montecarlo import monte_carlo
from backtest.optimize import optimize
from backtest.slippage import BacktestConfig, liquidity_tier, slippage_series
from backtest.walkforward import walk_forward
from tests.backtest_fixtures import make_frame, trending_frame

FLAT = BacktestConfig(use_tier_slippage=False)


# ─── Slippage tiers ──────────────────────────────────────────────────────────

def test_liquidity_tiers():
    assert liquidity_tier(1e9) == "mega_cap"
    assert liquidity_tier(2e8) == "large_cap"
    assert liquidity_tier(5e7) == "mid_cap"
    assert liquidity_tier(5e6) == "small_cap"
    assert liquidity_tier(1e5) == "micro_cap"


def test_slippage_uses_dollar_volume_tier():
    df = make_frame(np.full(30, 100.0), volume=10_000_000)  # $1B/day → mega
    assert slippage_series(df, BacktestConfig()).iloc[-1] == 0.001
    df_illiquid = make_frame(np.full(30, 10.0), volume=20_000)  # $200K/day → micro
    assert slippage_series(df_illiquid, BacktestConfig()).iloc[-1] == 0.030


def test_slippage_only_uses_volume_known_before_the_bar():
    df = make_frame(np.full(60, 100.0), volume=20_000)  # $2M/day → small
    df.iloc[40:, df.columns.get_loc("volume")] = 10_000_000.0
    slip = slippage_series(df, BacktestConfig())
    assert slip.iloc[0] == 0.030          # nothing known yet
    assert slip.iloc[40] == 0.015         # the busy day itself isn't known at its open
    assert slip.iloc[-1] == 0.001


def test_backtest_fills_use_the_slippage_of_their_own_day():
    df = make_frame(np.full(60, 100.0), opens=np.full(60, 100.0), volume=20_000)
    df.iloc[30:, df.columns.get_loc("volume")] = 10_000_000.0

    def strategy(d):
        entries = pd.Series(False, index=d.index)
        exits = entries.copy()
        entries.iloc[20] = exits.iloc[55] = True
        return entries, exits

    trade, = run_backtest({"XYZ": df}, strategy, BacktestConfig()).trades
    assert trade["entry_price"] == 101.5   # small cap then
    assert trade["exit_price"] == 99.9     # mega cap by the exit


def test_slippage_flat_when_tiers_disabled():
    df = make_frame(np.full(30, 100.0), volume=10_000_000)
    assert (slippage_series(df, FLAT) == FLAT.slippage).all()


# ─── Monte Carlo ─────────────────────────────────────────────────────────────

def _fake_trades(pnl_pcts):
    return [{"pnl_pct": p, "pnl": p * 50, "holding_days": 3} for p in pnl_pcts]


def test_monte_carlo_deterministic_under_seed():
    trades = _fake_trades([5.0, -2.0, 3.0, -1.0, 4.0] * 6)
    a = monte_carlo(trades, 100_000, n_runs=200, seed=1)
    b = monte_carlo(trades, 100_000, n_runs=200, seed=1)
    assert a == b
    assert set(a["final_equity"]) == {"p5", "p25", "p50", "p75", "p95"}
    assert a["prob_profit_pct"] > 50  # positive-expectancy trade set


def test_monte_carlo_empty_trades():
    assert monte_carlo([], 100_000)["n_runs"] == 0


# ─── Approval checklist ──────────────────────────────────────────────────────

def test_approval_passes_on_strong_metrics():
    metrics = {"sharpe_ratio": 2.0, "sortino_ratio": 3.0, "max_drawdown_pct": 8.0,
               "win_rate_pct": 55.0, "profit_factor": 2.5, "calmar_ratio": 2.0,
               "avg_win_loss_ratio": 2.5, "num_trades": 40,
               "total_return_pct": 30.0, "benchmark_return_pct": 10.0}
    result = evaluate_approval(metrics)
    assert result["approved"] is True
    assert len(result["checks"]) == 9


def test_approval_fails_on_deep_drawdown_or_small_sample():
    base = {"sharpe_ratio": 2.0, "sortino_ratio": 3.0, "max_drawdown_pct": 8.0,
            "win_rate_pct": 55.0, "profit_factor": 2.5, "calmar_ratio": 2.0,
            "avg_win_loss_ratio": 2.5, "num_trades": 40, "total_return_pct": 30.0,
            "benchmark_return_pct": None}
    assert evaluate_approval({**base, "max_drawdown_pct": 25.0})["approved"] is False
    assert evaluate_approval({**base, "num_trades": 3})["approved"] is False


# ─── Optimizer ───────────────────────────────────────────────────────────────

def test_optimize_returns_best_params_within_space():
    frames = {"XYZ": trending_frame(150, seed=3)}
    result = optimize(frames, "ema_crossover",
                      {"fast": {"type": "int", "low": 5, "high": 12},
                       "slow": {"type": "int", "low": 20, "high": 30}},
                      FLAT, n_trials=5, seed=7)
    assert set(result["best_params"]) == {"fast", "slow"}
    assert 5 <= result["best_params"]["fast"] <= 12
    assert len(result["trials"]) == 5


# ─── Walk-forward ────────────────────────────────────────────────────────────

def test_walk_forward_window_arithmetic():
    frames = {"XYZ": trending_frame(400, seed=5)}
    result = walk_forward(frames, "ema_crossover", FLAT,
                          train_days=100, test_days=50)
    # cursor 0,50,...,250 → 6 windows of (100 train + 50 test)
    assert len(result["windows"]) == 6
    first = result["windows"][0]
    assert first["train_start"] < first["test_start"] < first["test_end"]
    assert result["oos_metrics"] is not None


def test_walk_forward_insufficient_data():
    frames = {"XYZ": trending_frame(80)}
    result = walk_forward(frames, "ema_crossover", FLAT, train_days=100, test_days=50)
    assert result["windows"] == []
    assert "note" in result


# ─── Request bounds ──────────────────────────────────────────────────────────

def test_backtest_request_span_is_capped():
    from datetime import date

    import pytest
    from fastapi import HTTPException

    from backtest.service import (
        RunRequest,
        WalkForwardRequest,
        validate_run_request,
        validate_walk_forward_request,
    )
    run = RunRequest(strategy="ema_crossover", symbols=["AAPL"],
                     start=date(1990, 1, 1), end=date(2026, 1, 1))
    with pytest.raises(HTTPException) as info:
        validate_run_request(run)
    assert info.value.status_code == 422
    wf = WalkForwardRequest(strategy="ema_crossover", symbols=["AAPL"],
                            start=date(1990, 1, 1), end=date(2026, 1, 1))
    with pytest.raises(HTTPException) as info:
        validate_walk_forward_request(wf)
    assert info.value.status_code == 422


def test_enqueue_failure_marks_job_as_error(mocker):
    from datetime import date

    import pytest
    from fastapi import HTTPException

    from app.api.backtest import submit_job
    from backtest.service import RunRequest
    redis = mocker.patch("app.core.redis_client.redis_client")
    redis.smembers.return_value = set()
    redis.scard.return_value = 1
    mocker.patch("app.tasks.backtest_tasks.run_backtest_job.delay", side_effect=RuntimeError("broker down"))
    req = RunRequest(strategy="ema_crossover", symbols=["AAPL"],
                     start=date(2024, 1, 1), end=date(2025, 1, 1))
    with pytest.raises(HTTPException) as info:
        submit_job(req, "admin@example.com")
    assert info.value.status_code == 503
    redis.delete.assert_called_once()


# ─── params / param_space validation ─────────────────────────────────────────

def _run_req(**kw):
    from datetime import date

    from backtest.service import RunRequest
    return RunRequest(strategy="ema_crossover", symbols=["AAPL"],
                      start=date(2024, 1, 1), end=date(2025, 1, 1), **kw)


def _wf_req(**kw):
    from datetime import date

    from backtest.service import WalkForwardRequest
    return WalkForwardRequest(strategy="ema_crossover", symbols=["AAPL"],
                              start=date(2023, 1, 1), end=date(2025, 1, 1), **kw)


def test_run_request_rejects_bad_params():
    import pytest
    from fastapi import HTTPException

    from backtest.service import validate_run_request
    validate_run_request(_run_req(params={"fast": 5, "slow": 30}))  # ok
    for bad in ({"nope": 1}, {"fast": "x"}, {"fast": True}, {"fast": 10**9}, {"fast": [1]}):
        with pytest.raises(HTTPException) as info:
            validate_run_request(_run_req(params=bad))
        assert info.value.status_code == 422, bad


def test_walk_forward_rejects_bad_param_space():
    import pytest
    from fastapi import HTTPException

    from backtest.service import validate_walk_forward_request
    validate_walk_forward_request(_wf_req(param_space={
        "fast": {"type": "int", "low": 3, "high": 20},
        "slow": {"type": "categorical", "choices": [20, 30, 50]}}))  # ok
    bad_spaces = [
        {"nope": {"type": "int", "low": 1, "high": 2}},
        {"fast": {"type": "weird", "low": 1, "high": 2}},
        {"fast": {"type": "int", "low": 10, "high": 2}},
        {"fast": {"type": "int", "low": 1, "high": 10**9}},
        {"fast": {"type": "int", "low": "a", "high": 5}},
        {"fast": {"type": "categorical", "choices": []}},
        {"fast": {"type": "categorical", "choices": list(range(500))}},
        {"fast": {"type": "float", "low": 1, "high": 5, "step": 0}},
        {"fast": "not-a-dict"},
    ]
    for space in bad_spaces:
        with pytest.raises(HTTPException) as info:
            validate_walk_forward_request(_wf_req(param_space=space))
        assert info.value.status_code == 422, space
    with pytest.raises(HTTPException):
        validate_walk_forward_request(_wf_req(params={"nope": 1}))


# ─── per-user queue admission ────────────────────────────────────────────────

def test_submit_job_rejects_user_over_active_job_limit(mocker):
    import pytest
    from fastapi import HTTPException

    from app.api import backtest as api
    redis = mocker.patch("app.core.redis_client.redis_client")
    redis.eval.return_value = 0  # the atomic admission script found the user at the cap
    delay = mocker.patch("app.tasks.backtest_tasks.run_backtest_job.delay")
    with pytest.raises(HTTPException) as info:
        api.submit_job(_run_req(), "admin@example.com")
    assert info.value.status_code == 429
    delay.assert_not_called()


def test_submit_job_admits_through_atomic_script(mocker):
    from app.api import backtest as api
    redis = mocker.patch("app.core.redis_client.redis_client")
    redis.eval.return_value = 1
    delay = mocker.patch("app.tasks.backtest_tasks.run_backtest_job.delay")
    out = api.submit_job(_run_req(), "admin@example.com")
    assert out["status"] == "queued"
    assert redis.eval.call_args.args[2] == "backtest:active:admin@example.com"
    assert redis.eval.call_args.args[4] == api.MAX_ACTIVE_JOBS_PER_USER
    delay.assert_called_once()


def test_walk_forward_gives_long_lookback_strategies_a_warm_up():
    """External audit BT-1: each 63-bar window started cold, so any indicator
    with a longer lookback could never signal out of sample."""
    frames = {"XYZ": trending_frame(700, seed=5)}
    result = walk_forward(frames, "momentum_breakout", FLAT, params={"volume_mult": 0.5},
                          train_days=300, test_days=63)
    assert result["oos_metrics"]["num_trades"] > 0


def test_walk_forward_trades_only_inside_each_test_window(mocker):
    from backtest import walkforward
    results = []
    real = walkforward.run_backtest
    mocker.patch("backtest.walkforward.run_backtest",
                 side_effect=lambda *a, **kw: results.append(real(*a, **kw)) or results[-1])
    out = walk_forward({"XYZ": trending_frame(400, seed=5)}, "ema_crossover", FLAT,
                       train_days=100, test_days=50)
    assert len(results) == len(out["windows"])
    for window, result in zip(out["windows"], results):
        dates = [result.equity_curve.index[0], result.equity_curve.index[-1],
                 *(t[k] for t in result.trades for k in ("entry_date", "exit_date"))]
        assert all(window["test_start"] <= str(d.date()) < window["test_end"] or
                   str(d.date()) == window["test_end"] for d in dates)


def test_walk_forward_optimizes_with_a_warm_up_but_only_on_the_train_window(mocker):
    calls = []
    mocker.patch("backtest.optimize.optimize",
                 side_effect=lambda frames, *a, **kw: calls.append((frames, kw)) or {"best_params": {}})
    out = walk_forward({"XYZ": trending_frame(400, seed=5)}, "ema_crossover", FLAT,
                       param_space={"fast": {"type": "int", "low": 5, "high": 6}},
                       train_days=100, test_days=50)
    frames, kw = calls[1]
    window = out["windows"][1]
    assert str(kw["trade_start"].date()) == window["train_start"]
    assert str(frames["XYZ"].index[0].date()) < window["train_start"]
    assert str(frames["XYZ"].index[-1].date()) < window["test_start"]


def test_walk_forward_flags_windows_without_trades():
    flat = make_frame(np.full(300, 100.0))
    result = walk_forward({"XYZ": flat}, "ema_crossover", FLAT, train_days=100, test_days=50)
    assert result["zero_trade_windows"] == len(result["windows"]) == 4
    assert "no trades" in result["note"]


def test_run_backtest_trade_start_uses_earlier_bars_for_indicators_only():
    from backtest.engine import run_backtest
    from backtest.strategies import get_strategy
    df = trending_frame(400, seed=5)
    start = df.index[300]
    result = run_backtest({"XYZ": df}, get_strategy("ema_crossover")["fn"], FLAT,
                          trade_start=start)
    assert result.equity_curve.index[0] == start
    assert all(t["entry_date"] > start for t in result.trades)
