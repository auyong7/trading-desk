"""
Walk-forward validation (master plan §7.4 validation protocol, step 3).

Rolls a train window (default 12 months) followed by a test window (default
3 months) across the data. When a param_space is given, parameters are
optimized on each train window and evaluated out-of-sample on the following
test window; otherwise the supplied/default params are simply evaluated OOS.
The stitched OOS equity path is what an honest deployment would have seen.
Every window also gets the bars before it, so that indicators are warmed up;
trades happen only inside the window.
"""
import logging

import pandas as pd

from backtest.engine import run_backtest
from backtest.metrics import compute_metrics
from backtest.slippage import BacktestConfig
from backtest.strategies import get_strategy

logger = logging.getLogger(__name__)


def _slice_frames(frames: dict[str, pd.DataFrame], start, end) -> dict[str, pd.DataFrame]:
    """All bars before `end`, for symbols with at least two in [start, end)."""
    out = {}
    for symbol, df in frames.items():
        window = df.loc[(df.index >= start) & (df.index < end)]
        if len(window) >= 2:
            out[symbol] = df.loc[df.index < end]
    return out


def walk_forward(frames: dict[str, pd.DataFrame], strategy_name: str,
                 config: BacktestConfig, params: dict | None = None,
                 param_space: dict | None = None, train_days: int = 252,
                 test_days: int = 63, n_trials: int = 25,
                 metric: str = "sharpe_ratio") -> dict:
    strategy = get_strategy(strategy_name)
    all_dates = sorted(set().union(*[df.index for df in frames.values()])) if frames else []
    if len(all_dates) < train_days + test_days:
        return {"windows": [], "oos_metrics": None,
                "note": f"Need at least {train_days + test_days} bars, got {len(all_dates)}"}

    windows = []
    window_results: list[dict] = []
    oos_returns: list[pd.Series] = []
    oos_trades: list[dict] = []
    cursor = 0
    while cursor + train_days + test_days <= len(all_dates):
        train_start = all_dates[cursor]
        test_start = all_dates[cursor + train_days]
        test_end_idx = min(cursor + train_days + test_days, len(all_dates) - 1)
        test_end = all_dates[test_end_idx]

        window_params = dict(params or strategy["params"])
        if param_space:
            from backtest.optimize import optimize
            train_frames = _slice_frames(frames, train_start, test_start)
            if train_frames:
                best = optimize(train_frames, strategy_name, param_space, config,
                                n_trials=n_trials, metric=metric, trade_start=train_start)
                window_params.update(best["best_params"])

        test_frames = _slice_frames(frames, test_start, test_end)
        if not test_frames:
            cursor += test_days
            continue
        result = run_backtest(test_frames, strategy["fn"], config, window_params,
                              strategy_name=strategy_name, trade_start=test_start)
        window_metrics = compute_metrics(result.equity_curve, result.trades,
                                         risk_free_pct=config.risk_free_pct)
        window_results.append(window_metrics)
        windows.append({
            "train_start": str(train_start.date()), "test_start": str(test_start.date()),
            "test_end": str(test_end.date()), "params": window_params,
            "metrics": window_metrics,
        })
        oos_returns.append(result.equity_curve.pct_change().dropna())
        oos_trades.extend(result.trades)
        cursor += test_days

    oos_metrics = None
    if oos_returns:
        stitched = pd.concat(oos_returns)
        oos_equity = config.initial_capital * (1 + stitched).cumprod()
        oos_equity = pd.concat([
            pd.Series([config.initial_capital],
                      index=[stitched.index[0] - pd.Timedelta(days=1)]),
            oos_equity,
        ])
        oos_metrics = compute_metrics(oos_equity, oos_trades,
                                      risk_free_pct=config.risk_free_pct)

    idle = sum(1 for m in window_results if not m["num_trades"])
    report: dict = {"windows": windows, "oos_metrics": oos_metrics,
                    "train_days": train_days, "test_days": test_days,
                    "zero_trade_windows": idle}
    if idle:
        report["note"] = (f"{idle} of {len(windows)} test windows made no trades: "
                          f"that is missing evidence, not a safe result")
    return report
