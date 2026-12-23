# Phase 4: Strategy & Backtesting Engine Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Rigorously test trading strategies on historical data before any live capital deployment — per section 7 of `docs/WallStreet_Trading_Platform_Plan.md`: a fast backtesting engine with realistic frictions, survivorship/look-ahead bias prevention, 10 pre-built strategy templates, walk-forward validation, Monte Carlo simulation, Optuna parameter optimization, an approval checklist gating live deployment, and an API that serves equity curves, metrics, and trade logs to the future dashboard.

**Architecture:** A `backend/backtest/` package with pure, unit-testable layers: `data.py` (OHLCV frames + point-in-time universe/fundamentals access), `slippage.py` (liquidity-tier friction model), `strategies.py` (signal generators over indicator-enriched OHLCV — a registry of 10 templates), `engine.py` (daily portfolio simulator: signals at close, fills at next open, intrabar stop/target checks, fixed-fractional sizing, commission + slippage), `metrics.py` (performance statistics vs. benchmark), and validation modules (`walkforward.py`, `montecarlo.py`, `optimize.py`, `approval.py`). A FastAPI `/backtest` router loads data from TimescaleDB and runs everything on demand.

**Tech Stack:** Python 3.11, pandas 2.2 / NumPy 1.26 (pure — see deviation note), Optuna 4.x, FastAPI, SQLAlchemy 2.0, TimescaleDB.

## Deviation Note: VectorBT → pure pandas/NumPy engine

The master plan names VectorBT as the primary backtesting library. Installing it in this codebase **force-upgrades the pinned `numpy` 1.26.4 → 2.4 and `pandas` 2.2 → 3.0**, breaking the dependency set every other phase is built and tested against. Consistent with the Phase 2 precedent (pure-NumPy indicators instead of `pandas-ta`/`TA-Lib`), Phase 4 implements a lean vectorized-signal + daily-loop engine in pandas/NumPy. It covers everything the platform needs (daily bars, long strategies, stops/targets, realistic frictions, portfolio accounting) and stays fully unit-testable. Optuna installs cleanly against the pins and is used as planned.

## Scope decisions

- **Long/flat only in v1.** Strategy templates emit entry/exit signals for long positions. Short support is deferred until the execution engine (Phase 5) defines shorting mechanics. Documented as a known gap.
- **Options strategy templates (category 5) deferred.** The `options_chain` table only accumulates snapshots from Phase 2 onward — there is no historical options surface to backtest against. The 10 templates cover categories 1–4 (trend, mean reversion, event-driven, AI/score-driven). Documented as a known gap.
- **No look-ahead in fills:** signals are computed on bar close and filled at the **next bar's open**, with slippage and commission applied.
- **Stops/targets are checked intrabar** using the bar's low/high; stop fills assume the stop price (plus slippage), matching the master plan's risk configuration (`stop_loss_pct`, `take_profit_pct`).
- **Bias prevention** reuses Phase 1 infrastructure: point-in-time universe via `ingest.universe.get_tradeable_universe` (backed by `universe_events`), and `get_fundamentals_as_of()` filtering on `report_date` (filing date) per master plan [Section 7.3](../../WallStreet_Trading_Platform_Plan.md#73-bias-prevention-critical).
- **The "backtesting dashboard" deliverable** is the API surface (equity curve, drawdown series, metrics, trade-by-trade log, benchmark comparison) — the React frontend arrives in Phase 6.

---

## File Map

| Path | Action | Responsibility |
|------|--------|----------------|
| `backend/requirements.txt` | Modify | Add `optuna` |
| `backend/backtest/data.py` | Create | Load OHLCV frames; PIT universe wrapper; `get_fundamentals_as_of`; earnings-event column merge |
| `backend/backtest/slippage.py` | Create | Liquidity tiers by avg daily dollar volume; per-tier slippage; `BacktestConfig` defaults |
| `backend/backtest/strategies.py` | Create | `STRATEGY_REGISTRY` — 10 templates returning (entries, exits) |
| `backend/backtest/engine.py` | Create | Daily portfolio simulator → equity curve + trade log |
| `backend/backtest/metrics.py` | Create | CAGR, Sharpe, Sortino, max DD, Calmar, win rate, profit factor, avg win/loss, benchmark comparison |
| `backend/backtest/walkforward.py` | Create | Rolling 12-month train / 3-month test windows; OOS aggregation |
| `backend/backtest/montecarlo.py` | Create | Bootstrap trade resampling; return/drawdown distributions |
| `backend/backtest/optimize.py` | Create | Optuna search over strategy param spaces |
| `backend/backtest/approval.py` | Create | Threshold checklist per master plan [Section 7.4](../../WallStreet_Trading_Platform_Plan.md#74-backtesting-standards) |
| `backend/app/api/backtest.py` | Create | `/backtest/*` endpoints (JWT-protected) |
| `backend/app/main.py` | Modify | Register backtest router |
| `backend/tests/test_backtest_engine.py` | Create | Fill timing, stops/targets, sizing, frictions, portfolio accounting |
| `backend/tests/test_backtest_metrics.py` | Create | Metric math on known series |
| `backend/tests/test_backtest_strategies.py` | Create | Each template emits sane signals on synthetic data |
| `backend/tests/test_backtest_validation.py` | Create | Walk-forward windows, Monte Carlo, optimizer, approval checklist |
| `backend/tests/test_backtest_api.py` | Create | Endpoint shapes with mocked data layer |
| `docs/phase4-summary.md` | Create | Phase 4 summary (post-implementation) |

---

### Task 1: Data access & bias prevention (`backtest/data.py`)

- [ ] `load_ohlcv(symbols, start, end, timeframe="1d") -> dict[str, DataFrame]` — indexed by date, columns open/high/low/close/volume, floats
- [ ] `point_in_time_universe(as_of) -> list[str]` — wraps `ingest.universe.get_tradeable_universe` (survivorship-bias fix, master plan [Section 7.3](../../WallStreet_Trading_Platform_Plan.md#73-bias-prevention-critical))
- [ ] `get_fundamentals_as_of(symbol, as_of) -> dict | None` — most recent row with `report_date <= as_of` (look-ahead fix)
- [ ] `attach_earnings_events(df, symbol)` — adds `earnings_report` / `eps_beat_pct` columns aligned to filing dates for event-driven templates
- [ ] Tests with synthetic rows via mocked engine

### Task 2: Frictions (`backtest/slippage.py`)

- [ ] `BacktestConfig` dataclass — master plan [Section 7.4](../../WallStreet_Trading_Platform_Plan.md#74-backtesting-standards) defaults: `initial_capital=100_000`, `position_size=0.05`, `max_positions=10`, `commission=0.001`, `slippage=0.002`, `stop_loss_pct=0.07`, `take_profit_pct=0.20`, plus `use_tier_slippage`
- [ ] `liquidity_tier(avg_dollar_volume) -> str` and `SLIPPAGE_TABLE` (mega 0.001 → micro 0.030 per master plan [Section 7.3](../../WallStreet_Trading_Platform_Plan.md#73-bias-prevention-critical))
- [ ] `slippage_for(df) -> float` — tier slippage from 20-day average dollar volume, else config default

### Task 3: Strategy templates (`backtest/strategies.py`)

Each template: `fn(df, **params) -> (entries: Series[bool], exits: Series[bool])`, registered in `STRATEGY_REGISTRY` with metadata (category, params + defaults, description). Indicators come from `analysis.indicators.compute_indicators`.

- [ ] Trend: `ema_crossover` (9/21), `momentum_breakout` (252-day high break + volume confirmation), `trend_rsi_pullback` (SMA50>SMA200, RSI dip entry)
- [ ] Mean reversion: `bollinger_reversion`, `rsi_extremes`, `gap_fade` (fade >4% down gaps, time-based exit)
- [ ] Event-driven: `post_earnings_breakout` (beat + breakout within 5 days), `pre_earnings_runup` (enter 14 days pre-report, exit 1 day before)
- [ ] Score-driven: `score_threshold` (rolling technical score > 75 entry / < 50 exit), `score_with_confirmation` (score + MACD histogram confirmation)
- [ ] Tests: each template produces boolean series aligned to the frame and fires on a synthetic pattern engineered to trigger it

### Task 4: Engine (`backtest/engine.py`)

- [ ] `run_backtest(frames: dict[str, DataFrame], strategy, config, params) -> BacktestResult`
- [ ] Signal at close t → fill at open t+1 with slippage + commission; stop-loss/take-profit checked against each bar's low/high while holding; position sizing = `position_size × equity`, capped by `max_positions` and available cash
- [ ] `BacktestResult`: daily `equity_curve` (Series), `trades` (list of dicts: symbol, entry/exit dates & prices, shares, pnl, pnl_pct, exit reason), `config`, `params`
- [ ] Tests: known two-bar fill price math, stop triggers at the stop, take-profit triggers, commission/slippage arithmetic, multi-symbol capital constraints, no trade on last bar without next open

### Task 5: Metrics (`backtest/metrics.py`)

- [ ] `compute_metrics(equity_curve, trades, benchmark_curve=None) -> dict` — total/annual return, Sharpe (√252), Sortino, max drawdown, Calmar, win rate, profit factor, avg win/avg loss, trade count, exposure; benchmark total return + alpha when provided
- [ ] Tests against hand-computed values on deterministic series

### Task 6: Validation suite

- [ ] `walkforward.py`: `walk_forward(frames, strategy, config, param_space, train_days=252, test_days=63)` — optimize on train, evaluate OOS on test, roll forward; returns per-window results + stitched OOS metrics
- [ ] `montecarlo.py`: `monte_carlo(trades, initial_capital, n_runs=1000)` — bootstrap trade P&L ordering/resampling; percentile bands for final equity and max drawdown
- [ ] `optimize.py`: `optimize(frames, strategy_name, param_space, config, n_trials, metric="sharpe_ratio")` via Optuna (TPE), silenced logging; returns best params + trial history
- [ ] `approval.py`: `APPROVAL_THRESHOLDS` ([Section 7.4](../../WallStreet_Trading_Platform_Plan.md#74-backtesting-standards) table: Sharpe > 1.5, Sortino > 2.0, max DD < 20%, win rate > 45%, profit factor > 1.5, Calmar > 1.0, avg W/L > 2.0, beats benchmark) and `evaluate_approval(metrics, benchmark) -> checklist`
- [ ] Tests: window arithmetic, MC determinism under seed, optimizer improves the objective on a rigged space, approval pass/fail cases

### Task 7: API (`app/api/backtest.py`)

| Endpoint | Method | Behavior |
|----------|--------|----------|
| `/backtest/strategies` | GET | Registry listing: name, category, description, params + defaults |
| `/backtest/run` | POST | `{strategy, symbols \| universe:"auto", start, end, params?, config?, monte_carlo?}` → metrics, approval checklist, equity/drawdown curves, trade log, benchmark (SPY), optional MC bands |
| `/backtest/walk-forward` | POST | `{strategy, symbols, start, end, param_space?}` → per-window + aggregate OOS metrics |

- [ ] JWT-protected; 404 on empty data; 400 on unknown strategy; equity curve downsampled to ≤500 points for transport
- [ ] Tests with mocked `load_ohlcv` returning synthetic frames

### Task 8: Verification & docs

- [ ] `cd backend && pytest tests/ -q` — full suite green
- [ ] Live check: seed synthetic OHLCV, run `/backtest/run` end-to-end against TimescaleDB, confirm metrics + trades come back
- [ ] `docs/phase4-summary.md` in the style of previous phase summaries
