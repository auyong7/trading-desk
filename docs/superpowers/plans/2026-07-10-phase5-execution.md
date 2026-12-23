# Phase 5: Automated Execution Engine Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Execute trading strategies automatically with institutional-grade risk controls, per section 8 of `docs/WallStreet_Trading_Platform_Plan.md`: Alpaca paper-trading integration with the full order lifecycle, a position sizing engine (fixed fractional + Kelly), a RiskGate running all 10 pre-trade checks, circuit breakers, alerting, order monitoring with partial-fill handling, a zero-code-change paper↔live toggle, and the paper-trading validation checklist.

**Architecture:** A `backend/execution/` package layered like the rest of the platform: `broker.py` (thin `alpaca-py` wrapper — the only file that touches the SDK; paper/live selected purely by config), `sizing.py` (pure sizing math), `risk_gate.py` (10 pre-trade checks over DB/Redis/broker state), `circuit_breaker.py` (halt flags in Redis), `executor.py` (the [Section 8.5](../../WallStreet_Trading_Platform_Plan.md#85-execution-workflow) pipeline: signal → gate → size → bracket order → persist → alert), and `validation.py` (the [Section 8.7](../../WallStreet_Trading_Platform_Plan.md#87-paper-trading-protocol) paper protocol checklist). Orders are persisted to a new `orders` table (Alembic migration) — the execution audit trail and Phase 8's journaling source. A JWT-protected `/execution` API exposes account, positions, orders, manual signals, halt controls, and risk status; Celery tasks keep order state synced and cache the earnings calendar for the blackout check.

**Tech Stack:** Python 3.11, `alpaca-py` (installs cleanly against pinned numpy/pandas), FastAPI, SQLAlchemy 2.0 + Alembic, Celery + Redis, TimescaleDB.

## Scope decisions

- **Paper-first, disabled-by-default:** with no `ALPACA_API_KEY` configured, the execution layer is cleanly disabled (API returns 503, tasks skip) — same pattern as the Phase 3 AI gate. `ALPACA_PAPER=true` is the default; flipping to live is a config change only ([Section 8.8](../../WallStreet_Trading_Platform_Plan.md#88-deliverables-for-phase-5) toggle deliverable).
- **IBKR integration deferred** (master plan marks it optional; it exists for options/futures which the platform doesn't trade yet).
- **Alert channels:** all alerts route through the existing Slack-compatible `ALERT_WEBHOOK_URL` with priority prefixes. Email/SMS need SMTP/Twilio credentials that don't exist — documented gap, single-webhook fan-out until then.
- **WebSocket reconnect** ([Section 8.8](../../WallStreet_Trading_Platform_Plan.md#88-deliverables-for-phase-5)) already shipped in Phase 1 (`ingest/polygon_websocket.py`, exponential backoff capped at 60s) — verified, not rebuilt. Its `quote:{symbol}` Redis cache feeds the spread check.
- **Order monitoring is poll-based** (Celery task every 2 minutes in market hours syncing open orders from the broker) rather than Alpaca's streaming trade-updates socket — simpler, restart-safe, and fill latency of minutes is acceptable for daily-bar strategies.
- **Data-limited checks fail open with an explicit note:** sector concentration (no sector metadata in the platform yet) and spread (needs a live quote in Redis) pass with `data_unavailable` in the detail rather than blocking all paper trading; the hard checks (halt flags, sizing, liquidity, market hours, blackout, beta, correlation, drawdown) fail closed. Documented per check.
- **AI setup auto-execution is opt-in twice:** the `execute_ai_setups` task only runs when `AUTO_EXECUTE_AI_SETUPS=true` *and* the broker is in paper mode. Live auto-execution requires editing the task — deliberate friction until the [Section 8.7](../../WallStreet_Trading_Platform_Plan.md#87-paper-trading-protocol) paper protocol is satisfied.

---

## File Map

| Path | Action | Responsibility |
|------|--------|----------------|
| `backend/requirements.txt` | Modify | Add `alpaca-py` |
| `backend/app/core/config.py` | Modify | `ALPACA_API_KEY`, `ALPACA_SECRET_KEY`, `ALPACA_PAPER=True`, `AUTO_EXECUTE_AI_SETUPS=False` |
| `backend/.env.example` | Modify | Document the new keys |
| `backend/alembic/versions/b2c3d4e5f6a7_add_orders_table.py` | Create | `orders` table (audit trail + journal source) |
| `backend/app/models/order.py` | Create | `Order` model |
| `backend/execution/broker.py` | Create | `AlpacaBroker`: account, positions, submit market/limit/bracket, cancel, order status, partial-fill summary |
| `backend/execution/sizing.py` | Create | Fixed-fractional (risk 2%/trade, stop-distance, 10% cap) + Kelly (half-Kelly cap) |
| `backend/execution/risk_gate.py` | Create | `RiskGate.check_all` — the 10 [Section 8.4](../../WallStreet_Trading_Platform_Plan.md#84-risk-controls-non-negotiable) checks |
| `backend/execution/circuit_breaker.py` | Create | Redis halt flags: daily-loss (-3%), drawdown (-15%), manual override |
| `backend/execution/executor.py` | Create | [Section 8.5](../../WallStreet_Trading_Platform_Plan.md#85-execution-workflow) pipeline + order persistence + alerts |
| `backend/execution/validation.py` | Create | [Section 8.7](../../WallStreet_Trading_Platform_Plan.md#87-paper-trading-protocol) paper-trading validation checklist |
| `backend/app/api/execution.py` | Create | `/execution/*` endpoints (JWT-protected) |
| `backend/app/tasks/execution_tasks.py` | Create | `sync_order_status`, `refresh_earnings_calendar`, `execute_ai_setups`, `daily_circuit_reset` |
| `backend/app/worker.py` | Modify | Include module + beat entries |
| `backend/app/main.py` | Modify | Register execution router |
| `backend/tests/test_execution_broker.py` | Create | Broker wrapper with mocked `TradingClient` |
| `backend/tests/test_execution_sizing.py` | Create | Sizing math |
| `backend/tests/test_execution_risk_gate.py` | Create | Every check pass/fail + fail-open notes |
| `backend/tests/test_execution_executor.py` | Create | Pipeline: gate rejection, sizing, persistence, alerts |
| `backend/tests/test_execution_api.py` | Create | Endpoint shapes, disabled gating, halt controls |
| `docs/phase5-summary.md` | Create | Phase 5 summary (post-implementation) |

---

### Task 1: Config, dependency, orders table

- [ ] Add `alpaca-py` to requirements; config keys with safe defaults; `.env.example` entries
- [ ] Migration `b2c3d4e5f6a7` (revises `a1b2c3d4e5f6`): `orders` table — id, broker_order_id (unique idx), client_order_id, symbol (idx), side, qty, filled_qty, order_type, order_class, limit_price, stop_price, take_profit_price, stop_loss_price, status, strategy, paper (bool), submitted_at, updated_at, filled_avg_price
- [ ] `app/models/order.py` matching the schema; import in models `__init__` if the package re-exports

### Task 2: Broker wrapper (`execution/broker.py`)

- [ ] `broker_enabled()` gate on API keys; `AlpacaBroker` builds `TradingClient(key, secret, paper=settings.ALPACA_PAPER)` — the paper↔live toggle is this one constructor arg
- [ ] `get_account() -> dict` (equity, cash, buying_power, paper flag), `get_positions() -> list[dict]`, `get_order(id)`, `list_open_orders()`, `cancel_order(id)`, `close_position(symbol)`, `close_all_positions()`
- [ ] `submit_market`, `submit_limit`, `submit_bracket` (entry + take-profit + stop-loss via `OrderClass.BRACKET`)
- [ ] `fill_summary(order) -> dict` — normalized status incl. partial-fill state (filled_qty vs qty)
- [ ] Tests mock `alpaca.trading.client.TradingClient`

### Task 3: Sizing (`execution/sizing.py`)

- [ ] `fixed_fractional(portfolio_value, entry_price, stop_price, risk_per_trade_pct=0.02, max_position_pct=0.10) -> int` — [Section 8.3](../../WallStreet_Trading_Platform_Plan.md#83-position-sizing-engine) math verbatim
- [ ] `kelly_fraction(win_rate, avg_win, avg_loss, cap=0.5)` + `kelly_size(...)` — half-Kelly cap, never negative
- [ ] Hand-computed unit tests

### Task 4: Circuit breakers (`execution/circuit_breaker.py`)

- [ ] Redis flags: `exec:halted` (value = reason JSON). `halt(reason, level)`, `is_halted() -> str | None`, `clear_halt()`
- [ ] `check_daily_loss(account)` — equity vs `last_equity` ≤ -3% → halt until next trading day (TTL to next midnight ET) + critical alert
- [ ] `check_drawdown(account)` — track peak at `exec:equity_peak`; -15% from peak → halt + critical alert
- [ ] Tests with fake Redis (MagicMock)

### Task 5: RiskGate (`execution/risk_gate.py`)

`check_all(order_intent, account, positions) -> {passed, checks: [{name, passed, detail}]}` — all 10 [Section 8.4](../../WallStreet_Trading_Platform_Plan.md#84-risk-controls-non-negotiable) checks:

| # | Check | Data source | On missing data |
|---|-------|------------|-----------------|
| 1 | Daily loss halt / manual halt | circuit_breaker Redis flags | closed (halt wins) |
| 2 | Max position size 10% | intent notional vs account equity | closed |
| 3 | Sector concentration 40% | no sector metadata yet | **open + note** |
| 4 | Earnings blackout 2 days | Redis `earnings:calendar` hash (Celery-cached) | open + note |
| 5 | Market hours | zoneinfo ET clock (market orders only) | closed |
| 6 | Liquidity ≥ 500K sh/day | ohlcv 20-day avg volume | closed |
| 7 | Spread ≤ 0.5% | Redis `quote:{symbol}` bid/ask | **open + note** |
| 8 | Portfolio beta ≤ 1.5 | 60-day returns vs SPY from ohlcv | open + note |
| 9 | Correlation ≤ 0.85 vs holdings | 60-day return correlation from ohlcv | open + note |
| 10 | Drawdown halt 15% | circuit_breaker peak tracking | closed |

- [ ] Tests: each check pass/fail, fail-open notes present, `check_all` aggregates

### Task 6: Executor pipeline + validation

- [ ] `executor.execute_signal(signal, session) -> dict` — [Section 8.5](../../WallStreet_Trading_Platform_Plan.md#85-execution-workflow): RiskGate → sizing (fixed fractional off the signal's stop) → bracket construction (stop/target from signal or config %) → broker submission → `orders` row → `send_alert` ("New trade entered", medium). Rejections logged + alerted with the failed checks
- [ ] `validation.paper_validation_checklist(paper_metrics, backtest_metrics, paper_days)` — [Section 8.7](../../WallStreet_Trading_Platform_Plan.md#87-paper-trading-protocol): ≥60 trading days, |paper − backtest| within 15% on return/Sharpe, sign-off items; pure function
- [ ] Tests: rejection path, happy path persists order + alert fired, validation math

### Task 7: API (`app/api/execution.py`)

| Endpoint | Method | Behavior |
|----------|--------|----------|
| `/execution/account` | GET | Broker account snapshot (equity, cash, buying power, paper flag) |
| `/execution/positions` | GET | Live broker positions |
| `/execution/orders` | GET | Order audit trail from DB (`?status=`, `?strategy=`, `?limit=`) |
| `/execution/orders` | POST | Manual signal through the full pipeline; returns risk results + order or rejection |
| `/execution/orders/{broker_order_id}` | DELETE | Cancel at broker + mark row |
| `/execution/risk` | GET | Gate snapshot: halt flag, daily P&L %, drawdown from peak, limit table |
| `/execution/halt` | POST/DELETE | Manual circuit breaker (pause all automation) / clear |
| `/execution/close-all` | POST | Force-close all positions — requires `{"confirm": true}` |
| `/execution/paper-validation` | POST | Run the [Section 8.7](../../WallStreet_Trading_Platform_Plan.md#87-paper-trading-protocol) checklist on supplied paper vs backtest metrics |

- [ ] 503 when broker unconfigured; all routes JWT-protected; tests with mocked broker

### Task 8: Celery tasks & schedule

| Task | Schedule | Purpose |
|------|----------|---------|
| `sync_order_status` | */2 min, market hours | Poll broker for open orders → update rows; alert fills & partial fills |
| `refresh_earnings_calendar` | 05:30 ET weekdays | Alpha Vantage calendar → Redis `earnings:calendar` hash (blackout check source) |
| `daily_circuit_reset` | 09:25 ET weekdays | Clear expired daily-loss halt, reset daily baseline |
| `execute_ai_setups` | 09:35 ET weekdays | **Opt-in** (`AUTO_EXECUTE_AI_SETUPS` + paper mode): feed Phase 3 `ai:trade_setups` through the pipeline |

- [ ] Reuse `_on_failure` DLQ/alert pattern; skip cleanly when broker unconfigured

### Task 9: Verification & docs

- [ ] Full suite green; migration applies against live TimescaleDB
- [ ] Live API exercise: disabled gating (503), `/execution/risk` snapshot against live Redis/DB, halt/clear round-trip
- [ ] `docs/phase5-summary.md`
