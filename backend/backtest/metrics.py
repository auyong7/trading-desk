"""
Backtest performance metrics (master plan §7.4 required metrics table).
All functions are pure; annualization assumes daily bars (252 trading days).
"""
import numpy as np
import pandas as pd

TRADING_DAYS = 252
RATIO_CAP = 999.0  # stands in for "infinite" (no losses observed); keeps JSON serializable


def max_drawdown_pct(equity: pd.Series) -> float:
    """Maximum peak-to-trough drawdown, as a positive percentage."""
    if equity.empty:
        return 0.0
    running_max = equity.cummax()
    drawdown = (equity - running_max) / running_max
    return round(abs(float(drawdown.min())) * 100, 4)


def _cagr_pct(equity: pd.Series) -> float:
    if len(equity) < 2 or equity.iloc[0] <= 0:
        return 0.0
    years = max((equity.index[-1] - equity.index[0]).days, 1) / 365.25
    return round(((equity.iloc[-1] / equity.iloc[0]) ** (1 / years) - 1) * 100, 4)


def compute_metrics(equity: pd.Series, trades: list[dict],
                    benchmark: pd.Series | None = None,
                    risk_free_pct: float = 0.0) -> dict:
    """Full metrics dict for an equity curve + closed-trade list. Sharpe and
    Sortino measure the return above `risk_free_pct` a year."""
    metrics: dict = {
        "total_return_pct": 0.0, "annual_return_pct": 0.0,
        "sharpe_ratio": 0.0, "sortino_ratio": 0.0,
        "max_drawdown_pct": 0.0, "calmar_ratio": 0.0,
        "win_rate_pct": 0.0, "profit_factor": 0.0,
        "avg_win_loss_ratio": 0.0, "num_trades": len(trades),
        "avg_holding_days": 0.0,
        "benchmark_return_pct": None, "alpha_pct": None,
    }
    if len(equity) < 2:
        return metrics

    returns = equity.pct_change().dropna()
    metrics["total_return_pct"] = round((equity.iloc[-1] / equity.iloc[0] - 1) * 100, 4)
    metrics["annual_return_pct"] = _cagr_pct(equity)

    excess = returns - risk_free_pct / 100 / TRADING_DAYS
    if len(returns) > 1 and returns.std() > 0:
        metrics["sharpe_ratio"] = round(
            float(excess.mean() / returns.std() * np.sqrt(TRADING_DAYS)), 4)
    downside = excess[excess < 0]
    if len(downside) > 0 and downside.std() > 1e-12:  # not just rounding
        metrics["sortino_ratio"] = min(RATIO_CAP, round(
            float(excess.mean() / downside.std() * np.sqrt(TRADING_DAYS)), 4))
    elif excess.mean() > 0:
        metrics["sortino_ratio"] = RATIO_CAP

    dd = max_drawdown_pct(equity)
    metrics["max_drawdown_pct"] = dd
    if dd > 0:
        metrics["calmar_ratio"] = round(metrics["annual_return_pct"] / dd, 4)

    if trades:
        pnls = np.array([t["pnl"] for t in trades], dtype=float)
        wins, losses = pnls[pnls > 0], pnls[pnls <= 0]
        metrics["win_rate_pct"] = round(len(wins) / len(pnls) * 100, 4)
        gross_loss = abs(losses.sum())
        if gross_loss > 0:
            metrics["profit_factor"] = min(RATIO_CAP, round(float(wins.sum() / gross_loss), 4))
        elif wins.sum() > 0:
            metrics["profit_factor"] = RATIO_CAP
        if len(wins) and len(losses) and abs(losses.mean()) > 0:
            metrics["avg_win_loss_ratio"] = round(float(wins.mean() / abs(losses.mean())), 4)
        metrics["avg_holding_days"] = round(
            float(np.mean([t["holding_days"] for t in trades])), 2)

    if benchmark is not None and len(benchmark) >= 2:
        metrics["benchmark_return_pct"] = round(
            (benchmark.iloc[-1] / benchmark.iloc[0] - 1) * 100, 4)
        metrics["alpha_pct"] = round(
            metrics["annual_return_pct"] - _cagr_pct(benchmark), 4)

    return metrics
