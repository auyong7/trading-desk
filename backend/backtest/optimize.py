"""
Strategy parameter optimization with Optuna (master plan §7.5).

Always validate optimized parameters out-of-sample (see walkforward.py) —
overfitting is the #1 backtesting failure mode.
"""
import logging

import optuna
import pandas as pd

from backtest.engine import run_backtest
from backtest.metrics import compute_metrics
from backtest.slippage import BacktestConfig
from backtest.strategies import get_strategy

logger = logging.getLogger(__name__)
optuna.logging.set_verbosity(optuna.logging.WARNING)

_NO_TRADES_PENALTY = -100.0  # objective value when a trial produces no trades


def _suggest(trial: optuna.Trial, name: str, spec: dict):
    kind = spec.get("type", "float")
    if kind == "int":
        return trial.suggest_int(name, int(spec["low"]), int(spec["high"]),
                                 step=int(spec.get("step", 1)))
    if kind == "categorical":
        return trial.suggest_categorical(name, spec["choices"])
    return trial.suggest_float(name, float(spec["low"]), float(spec["high"]),
                               step=spec.get("step"))


def optimize(frames: dict[str, pd.DataFrame], strategy_name: str, param_space: dict,
             config: BacktestConfig, n_trials: int = 50,
             metric: str = "sharpe_ratio", seed: int | None = None,
             trade_start: pd.Timestamp | None = None) -> dict:
    """
    Maximize `metric` over `param_space`:
      {"fast": {"type": "int", "low": 5, "high": 20}, ...}
    Returns best params, best value, and a compact trial history. Bars before
    `trade_start` only warm up the indicators.
    """
    strategy = get_strategy(strategy_name)

    def objective(trial: optuna.Trial) -> float:
        params = {name: _suggest(trial, name, spec) for name, spec in param_space.items()}
        result = run_backtest(frames, strategy["fn"], config, params,
                              strategy_name=strategy_name, trade_start=trade_start)
        if not result.trades:
            return _NO_TRADES_PENALTY
        value = compute_metrics(result.equity_curve, result.trades,
                                risk_free_pct=config.risk_free_pct).get(metric, 0.0)
        return value if value == value and value not in (float("inf"), float("-inf")) else _NO_TRADES_PENALTY

    study = optuna.create_study(direction="maximize",
                                sampler=optuna.samplers.TPESampler(seed=seed))
    study.optimize(objective, n_trials=n_trials, show_progress_bar=False)

    return {
        "best_params": study.best_params,
        "best_value": round(study.best_value, 4),
        "metric": metric,
        "n_trials": n_trials,
        "trials": [{"params": t.params, "value": round(t.value, 4)}
                   for t in study.trials if t.value is not None],
    }
