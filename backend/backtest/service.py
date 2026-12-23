"""
Delivery-neutral backtest application service: request models, symbol/frame
resolution, and the run/walk-forward execution pipelines. Used by both the
synchronous FastAPI compatibility route and the Celery job path
(app/tasks/backtest_tasks.py) so the worker never has to import from the
HTTP adapter layer (app/api/backtest.py) to run a job — audit 2026-09-25 §1.3
"Background workers depend on HTTP adapters".

Domain errors are still raised as fastapi.HTTPException: both callers
already treat it as their common error-with-status-code type (the Celery
task catches it explicitly to distinguish a validation/data problem from an
unexpected crash), so re-typing it here would only move the coupling
without removing it.
"""
from dataclasses import asdict
from datetime import date

import pandas as pd
from fastapi import HTTPException
from pydantic import BaseModel, Field

from backtest.approval import evaluate_approval
from backtest.data import (
    LIQUIDITY_DAYS,
    attach_earnings_events_batch,
    attach_score_history_batch,
    liquid_universe,
    load_ohlcv,
    risk_free_pct,
)
from backtest.engine import run_backtest
from backtest.metrics import compute_metrics, max_drawdown_pct
from backtest.montecarlo import monte_carlo
from backtest.slippage import BacktestConfig
from backtest.strategies import get_strategy
from backtest.walkforward import walk_forward

MAX_SYMBOLS = 50
MAX_BACKTEST_DAYS = 3650  # ~10 years; bounds frame loading and simulation cost
MAX_CURVE_POINTS = 500
_EVENT_CATEGORY = "event_driven"
_SCORE_CATEGORY = "score_driven"


class ConfigOverride(BaseModel):
    initial_capital: float = Field(default=100_000.0, gt=0)
    position_size: float = Field(default=0.05, gt=0, le=1)
    max_positions: int = Field(default=10, ge=1, le=100)
    commission: float = Field(default=0.001, ge=0, le=0.05)
    slippage: float = Field(default=0.002, ge=0, le=0.10)
    stop_loss_pct: float = Field(default=0.07, gt=0, le=0.5)
    take_profit_pct: float = Field(default=0.20, gt=0, le=2.0)
    use_tier_slippage: bool = True


class RunRequest(BaseModel):
    strategy: str
    symbols: list[str] | None = Field(default=None, max_length=MAX_SYMBOLS)
    universe_auto: bool = False   # the most-traded symbols just before `start`
    start: date
    end: date
    params: dict = Field(default_factory=dict)
    config: ConfigOverride = Field(default_factory=ConfigOverride)
    monte_carlo: bool = False


class WalkForwardRequest(BaseModel):
    strategy: str
    symbols: list[str] = Field(min_length=1, max_length=20)
    start: date
    end: date
    params: dict = Field(default_factory=dict)
    param_space: dict | None = None
    train_days: int = Field(default=252, ge=60, le=1000)
    test_days: int = Field(default=63, ge=20, le=500)
    n_trials: int = Field(default=25, ge=5, le=200)
    config: ConfigOverride = Field(default_factory=ConfigOverride)


def resolve_symbols(req: RunRequest) -> list[str]:
    if req.universe_auto:
        symbols = liquid_universe(req.start, MAX_SYMBOLS)
        if not symbols:
            raise HTTPException(status_code=404,
                                detail=f"No price history in the {LIQUIDITY_DAYS} days before {req.start} "
                                       "to choose symbols from; pick a later start date")
        return symbols
    if not req.symbols:
        raise HTTPException(status_code=400, detail="Provide symbols or set universe_auto=true")
    return [s.upper() for s in req.symbols]


def load_frames(strategy_name: str, symbols: list[str], start: date, end: date):
    frames = load_ohlcv(symbols, start, end)
    category = get_strategy(strategy_name)["category"]
    if category == _EVENT_CATEGORY:
        frames = attach_earnings_events_batch(frames)
    elif category == _SCORE_CATEGORY:
        frames = attach_score_history_batch(frames)
    return frames


def downsample(series: pd.Series, max_points: int = MAX_CURVE_POINTS) -> list[dict]:
    if len(series) > max_points:
        step = len(series) // max_points + 1
        series = series.iloc[::step]
    return [{"date": str(idx.date()), "value": round(float(v), 2)}
            for idx, v in series.items()]


MAX_PARAM_ABS = 1_000_000
MAX_CHOICES = 50


def _is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) <= MAX_PARAM_ABS


def _validate_params(strategy_name: str, params: dict) -> None:
    """Keys must be parameters the strategy declares; values bounded numbers."""
    allowed = get_strategy(strategy_name)["params"]
    for key, value in params.items():
        if key not in allowed:
            raise HTTPException(status_code=422, detail=f"Unknown parameter '{key}' for {strategy_name}")
        if not _is_number(value):
            raise HTTPException(status_code=422, detail=f"Parameter '{key}' must be a number within +/-{MAX_PARAM_ABS}")


def _validate_param_space(strategy_name: str, param_space: dict) -> None:
    allowed = get_strategy(strategy_name)["params"]
    for key, spec in param_space.items():
        if key not in allowed:
            raise HTTPException(status_code=422, detail=f"Unknown parameter '{key}' for {strategy_name}")
        if not isinstance(spec, dict):
            raise HTTPException(status_code=422, detail=f"param_space['{key}'] must be an object")
        kind = spec.get("type", "float")
        if kind == "categorical":
            choices = spec.get("choices")
            if (not isinstance(choices, list) or not 0 < len(choices) <= MAX_CHOICES
                    or not all(_is_number(c) for c in choices)):
                raise HTTPException(status_code=422,
                                    detail=f"param_space['{key}'].choices must be 1-{MAX_CHOICES} bounded numbers")
        elif kind in ("int", "float"):
            low, high, step = spec.get("low"), spec.get("high"), spec.get("step")
            if low is None or high is None or not (_is_number(low) and _is_number(high)) or low > high:
                raise HTTPException(status_code=422, detail=f"param_space['{key}'] needs bounded numeric low <= high")
            if step is not None and (not _is_number(step) or step <= 0):
                raise HTTPException(status_code=422, detail=f"param_space['{key}'].step must be a positive number")
        else:
            raise HTTPException(status_code=422, detail=f"param_space['{key}'].type must be int, float or categorical")


def validate_run_request(req: RunRequest) -> None:
    if req.start >= req.end:
        raise HTTPException(status_code=400, detail="start must be before end")
    if (req.end - req.start).days > MAX_BACKTEST_DAYS:
        raise HTTPException(status_code=422, detail="Requested backtest range is too large")
    try:
        get_strategy(req.strategy)
    except KeyError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    _validate_params(req.strategy, req.params)


def validate_walk_forward_request(req: WalkForwardRequest) -> None:
    if req.start >= req.end:
        raise HTTPException(status_code=400, detail="start must be before end")
    if (req.end - req.start).days > MAX_BACKTEST_DAYS:
        raise HTTPException(status_code=422, detail="Requested backtest range is too large")
    try:
        get_strategy(req.strategy)
    except KeyError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    _validate_params(req.strategy, req.params)
    if req.param_space:
        _validate_param_space(req.strategy, req.param_space)


def execute_run(req: RunRequest) -> dict:
    """The full /backtest/run pipeline — shared by the synchronous endpoint
    and the Celery job path."""
    strategy = get_strategy(req.strategy)
    symbols = resolve_symbols(req)
    frames = load_frames(req.strategy, symbols, req.start, req.end)
    if not frames:
        raise HTTPException(status_code=404,
                            detail=f"No OHLCV data for {symbols} in [{req.start}, {req.end}]")

    config = BacktestConfig(**req.config.model_dump(),
                            risk_free_pct=risk_free_pct(req.start, req.end))
    result = run_backtest(frames, strategy["fn"], config, req.params,
                          strategy_name=req.strategy)

    benchmark = None
    spy = load_ohlcv(["SPY"], req.start, req.end).get("SPY")
    if spy is not None:
        benchmark = spy["close"]

    metrics = compute_metrics(result.equity_curve, result.trades, benchmark,
                              config.risk_free_pct)
    running_max = result.equity_curve.cummax()
    drawdown_curve = (result.equity_curve - running_max) / running_max * 100

    response = {
        "strategy": req.strategy,
        "params": {**strategy["params"], **req.params},
        "config": asdict(config),
        "symbols_tested": sorted(frames),
        "metrics": metrics,
        "approval": evaluate_approval(metrics),
        "equity_curve": downsample(result.equity_curve),
        "drawdown_curve": downsample(drawdown_curve),
        "max_drawdown_pct": max_drawdown_pct(result.equity_curve),
        "trades": result.trades[:500],
    }
    if req.monte_carlo:
        response["monte_carlo"] = monte_carlo(
            result.trades, config.initial_capital, config.position_size)
    return response


def execute_walk_forward(req: WalkForwardRequest) -> dict:
    symbols = [s.upper() for s in req.symbols]
    frames = load_frames(req.strategy, symbols, req.start, req.end)
    if not frames:
        raise HTTPException(status_code=404, detail=f"No OHLCV data for {symbols} in [{req.start}, {req.end}]")
    result = walk_forward(
        frames, req.strategy,
        BacktestConfig(**req.config.model_dump(),
                       risk_free_pct=risk_free_pct(req.start, req.end)),
        params=req.params or None, param_space=req.param_space,
        train_days=req.train_days, test_days=req.test_days, n_trials=req.n_trials,
    )
    result["strategy"] = req.strategy
    result["symbols_tested"] = sorted(frames)
    if result["oos_metrics"]:
        result["oos_approval"] = evaluate_approval(result["oos_metrics"])
    return result
