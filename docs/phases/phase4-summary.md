# Phase 4 Summary: Strategy & Backtesting Engine

## Overview

Phase 4 builds the strategy validation layer from section 7 of the master plan: a backtesting engine with realistic execution frictions, survivorship/look-ahead bias prevention, 10 pre-built strategy templates, walk-forward validation, Monte Carlo simulation, Optuna parameter optimization, and an approval checklist that gates strategies before live deployment (Phase 5).

**Plan:** `docs/superpowers/plans/2026-07-09-phase4-backtesting.md`

### Deviation from the master plan: no VectorBT

Installing VectorBT force-upgrades the pinned `numpy` 1.26 → 2.4 and `pandas` 2.2 → 3.0, breaking the dependency set every other phase is tested against. Consistent with Phase 2's precedent (pure-NumPy indicators instead of `pandas-ta`/`TA-Lib`), the engine is a lean vectorized-signal + daily-loop simulator in pandas/NumPy. Optuna installs cleanly and is used as planned.

---

## What Was Built

### A. Engine (`backtest/engine.py`)

Long/flat daily portfolio simulator with a no-look-ahead execution model:

- Signals computed on bar close **t**, filled at bar **t+1**'s open with slippage and commission applied on both sides
- Stop loss / take profit checked intrabar against each bar's low/high; gaps through a level fill at the open
- Fixed-fractional sizing (`position_size` × current equity), bounded by `max_positions` and available cash
- Open positions at end-of-data are closed at the final close (`exit_reason: "end_of_data"`) so metrics are fully realized
- Output: daily mark-to-market equity curve + trade log (entry/exit dates & prices, shares, P&L, holding days, exit reason)

### B. Frictions (`backtest/slippage.py`)

- `BacktestConfig` with the master plan [Section 7.4](../WallStreet_Trading_Platform_Plan.md#74-backtesting-standards) defaults (100K capital, 5% position size, 10 max positions, 0.1% commission, 7% stop, 20% target)
- Market-impact slippage by liquidity tier, classified from 20-day average **dollar volume** (market cap isn't stored; traded dollars drive impact): mega 0.1% → micro 3.0%
- Flat-slippage mode for deterministic tests / overrides

### C. Bias prevention (`backtest/data.py`)

- `point_in_time_universe(as_of)` — survivorship-bias fix via the Phase 1 `universe_events` table
- `get_fundamentals_as_of(symbol, as_of)` — look-ahead fix: filters on `report_date` (filing date), never quarter end
- `attach_earnings_events(df, symbol)` — earnings columns for event-driven templates (`earnings_report`, `eps_beat_pct`, `days_to_earnings`; scheduled report dates are known in advance, so this is not look-ahead)

### D. Strategy templates (`backtest/strategies.py`)

10 templates in `STRATEGY_REGISTRY`, each `fn(df, **params) -> (entries, exits)`:

| Category | Templates |
|----------|-----------|
| Trend following | `ema_crossover`, `momentum_breakout`, `trend_rsi_pullback` |
| Mean reversion | `bollinger_reversion`, `rsi_extremes`, `gap_fade` |
| Event-driven | `post_earnings_breakout`, `pre_earnings_runup` |
| Score-driven (AI) | `score_threshold`, `score_with_confirmation` |

`rolling_technical_score()` reuses the canonical Phase 2 `technical_score` per bar, so score-driven backtests match the live screener's scoring. **Options templates (category 5) are deferred** — the `options_chain` table only holds snapshots from Phase 2 onward; there is no historical options surface to test against.

### E. Metrics & approval (`backtest/metrics.py`, `backtest/approval.py`)

- Total/annual return (CAGR), Sharpe, Sortino, max drawdown, Calmar, win rate, profit factor, avg win/loss, holding time, benchmark (SPY) return + alpha
- Undefined ratios (no losing days/trades) are capped at a finite sentinel (999.0) so responses stay JSON-serializable
- Approval checklist per master plan [Section 7.4](../WallStreet_Trading_Platform_Plan.md#74-backtesting-standards): Sharpe > 1.5, Sortino > 2.0, max DD < 20%, win rate > 45%, profit factor > 1.5, Calmar > 1.0, avg W/L > 2.0, return > benchmark, plus a ≥20-trade sample-size gate

### F. Validation suite

- **Walk-forward** (`walkforward.py`): rolling train/test windows (default 252/63 days); with a `param_space`, each train window is optimized and the following test window evaluated out-of-sample; OOS returns are stitched into one honest equity path
- **Monte Carlo** (`montecarlo.py`): bootstrap-resamples realized trade returns (1,000 runs) → percentile bands (p5–p95) for final equity and max drawdown, plus probability of profit
- **Optimization** (`optimize.py`): Optuna TPE over typed param spaces (`int`/`float`/`categorical`), maximizing any metric (default Sharpe); no-trade trials are penalized

### G. API (`app/api/backtest.py`)

JWT-protected; this is the data surface the Phase 6 dashboard will render.

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/backtest/strategies` | GET | Registry listing (name, category, description, params) |
| `/backtest/run` | POST | Full backtest: metrics, approval checklist, equity + drawdown curves (≤500 points), trade log, SPY benchmark, optional Monte Carlo. Symbols explicit or `universe_auto` (point-in-time universe at start date) |
| `/backtest/walk-forward` | POST | Per-window results + stitched OOS metrics + OOS approval; optional Optuna `param_space` |

---

## Test Suite

**203 passed, 0 skipped** against live TimescaleDB + Redis (155 from Phases 1–3, 48 new).

| New test file | What it covers |
|---------------|---------------|
| `test_backtest_engine.py` | Next-open fill math (exact prices), stop/target triggers, gap fills, end-of-data close-out, max positions, mark-to-market |
| `test_backtest_metrics.py` | Metric math on hand-computed series; benchmark alpha; JSON-safe ratio regression |
| `test_backtest_strategies.py` | Registry integrity (10 templates, 4 categories); each template fires on an engineered pattern; event templates stay flat without earnings data |
| `test_backtest_validation.py` | Slippage tiers, Monte Carlo determinism, Optuna bounds, walk-forward window arithmetic, approval pass/fail |
| `test_backtest_api.py` | Endpoint payload shapes, validation errors, universe_auto, config overrides, walk-forward response |

## Live Verification

Run against real TimescaleDB with seeded daily data (267 bars, AAPL + SPY):

- `POST /backtest/run` (rsi_extremes, Monte Carlo on): 3 trades executed with correct next-open fills, benchmark comparison (alpha +25.8% vs a bearish SPY path), approval correctly **rejected** (sample size + ratio thresholds), MC p5–p95 bands returned
- `POST /backtest/walk-forward`: 2 windows, stitched OOS Sharpe computed; with a `param_space`, Optuna produced different tuned params per train window
- The all-gains OOS window initially exposed a `float('inf')` JSON serialization bug — fixed with the ratio cap + regression test

```bash
cd backend && python3 -m pytest tests/ -q          # 203 passed
# with infra up:
curl -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"strategy":"ema_crossover","symbols":["AAPL"],"start":"2025-07-01","end":"2026-07-08","monte_carlo":true}' \
  http://localhost:8000/backtest/run
```

---

## Quick Reference: New File Map

```
backend/
├── backtest/
│   ├── data.py          ← OHLCV frames, PIT universe, PIT fundamentals, earnings events
│   ├── slippage.py      ← BacktestConfig + liquidity-tier slippage model
│   ├── strategies.py    ← STRATEGY_REGISTRY (10 templates) + rolling technical score
│   ├── engine.py        ← daily portfolio simulator (next-open fills, stops/targets)
│   ├── metrics.py       ← performance statistics + benchmark comparison
│   ├── walkforward.py   ← rolling train/test OOS validation
│   ├── montecarlo.py    ← bootstrap trade-return simulation
│   ├── optimize.py      ← Optuna parameter search
│   └── approval.py      ← live-deployment threshold checklist
├── app/api/backtest.py  ← /backtest/* endpoints
└── tests/
    ├── backtest_fixtures.py, test_backtest_engine.py, test_backtest_metrics.py,
    └── test_backtest_strategies.py, test_backtest_validation.py, test_backtest_api.py
```

## Known Gaps for Phase 5+

| Gap | Impact | Notes |
|-----|--------|-------|
| Long/flat only | Short strategies (score < 25) can't be tested | Add short support when Phase 5 defines shorting/margin mechanics |
| No options templates | Category 5 of the master plan untested | Needs accumulated `options_chain` history (snapshotting began in Phase 2) |
| Composite-score history is technical-only | `score_threshold` uses the technical component; fundamental/sentiment history isn't stored per-day | Persist nightly composite scores to a table to backtest the full score |
| Backtests run synchronously in the request | Long multi-symbol runs block the worker | Move to a Celery task + result polling if request times grow |
| Single-timeframe (1d) | Intraday strategies untested | Engine accepts any frame frequency; API currently loads 1d |
