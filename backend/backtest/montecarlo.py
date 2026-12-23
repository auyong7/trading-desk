"""
Monte Carlo simulation (master plan §7.4 validation protocol, step 4).

Bootstrap-resamples the realized trade returns to estimate the distribution
of outcomes the strategy could have produced — the point estimate from one
historical path badly understates drawdown risk.
"""
import numpy as np

_PERCENTILES = [5, 25, 50, 75, 95]


def monte_carlo(trades: list[dict], initial_capital: float,
                position_size: float = 0.05, n_runs: int = 1000,
                seed: int | None = None) -> dict:
    """
    Resample trade pnl_pct with replacement, compounding each trade's return
    on the fraction of equity at risk. Returns percentile bands for final
    equity and max drawdown across `n_runs` simulated paths.
    """
    if not trades:
        return {"n_runs": 0, "final_equity": {}, "max_drawdown_pct": {},
                "prob_profit_pct": None}

    rng = np.random.default_rng(seed)
    trade_returns = np.array([t["pnl_pct"] / 100 for t in trades], dtype=float)
    n_trades = len(trade_returns)

    finals = np.empty(n_runs)
    drawdowns = np.empty(n_runs)
    for i in range(n_runs):
        sample = rng.choice(trade_returns, size=n_trades, replace=True)
        equity = initial_capital * np.cumprod(1 + sample * position_size)
        equity = np.concatenate(([initial_capital], equity))
        running_max = np.maximum.accumulate(equity)
        drawdowns[i] = abs(((equity - running_max) / running_max).min()) * 100
        finals[i] = equity[-1]

    return {
        "n_runs": n_runs,
        "final_equity": {f"p{p}": round(float(np.percentile(finals, p)), 2)
                         for p in _PERCENTILES},
        "max_drawdown_pct": {f"p{p}": round(float(np.percentile(drawdowns, p)), 4)
                             for p in _PERCENTILES},
        "prob_profit_pct": round(float((finals > initial_capital).mean() * 100), 2),
    }
