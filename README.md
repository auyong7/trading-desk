# Trading Desk

A personal algorithmic trading platform: real-time market data ingestion, technical/fundamental/sentiment scoring, AI trade analysis (Claude), backtesting, paper/live execution through Alpaca, risk monitoring, a trade journal, and a React dashboard.

All 8 phases of the build plan (`docs/WallStreet_Trading_Platform_Plan.md`) are implemented and verified. See [Project summary](#project-summary) below for what that means in practice, and [What's next](#whats-next) for the known gaps.

**New to this codebase?** Start with **[`docs/START_HERE.md`](docs/START_HERE.md)** — a guided reading order through all the docs below, built for someone picking up the platform for the first time.

## Table of contents

- [Architecture](#architecture)
- [Stack](#stack)
- [Features](#features)
- [Getting started](#getting-started)
- [Production deployment](#production-deployment)
- [Testing](#testing)
- [Environment variables](#environment-variables)
- [Scheduled tasks](#scheduled-tasks)
- [Project summary](#project-summary)
- [What's next](#whats-next)
- [Documentation index](#documentation-index)

## Architecture

```
trading-desk/
├── backend/                   # Python 3.11, FastAPI, async SQLAlchemy 2, Celery
│   ├── app/
│   │   ├── main.py            # FastAPI app factory, router mounts, CORS
│   │   ├── worker.py          # Celery app + 26-entry beat schedule (ET timezone)
│   │   ├── api/               # HTTP/WS routers, one file per domain
│   │   │   ├── auth.py        #   /auth       — register, login (JWT)
│   │   │   ├── data.py        #   /data       — ohlcv, screener, universe, macro, fundamentals, sentiment
│   │   │   ├── ws.py          #   /ws/quotes  — live quote WebSocket
│   │   │   ├── ai.py          #   /ai         — briefs, setups, playbooks, chat, sector rotation
│   │   │   ├── backtest.py    #   /backtest   — strategy runs, walk-forward, Monte Carlo, approval
│   │   │   ├── execution.py   #   /execution  — orders, risk gate status, paper-validation, circuit breakers
│   │   │   ├── risk.py        #   /risk       — VaR/CVaR, stress tests, live monitor snapshot
│   │   │   ├── analytics.py   #   /analytics  — journal, P&L slicing, edge report, wash sales, digest
│   │   │   └── health.py      #   /health     — liveness + data-pipeline health
│   │   ├── core/                   # config (pydantic-settings), db session, redis client,
│   │   │                           #   JWT auth, rate limiter, webhook/SMTP/SMS alerting
│   │   ├── models/                 # SQLAlchemy ORM: user, market (OHLCV/hypertable), universe,
│   │   │                           #   order, trade, alert
│   │   ├── schemas/                # Pydantic request/response models
│   │   ├── services/               # cross-cutting services (e.g. watchlist alert evaluation)
│   │   └── tasks/                  # Celery task bodies, grouped by domain
│   │       ├── ingest_tasks.py     #   universe sync, OHLCV ingest, macro/regime/score refresh, gap detection
│   │       ├── ai_tasks.py         #   nightly auto trade setups, AI audit-log purge
│   │       ├── backtest_tasks.py   #   async backtest job runner
│   │       ├── execution_tasks.py  #   order-status sync, circuit-breaker reset
│   │       ├── auto_trade_tasks.py #   AI and noob-mode auto-execution
│   │       ├── risk_tasks.py       #   60-second live risk monitor
│   │       └── journal_tasks.py    #   nightly journal sync, weekly digest
│   │
│   ├── analysis/              # Pure NumPy indicators (RSI, MACD, Bollinger, EMAs, ATR, OBV…),
│   │                          #   fundamental + valuation scoring, composite 0–100 score,
│   │                          #   market regime detection, scan templates, multi-timeframe aggregation
│   ├── ingest/                # Provider clients: Polygon (REST + WebSocket), SEC EDGAR (Form 4),
│   │                          #   FRED (macro), Alpha Vantage (fundamentals), news + social sentiment,
│   │                          #   options chain/flow, sector metadata, symbol universe
│   ├── ai/                    # ClaudeAnalyst — Anthropic SDK client, prompt-context builders,
│   │                          #   versioned prompt library (Sonnet for analysis, Haiku for chat)
│   ├── backtest/              # Event-driven engine (no-look-ahead), 8 strategy templates,
│   │                          #   walk-forward + Optuna optimization, Monte Carlo, liquidity-tiered
│   │                          #   slippage, metrics, Section 7.4 approval checklist
│   ├── execution/             # Alpaca broker adapter, 11-check RiskGate, position sizing
│   │                          #   (fixed-fractional + half-Kelly), circuit breakers, order executor,
│   │                          #   paper-validation checklist
│   ├── risk/                  # VaR/CVaR/beta/concentration math, stress-test scenarios,
│   │                          #   60-second live portfolio monitor
│   ├── journal/               # FIFO trade builder over the order audit trail, P&L analytics,
│   │                          #   wash-sale detection (Section 11.3), Form 8949 export
│   ├── alembic/               # DB migrations (hypertables, all tables) — `alembic upgrade head`
│   └── tests/                 # pytest suite (55+ files) — one per module above, plus API/integration tests
│
├── frontend/                  # React 18 + TypeScript + Vite + Tailwind + Zustand SPA
│   ├── src/
│   │   ├── main.tsx / App.tsx       # entry point, router
│   │   ├── pages/                   # 9 dashboard modules — see Features below
│   │   ├── components/              # CandleChart, RiskWidget, Layout, ProtectedRoute, shared UI primitives
│   │   ├── stores/                  # Zustand stores: auth (JWT in memory only), watchlist (localStorage)
│   │   ├── hooks/                   # useQuotes — live WS quote subscription
│   │   ├── api/                     # typed REST client + response types
│   │   └── __tests__/               # Vitest unit tests
│   ├── e2e/dashboard.spec.mjs       # Playwright smoke test against a live stack (login → every module)
│   └── nginx.conf                   # production reverse proxy: TLS, IP allowlist, gzip, SPA fallback
│
├── infra/
│   ├── docker-compose.yml           # dev stack: TimescaleDB + Redis (+ optional backend/worker/frontend)
│   └── docker-compose.prod.yml      # production stack — see docs/deployment/DEPLOY_DIGITALOCEAN.md
│
├── docs/
│   ├── START_HERE.md                          # start here — guided reading order through everything below
│   ├── WallStreet_Trading_Platform_Plan.md    # master build plan (all 8 phases, source of truth for scope)
│   ├── PLATFORM_STATUS.md                     # phase-by-phase done/todo/notes, cross-phase gaps, go-live checklist
│   ├── EASY_MODE.md                           # the beginner-friendly Easy Mode panel — what/why/how
│   ├── phases/
│   │   └── phase1-summary.md … phase8-summary.md      # per-phase implementation deep dives
│   ├── deployment/
│   │   ├── DEPLOY_LOCALHOST.md                     # local development deploy guide
│   │   ├── DEPLOY_DIGITALOCEAN.md                  # production deploy guide
│   │   └── TESTING_STEPS.md                        # testing guide (unit, e2e, manual QA)
│   └── superpowers/                            # internal AI-agent planning artifacts — skip unless curious
│
└── scripts/                  # operational one-offs (currently empty — ad hoc scripts land here)
```

## Stack

FastAPI · TimescaleDB (PostgreSQL 15) · Redis 7 · Celery + Beat · SQLAlchemy 2 (async) · Alembic · httpx · Anthropic SDK · Alpaca-py · React 18 + Vite + TypeScript + Tailwind + Zustand · Docker Compose

## Features

**Data pipeline** (`backend/ingest`, `app/tasks/ingest_tasks.py`)
- Polygon OHLCV via REST (backfill) and WebSocket (live quotes); Alpaca's IEX WebSocket as a second live-quote feed
- SEC EDGAR Form 4 insider-filing index, plus XBRL company-facts fundamentals ingest (no API key)
- FRED macro series, Alpha Vantage fundamentals
- News sentiment (Polygon) and options chain/flow snapshots
- Point-in-time symbol universe (listings/delistings) to avoid survivorship bias in backtests
- On-demand backfill (OHLCV, fundamentals, macro) when a symbol's data is missing/sparse, cooldown-gated so a bad symbol isn't refetched every view
- Watchlist symbols are synced to a backend priority set (Postgres-mirrored) so ingestion works through them ahead of the broad volume/staleness scan

**Analysis** (`backend/analysis`)
- Pure-NumPy technical indicators: RSI, MACD, Bollinger Bands, EMAs, ATR, OBV, and more
- Fundamental + valuation scoring, market regime detection (SPY trend + VIX)
- Composite 0–100 bull/bear score (technical + fundamental + sentiment), cached nightly to Redis
- Scan templates and multi-timeframe (MTF) aggregation

**AI layer — Claude or OpenAI** (`backend/ai`, `/ai/*`, provider set by `AI_PROVIDER`)
- Daily brief and on-demand trade setups (click-only, once per ET day); nightly auto setups for scores > 70 after the score refresh, market days only
- Earnings playbooks and sector-rotation report (click-only), portfolio risk analysis, interactive chat
- Weekly performance digest (Monday 06:00 ET, market days)
- Sonnet for complex analysis, Haiku for chat; prompt caching, forced tool use for guaranteed-schema output, retry with backoff

**Backtesting** (`backend/backtest`, `/backtest/*`)
- Event-driven engine: signal on close *t*, fill at open *t+1*, no look-ahead
- 8 strategy templates across trend, mean-reversion, and score-driven categories (2 earnings templates are withdrawn for lack of announcement dates)
- Walk-forward validation with per-window Optuna optimization, Monte Carlo (1000 shuffled paths)
- Liquidity-tiered slippage + commission modeling, full metrics set, [Section 7.4](docs/WallStreet_Trading_Platform_Plan.md#74-backtesting-standards) approval checklist gating live execution

**Execution — paper-first** (`backend/execution`, `/execution/*`)
- Alpaca bracket orders behind an 11-check RiskGate (halt, position size, market hours, liquidity, drawdown, wash-sale guard, and more)
- Position sizing: fixed-fractional (2% risk, 10% cap) + half-Kelly
- Redis-backed circuit breakers (daily loss, drawdown from peak, manual halt)
- Full order audit trail; auto-execution of AI setups is opt-in and paper-only

**Risk management** (`backend/risk`, `/risk/*`)
- Parametric + historical VaR (95/99), CVaR/Expected Shortfall, portfolio beta, max pairwise correlation, concentration, liquidity tiers
- 60-second live monitor (market hours) with deduplicated threshold alerts, feeding the circuit breakers
- 4 historical stress scenarios (COVID crash, 2022 rates, 2018 Q4, dot-com) plus custom shocks
- AI hedge recommendations (advisory only — never auto-executed)

**Trade journal** (`backend/journal`, `/analytics/*`)
- FIFO auto-journal built from the order audit trail (partial closes, multi-lot sells, idempotent sync)
- P&L analytics sliced 8 ways (strategy, symbol, cap tier, regime, holding bucket, entry session, weekday, sector)
- Rolling Sharpe/Sortino/Calmar + alpha/beta/IR vs SPY, statistical edge report
- Wash-sale detection (±30 days), Form 8949 CSV export, AI per-trade post-mortems, weekly performance digest

**Dashboard** (`frontend`, 9 modules behind JWT auth)
- **Overview** — index/macro snapshot, watchlist row, portfolio vs SPY
- **Scanner** — score-driven screener
- **Chart** (`StockDetail`) — candlesticks via lightweight-charts
- **Backtester** — configure and run strategies, view results
- **Portfolio / Automation** — live positions, circuit-breaker controls, halt/resume
- **Risk** (widget) — VaR/CVaR, stress tools
- **Journal** — closed trades, dimension slicer, edge report, tax export
- **Watchlist** — local watchlist with live quotes
- **AI Chat** — conversational assistant over the Claude layer
- Live quotes over `/ws/quotes`; auto-logout on 401

## Getting started

Full step-by-step instructions (prerequisites, host-run vs. full-Docker paths, troubleshooting) are in **[`docs/deployment/DEPLOY_LOCALHOST.md`](docs/deployment/DEPLOY_LOCALHOST.md)**. Fast path:

```bash
git clone https://github.com/auyong7/trading-desk.git
cd trading-desk
cp .env.example .env        # fill in API keys — see docs/deployment/DEPLOY_LOCALHOST.md

cd infra && docker compose up -d timescaledb redis

cd ../backend
pip install -r requirements.txt
alembic upgrade head
uvicorn app.main:app --reload &
PYTHONPATH=$PWD celery -A app.worker worker --loglevel=info &
PYTHONPATH=$PWD celery -A app.worker beat --loglevel=info &

cd ../frontend
npm ci && npm run dev
```

Then enable the pre-push hook (mypy + ruff on backend, typecheck + lint + test on frontend): `git config core.hooksPath scripts/hooks`.

Dashboard: `http://localhost:5173` · API docs: `http://localhost:8000/docs`. This is a single-administrator appliance: set `ADMIN_EMAIL` and `ADMIN_PASSWORD` before the first backend start, then log in with that account. Registration is closed by default. For an isolated local bootstrap only, set `REGISTRATION_ENABLED=true`; it creates one administrator and closes itself once any account exists.

## Production deployment

Do **not** deploy `infra/docker-compose.yml` to a public host — it's a dev file with no TLS or access control. Use `infra/docker-compose.prod.yml` and follow **[`docs/deployment/DEPLOY_DIGITALOCEAN.md`](docs/deployment/DEPLOY_DIGITALOCEAN.md)**, which covers droplet sizing, firewall rules, TLS, IP allowlisting, backups, monitoring, and the go-live checklist end to end.

## Testing

Full breakdown (what each suite covers, how to run subsets, and a manual QA checklist per dashboard module) is in **[`docs/deployment/TESTING_STEPS.md`](docs/deployment/TESTING_STEPS.md)**. Quick commands:

```bash
# backend — skips infra-dependent tests cleanly if DB/Redis aren't up
cd backend && pytest tests/ -x --tb=short -q

# frontend
cd frontend
npm test           # vitest unit tests
npm run build      # typecheck + production build

# browser e2e against a live stack (vite dev on :5173 + API on :8000)
E2E_EMAIL=you@example.com E2E_PASSWORD=yourpassword node e2e/dashboard.spec.mjs
```

CI spins up TimescaleDB + Redis containers automatically. All automated tests use frozen fixtures — no live API calls.

## Environment variables

`.env.example` (repo root) is the authoritative, commented list: infrastructure URLs, `JWT_SECRET`, provider keys (Polygon, FRED, Alpha Vantage, Anthropic, Alpaca), rate limits, `REGISTRATION_ENABLED`, `AUTO_EXECUTE_AI_SETUPS`, and alert channels (webhook/SMTP/Twilio). Features whose keys are unset disable themselves cleanly (503s / skipped tasks) — an empty environment is a valid, runnable state.

### Timezone

`TZ=America/New_York` (`.env.example`, `backend/app/core/config.py`'s `settings.TZ`) is the single source of truth for the platform's timezone — every NYSE market-hours check (RiskGate, circuit breakers, `/health`, ingest scheduling) and the Celery beat schedule read it, instead of a hardcoded string. It's also exported as a real OS `TZ` env var everywhere a process runs — `backend/Dockerfile` (`ENV TZ=...` + system `tzdata`), `infra/docker-compose*.yml` (via `env_file: ../.env`), and `scripts/start-dev.sh`/`scripts/dev-backend.sh` for host-run dev — so stdlib-level local time (e.g. the daily rotation of `logs/worker.log`/`logs/trading.log`/`logs/beat.log`/`logs/backend.log`) lines up with ET midnight rather than the server's own local timezone. Don't change this unless the platform itself moves off NYSE hours.

## Scheduled tasks

35 Celery beat entries drive the platform (ET timezone), defined in `backend/app/worker.py`. Scheduled AI jobs skip non-market days (weekends and NYSE holidays, `app/core/market_calendar.py`):

| Cadence | Tasks |
|---|---|
| Nightly | universe sync, macro refresh, options-chain snapshot, sector refresh, fundamentals refresh, score refresh, journal sync |
| Every 5 min (market hours) | OHLCV ingest |
| Hourly | regime refresh, news sentiment, social sentiment |
| 15 min (market hours) | candle-gap detection |
| 60 sec (market hours) | live risk monitor |
| 2 min (market hours) | order-status sync |
| Pre-market | scan, insider scan |
| After the nightly score refresh (market days) | auto trade setups (score > 70, max 5) |
| Weekly (Monday 06:00 ET, market days) | performance digest |
| Daily | circuit-breaker reset, earnings-calendar refresh |
| Continuous (opt-in) | AI setup auto-execution, watch-alert evaluation |
| Click-only (once per ET day) | daily AI brief, earnings playbooks, sector rotation report, on-demand trade setups |

## Project summary

Phases 1–8 of the master plan are built and verified against a live stack: **509 backend tests passing**, **29 frontend unit tests passing**, a clean production frontend build, and a **19/19-check Playwright E2E run** covering login → scanner → backtest → automation → risk → journal. Every API router is live-probed; AI and broker endpoints return clean 503s when credentials are absent rather than crashing.

The platform runs end-to-end today: it ingests market/macro/fundamental/sentiment data, scores the universe nightly, generates AI-assisted trade ideas and daily briefs, backtests strategies with walk-forward validation, and — when Alpaca keys are configured — places bracket orders through an 11-check risk gate in **paper trading mode**, monitors live risk every 60 seconds, and auto-journals every fill into a FIFO ledger with tax-lot and wash-sale handling.

A handful of deliberate scope decisions shape what it can't do yet: it's long-only (no shorting/margin), Alpaca-only (IBKR deferred), and there's no options-strategy trading (though the risk math supports Greeks once options positions exist). See `docs/PLATFORM_STATUS.md` for the full phase-by-phase status.

## What's next

**Before risking real capital** — the platform is explicitly gated for this (see the [go-live checklist](docs/PLATFORM_STATUS.md#go-live-checklist-unchanged-from-phase-5-section-87) in `docs/PLATFORM_STATUS.md`):
1. Configure real keys in production `.env` (Alpaca **paper** first, Anthropic, Polygon, alert webhook)
2. Run the full stack for **≥60 paper-trading days**; `/execution/paper-validation` must show paper return & Sharpe within 15% of backtest
3. Go live at **25% position sizing for 30 days** with circuit breakers armed; full size only after that validation period
4. Never expose the dashboard without the nginx IP allowlist + TLS (see `docs/deployment/DEPLOY_DIGITALOCEAN.md`)

**Recurring gaps worth resolving** (each blocks features in multiple phases — see `PLATFORM_STATUS.md` → Cross-phase themes for detail):
1. **GICS sector metadata** — one `sector` column + mapping source would unblock sector-rotation quality (AI), sector-concentration enforcement (execution), sector risk rollup (risk), and sector P&L slicing (journal) all at once
2. **Shorting/margin** — backtest, execution, and journal are all long-only by one consistent decision; extending any of them requires margin mechanics first
3. **Alert channels** — webhook, email and SMS all work but are off until configured; test them from the System Status page
4. **JWT refresh** — 24h tokens force re-login; no refresh-token endpoint yet
5. **Per-user AI rate limiting** — `/ai/*` has no rate limiter, so `?refresh=true` regenerations are unmetered spend

**Smaller, phase-specific TODOs** (full list in each `docs/phases/phaseN-summary.md` and in `PLATFORM_STATUS.md`):
- Form 4 XML parsing (insider filings are indexed, not detail-extracted)
- Alpha Vantage earnings CSV fallback for the free tier
- Chat has no server-side conversation persistence
- Watchlist alerts are display-only (no push/notification wiring)
- Backtests run synchronously in the request — long multi-symbol runs should move to a Celery job
- Frontend bundle is one ~780KB chunk — worth code-splitting if first paint becomes a concern

## Documentation index

| Doc | Purpose |
|---|---|
| [`docs/START_HERE.md`](docs/START_HERE.md) | **Start here** — guided reading order for a new dev |
| [`docs/WallStreet_Trading_Platform_Plan.md`](docs/WallStreet_Trading_Platform_Plan.md) | Master build plan — all 8 phases, original scope and spec |
| [`docs/PLATFORM_STATUS.md`](docs/PLATFORM_STATUS.md) | Single reference for what's built, what's left, per-phase notes, go-live checklist |
| [`docs/EASY_MODE.md`](docs/EASY_MODE.md) | The beginner-friendly Easy Mode panel — what it is, why it exists, how it works |
| **`docs/phases/`** — per-phase implementation deep dives (build notes + verification steps) | |
| [`docs/phases/phase1-summary.md`](docs/phases/phase1-summary.md) | Data pipeline: TimescaleDB schema, Polygon/EDGAR/FRED ingestion, Celery scheduling |
| [`docs/phases/phase2-summary.md`](docs/phases/phase2-summary.md) | Analysis engine: indicators, scoring, sentiment, the data-serving API, auth |
| [`docs/phases/phase3-summary.md`](docs/phases/phase3-summary.md) | AI layer: Claude-powered briefs, trade setups, chat |
| [`docs/phases/phase4-summary.md`](docs/phases/phase4-summary.md) | Backtesting engine: strategies, walk-forward validation, approval checklist |
| [`docs/phases/phase5-summary.md`](docs/phases/phase5-summary.md) | Execution: Alpaca integration, RiskGate, circuit breakers |
| [`docs/phases/phase6-summary.md`](docs/phases/phase6-summary.md) | Dashboard: the React SPA, all 9 modules |
| [`docs/phases/phase7-summary.md`](docs/phases/phase7-summary.md) | Risk management: VaR/CVaR, stress testing, live monitor |
| [`docs/phases/phase8-summary.md`](docs/phases/phase8-summary.md) | Trade journal: FIFO accounting, P&L analytics, wash-sale/tax handling |
| **`docs/deployment/`** — how to run it | |
| [`docs/deployment/DEPLOY_LOCALHOST.md`](docs/deployment/DEPLOY_LOCALHOST.md) | Step-by-step local development setup |
| [`docs/deployment/DEPLOY_DIGITALOCEAN.md`](docs/deployment/DEPLOY_DIGITALOCEAN.md) | Step-by-step production deployment |
| [`docs/deployment/TESTING_STEPS.md`](docs/deployment/TESTING_STEPS.md) | Step-by-step testing guide |
| `docs/superpowers/` | Internal AI-agent planning artifacts from each phase's build — implementation history, not platform documentation; skip unless curious |
