# Phase 7 Summary: Risk Management System

## Overview

Phase 7 implements section 10 of the master plan: continuous portfolio-level risk monitoring with automated protection. A 60-second monitor loop computes the full [Section 10.1](../WallStreet_Trading_Platform_Plan.md#101-real-time-risk-metrics) metric set during market hours, fires deduplicated threshold alerts, invokes the Phase 5 circuit breakers (the "automated" part of automated protection), and persists per-cycle equity snapshots — which also closes the Phase 6 gap by powering the portfolio-vs-SPY chart. On top of that: VaR + CVaR, portfolio Greeks, a 4-scenario + custom stress-test engine, AI hedge recommendations, and a risk widget embedded in the dashboard.

**Plan:** `docs/superpowers/plans/2026-07-10-phase7-risk.md`

---

## What Was Built

### A. Risk math (`risk/metrics.py`) — pure, unit-tested

- **VaR two ways** ([Section 10.6](../WallStreet_Trading_Platform_Plan.md#106-deliverables-for-phase-7)): parametric (mean/σ normal quantile via stdlib `NormalDist`) and historical simulation (empirical percentile); the snapshot reports the more conservative of the two
- **CVaR / Expected Shortfall** ([Section 10.2](../WallStreet_Trading_Platform_Plan.md#102-cvar--expected-shortfall)): mean loss in the worst 5% tail; the snapshot also reports the CVaR/VaR ratio with a fat-tail alert above 1.5
- **Portfolio beta**: value-weighted per-name covariance vs SPY over 120 trading days
- **Correlation risk**: average pairwise correlation across holdings
- **Liquidity risk**: portfolio weight in small/micro dollar-volume tiers (reuses the Phase 4 `liquidity_tier` classifier)
- **Earnings exposure**: portfolio weight reporting within 7 days (reads the Phase 5 Redis earnings calendar)
- **Portfolio Greeks** ([Section 10.3](../WallStreet_Trading_Platform_Plan.md#103-portfolio-greeks-options-heavy-portfolios)): net delta/gamma/theta/vega sums — full math implemented; reports zeros with a note since execution is equity-only today

### B. Live monitor (`risk/monitor.py` + `risk_monitor` beat task)

Every minute during market hours (crontab minimum = the [Section 10.1](../WallStreet_Trading_Platform_Plan.md#101-real-time-risk-metrics) 60-second cadence):

1. Snapshot assembly from broker account/positions + OHLCV history + Redis caches; every metric carries `{value, threshold, breached, note?}`
2. **[Section 10.1](../WallStreet_Trading_Platform_Plan.md#101-real-time-risk-metrics) thresholds**: VaR > 3%, beta > 1.5, drawdown > 10%, concentration > 40%, correlation > 0.70, illiquid > 20%, earnings exposure > 30%
3. **Deduplicated alerts** — one webhook alert per metric per hour (Redis TTL keys), not one every 60 seconds
4. **Automated protection** — the loop runs the Phase 5 `check_daily_loss` / `check_drawdown` breakers, so a breach halts all automation platform-wide
5. Snapshot cached at `risk:snapshot` (5-min TTL, feeds the API/widget) and an `equity_snapshots` row (time, equity, cash, positions value, SPY close — migration `c3d4e5f6a7b8`) appended per cycle

Data-limited conventions carried forward: sector concentration reports the **largest single position as a proxy** (no GICS metadata — running gap) and is labeled `data_unavailable`; earnings exposure notes when the calendar is uncached.

### C. Stress-test engine (`risk/stress.py`, [Section 10.5](../WallStreet_Trading_Platform_Plan.md#105-stress-testing-on-demand))

- Scenarios: **2008 crisis (-57%)**, **COVID 2020 (-34%)**, **2022 rate cycle (-33%)**, **dot-com bust (-78%)**, plus **custom** user-defined shocks
- Model: beta-scaled index shock (position loss = value × beta × shock), with per-symbol betas computed from 120-day returns vs SPY (1.0 fallback without history) — honest given no per-name factor model, and stated in every response

### D. AI hedge recommendations ([Section 10.4](../WallStreet_Trading_Platform_Plan.md#104-hedging-module))

`build_hedge_prompt` + `ClaudeAnalyst.recommend_hedges` (Sonnet): protective puts on concentrated names, SPY/QQQ put spreads, VIX tail hedges when VIX is low — each sized against the exposure it offsets with cost-vs-protection framing, ranked by protection per dollar, fed by the live risk snapshot. `PROMPT_VERSION` bumped.

### E. API (`/risk/*`, JWT-protected)

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/risk/metrics` | GET | Live snapshot (monitor cache when fresh, on-demand otherwise); clean unconfigured-broker shape with the threshold table |
| `/risk/history` | GET | Equity snapshots (≤500 points) — the portfolio-vs-SPY data source |
| `/risk/greeks` | GET | Net portfolio Greeks |
| `/risk/stress-test` | POST | Scenario or custom shock; optional positions in the body (works before broker keys exist) |
| `/risk/stress-test/scenarios` | GET | Scenario catalog |
| `/risk/hedge-recommendations` | POST | AI hedges (503-gated on the Anthropic key; optional body positions) |

### F. Dashboard ([Section 10.6](../WallStreet_Trading_Platform_Plan.md#106-deliverables-for-phase-7) "risk dashboard widget")

- **`RiskWidget`** on Overview: the [Section 10.1](../WallStreet_Trading_Platform_Plan.md#101-real-time-risk-metrics) metric grid with per-metric limits, red breach badges, halt banner, and `data_unavailable` tooltips; clean empty state without broker keys
- **Portfolio page** gains: the **performance-vs-SPY chart** (both series normalized to base 100 from `/risk/history` — the Phase 6 gap, closed), a stress-test runner with per-position impact table, and an AI hedge recommendation card
- `/risk` added to both proxy layers (Vite regex + nginx)

---

## Test Suite

**284 passed, 0 skipped** against live TimescaleDB + Redis (251 from Phases 1–6, 33 new).

| New test file | What it covers |
|---------------|---------------|
| `test_risk_metrics.py` | Historical VaR ≈ 1.645σ on a large normal sample, CVaR = exact tail mean and ≥ VaR, beta on a known 2× series, correlation, liquidity/earnings weights, Greeks arithmetic |
| `test_risk_stress.py` | Scenario catalog, COVID/custom shock arithmetic on known betas, beta fallback, error cases |
| `test_risk_monitor.py` | All 9 snapshot metrics present, breach flag + single deduplicated alert across cycles, Redis caching + history persistence, breaker invocation, daily-loss halt through the loop, task/beat registration |
| `test_risk_api.py` | Cache/unconfigured shapes, history, Greeks, scenario listing, body-positions stress mode, 400/503 paths, mocked AI hedge |

Frontend: `tsc` + `vite build` clean, 15 Vitest tests (Playwright specs excluded from the unit glob).

## Live Verification

- Migration `c3d4e5f6a7b8` applied to live TimescaleDB
- All `/risk` endpoints exercised live: stress test computed **real betas from seeded OHLCV** (SPY exactly 1.0), custom shocks, history, Greeks, unconfigured-broker metric shape
- **Monitor-cycle smoke** (only the broker stubbed): real VaR/CVaR/beta/correlation from live data; a 45% concentrated portfolio correctly breached the 40% threshold and alerted exactly once; snapshot cached in Redis; equity row landed in `equity_snapshots` with the real SPY close
- **Playwright E2E: 15/15** — the prior 12 checks plus: risk widget renders on Overview, stress test responds through the UI, performance-vs-SPY section renders

---

## Quick Reference: New File Map

```
backend/
├── risk/
│   ├── metrics.py       ← VaR ×2, CVaR, beta, correlation, liquidity, earnings, Greeks
│   ├── monitor.py       ← 60s snapshot, thresholds, dedup alerts, breakers, history
│   └── stress.py        ← 4 crisis scenarios + custom, beta-scaled
├── app/api/risk.py      ← /risk/* endpoints
├── app/tasks/risk_tasks.py + worker beat entry
├── ai/prompts.py + ai/claude_client.py   ← hedge prompt + recommend_hedges
└── alembic/versions/c3d4e5f6a7b8_add_equity_snapshots.py
frontend/
├── src/components/RiskWidget.tsx          ← [Section 10.1](../WallStreet_Trading_Platform_Plan.md#101-real-time-risk-metrics) grid on Overview
├── src/components/charts.tsx              ← + CompareChart (base-100 two-series)
└── src/pages/Portfolio.tsx                ← vs-SPY chart, stress runner, hedge card
```

## Known Gaps for Phase 8+

| Gap | Impact | Notes |
|-----|--------|-------|
| Sector concentration is a single-position proxy | True sector rollup absent | The GICS metadata gap, now blocking three phases' features — worth resolving in Phase 8 or a follow-up |
| Greeks are structurally zero | No options risk in practice | Full math is in place; activates when options positions/execution exist |
| Stress model is single-factor (beta vs SPY) | No rate/sector/FX factors | Custom scenarios cover ad-hoc questions; a factor model is future work |
| Equity history starts now | vs-SPY chart is sparse until the monitor accumulates sessions | By design — snapshots begin with the loop |
| Hedge recommendations are advisory text | No one-click hedge execution | Deliberate: hedges go through the same manual order pipeline + risk gate |
