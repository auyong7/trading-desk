# Phase 5 Summary: Automated Execution Engine

## Overview

Phase 5 implements section 8 of the master plan: broker-connected order execution with institutional-grade risk controls. Every order flows through the [Section 8.5](../WallStreet_Trading_Platform_Plan.md#85-execution-workflow) pipeline — **signal → RiskGate (10 checks) → position sizing → bracket order → broker → audit trail → alert** — with circuit breakers that halt all automation on daily-loss or drawdown breaches, and the paper-trading protocol gating any move to live capital.

**Plan:** `docs/superpowers/plans/2026-07-10-phase5-execution.md`

---

## What Was Built

### A. Broker Integration (`execution/broker.py`)

- `AlpacaBroker` — thin wrapper over the `alpaca-py` SDK (v0.43, installs cleanly against the pinned numpy/pandas); the only module that touches the SDK
- **Paper ↔ live is a config toggle** ([Section 8.8](../WallStreet_Trading_Platform_Plan.md#88-deliverables-for-phase-5)): `TradingClient(..., paper=settings.ALPACA_PAPER)` — zero code changes to switch
- Full order lifecycle: market / limit / **bracket** (entry + take-profit + stop-loss in one instruction), cancel, open-order listing, position close, close-all
- `fill_summary()` normalizes every broker order into a dict with explicit **partial-fill state** (`filled_qty`, `remaining_qty`, `partial_fill`)
- Cleanly disabled without credentials: API returns 503, tasks skip (same gate pattern as the Phase 3 AI layer)
- WebSocket reconnect ([Section 8.8](../WallStreet_Trading_Platform_Plan.md#88-deliverables-for-phase-5) deliverable) already shipped in Phase 1 (`ingest/polygon_websocket.py`, exponential backoff capped at 60s) — verified, and its `quote:{symbol}` cache feeds the spread check
- **IBKR deferred** (master plan marks it optional; it exists for options/futures the platform doesn't trade yet)

### B. Position Sizing (`execution/sizing.py`)

- `fixed_fractional` — [Section 8.3](../WallStreet_Trading_Platform_Plan.md#83-position-sizing-engine) verbatim: risk 2% of portfolio per trade, sized by stop distance, hard-capped at 10% of portfolio per name
- `kelly_fraction` / `kelly_size` — Kelly criterion with a half-Kelly cap (full Kelly overbets when the edge estimate is noisy), floored at zero, bounded by the position cap

### C. RiskGate (`execution/risk_gate.py`)

All 10 [Section 8.4](../WallStreet_Trading_Platform_Plan.md#84-risk-controls-non-negotiable) pre-trade checks, each returning `{name, passed, detail}` so rejections are explainable:

| # | Check | Behavior |
|---|-------|----------|
| 1 | Automation halt | fail closed (circuit breaker / manual halt wins) |
| 2 | Position size ≤ 10% of equity | fail closed |
| 3 | Sector concentration ≤ 40% | **fails open + note** — no sector metadata in the platform yet |
| 4 | Earnings blackout (2 days) | Redis `earnings:calendar` hash; fails open with note when uncached |
| 5 | Market hours (market orders) | fail closed; limit orders allowed off-hours |
| 6 | Liquidity ≥ 500K sh/day (20d avg) | fail closed, real OHLCV query |
| 7 | Spread ≤ 0.5% | live `quote:{symbol}` bid/ask; fails open with note when no quote |
| 8 | Beta-weighted exposure ≤ 1.5 | 60-day returns vs SPY from OHLCV; fails open without history |
| 9 | Pairwise correlation ≤ 0.85 vs holdings | 60-day return correlation; fails open without history |
| 10 | Drawdown halt (15% from peak) | fail closed; updates the Redis equity peak |

### D. Circuit Breakers (`execution/circuit_breaker.py`)

- Halt state in Redis (`exec:halted`) so every API/worker process sees it immediately
- **Daily loss**: equity vs prior close ≤ -3% → halt with TTL to the next session + critical alert
- **Drawdown**: -15% from the tracked equity peak (`exec:equity_peak`) → halt + critical alert
- Manual halt/clear (the dashboard kill switch)

### E. Executor Pipeline (`execution/executor.py`)

`execute_signal(signal, session)` — the [Section 8.5](../WallStreet_Trading_Platform_Plan.md#85-execution-workflow) workflow: account + positions snapshot → fixed-fractional sizing off the signal's stop (defaults: 7% stop / 20% target, matching Phase 4's `BacktestConfig`) → RiskGate → bracket submission → row in the **`orders`** table (new Alembic migration `b2c3d4e5f6a7`) → alert ("New trade entered…" / rejection with the failed check names).

### F. Alerts

All execution events route through the existing Slack-compatible `ALERT_WEBHOOK_URL` with level prefixes: trade entered (info), partial fill / order rejected / manual halt (warning), circuit breaker (critical). **Email/SMS channels are a documented gap** — they need SMTP/Twilio credentials that don't exist in the platform yet.

### G. Paper Trading Protocol (`execution/validation.py`)

[Section 8.7](../WallStreet_Trading_Platform_Plan.md#87-paper-trading-protocol) checklist as a pure function + endpoint: ≥60 paper trading days, paper return & Sharpe within 15% of backtest, plus the go-live protocol reminders (start at 25% sizing for 30 days, full size only after live validation, breakers armed).

### H. API (`app/api/execution.py`) — all JWT-protected

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/execution/account` | GET | Broker account snapshot (equity, cash, buying power, paper flag) |
| `/execution/positions` | GET | Live broker positions |
| `/execution/orders` | GET | Audit trail from the orders table (`?status=`, `?strategy=`) |
| `/execution/orders` | POST | Signal through the full pipeline; risk rejection → 422 with the check list |
| `/execution/orders/{id}` | DELETE | Cancel at broker + mark the row |
| `/execution/risk` | GET | Halt state, daily P&L %, drawdown from peak, full limits table (works without broker creds) |
| `/execution/halt` | POST / DELETE | Manual circuit breaker / clear (`?reason=`, 10+ characters) |
| `/execution/close-all` | POST | Force-close all positions — requires `{"confirm": true}`, auto-halts afterwards |
| `/execution/paper-validation` | POST | [Section 8.7](../WallStreet_Trading_Platform_Plan.md#87-paper-trading-protocol) checklist on paper vs backtest metrics |

### I. Scheduled Tasks (`app/tasks/execution_tasks.py`)

| Task | Schedule | Purpose |
|------|----------|---------|
| `sync_order_status` | */2 min, market hours | Poll broker for non-final orders → update rows; alert fills & partial fills |
| `refresh_earnings_calendar` | 05:30 ET weekdays | Alpha Vantage calendar → Redis hash for the blackout check |
| `daily_circuit_reset` | 09:25 ET weekdays | Pre-open account snapshot, peak refresh, halt-state log |
| `execute_ai_setups` | 09:35 ET weekdays | **Opt-in twice**: runs only with `AUTO_EXECUTE_AI_SETUPS=true` *and* paper mode; feeds Phase 3 `ai:trade_setups` (High/Medium confidence, long-only) through the full pipeline |

Order monitoring is deliberately poll-based rather than Alpaca's streaming socket — simpler, restart-safe, and minute-level fill latency is fine for daily-bar strategies.

---

## Test Suite

**250 passed, 0 skipped** against live TimescaleDB + Redis (203 from Phases 1–4, 47 new).

| New test file | What it covers |
|---------------|---------------|
| `test_execution_sizing.py` | Fixed-fractional master-plan example, caps, degenerate inputs, Kelly math |
| `test_execution_broker.py` | Credential gate, paper flag, bracket request construction, partial-fill detection, normalization |
| `test_execution_risk_gate.py` | Every check pass/fail + fail-open notes, correlation blocking, aggregate, both circuit breakers |
| `test_execution_executor.py` | Happy path (sizing → submit → persist → alert), rejection blocks submission, default stop/target, paper checklist |
| `test_execution_api.py` | Endpoint shapes, 503 gating, 422 risk rejection, halt round-trip, close-all confirmation, task/beat registration, AI auto-exec opt-in + live-mode refusal |

## Live Verification

- Migration `b2c3d4e5f6a7` applied against live TimescaleDB (`orders` table + 3 indexes)
- Live API: 401 without JWT, 503 without Alpaca creds, `/execution/risk` snapshot from live Redis, halt/clear round-trip, empty audit trail from the live table
- **Pipeline smoke** (only the Alpaca SDK stubbed): all 10 RiskGate checks ran against live DB/Redis — liquidity computed from real OHLCV (72.7M avg shares/day on seeded AAPL) — bracket submitted, "New trade entered" alert fired, and the order row landed in the live `orders` table

---

## Quick Reference: New File Map

```
backend/
├── execution/
│   ├── broker.py           ← alpaca-py wrapper, paper toggle, order lifecycle
│   ├── sizing.py           ← fixed fractional + Kelly
│   ├── risk_gate.py        ← the 10 pre-trade checks
│   ├── circuit_breaker.py  ← daily-loss / drawdown / manual halts (Redis)
│   ├── executor.py         ← [Section 8.5](../WallStreet_Trading_Platform_Plan.md#85-execution-workflow) pipeline + orders persistence + alerts
│   └── validation.py       ← [Section 8.7](../WallStreet_Trading_Platform_Plan.md#87-paper-trading-protocol) paper-trading checklist
├── app/
│   ├── api/execution.py    ← /execution/* endpoints
│   ├── tasks/execution_tasks.py ← 4 scheduled tasks
│   ├── models/order.py     ← Order audit-trail model
│   └── worker.py           ← +4 Phase 5 beat entries
└── alembic/versions/b2c3d4e5f6a7_add_orders_table.py
```

## Known Gaps for Phase 6+

| Gap | Impact | Notes |
|-----|--------|-------|
| Long-only | No short execution | Blocked on shorting/margin mechanics decision; matches Phase 4's long/flat engine |
| Sector check unenforced | 40% sector cap passes open | Add GICS sector metadata to the universe (also unblocks the Phase 3 rotation report) |
| Email/SMS alerts | Webhook (Slack) only | Needs SMTP/Twilio credentials + channel router |
| IBKR | Options/futures execution absent | Master plan marks it optional; revisit with options strategies |
| No live position ↔ strategy attribution | `orders.strategy` tags entries, but broker positions aren't mapped back per strategy | Phase 8 journaling can join fills to strategies via the audit trail |
| Paper metrics not auto-computed | `/execution/paper-validation` takes metrics as input | Phase 8 analytics should compute paper metrics from the orders table |
