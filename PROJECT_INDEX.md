# Project Index: trading-desk

Generated: 2026-09-19

## 📁 Project Structure

```
trading-desk/
├── backend/                # Python 3.11, FastAPI, async SQLAlchemy 2, Celery
│   ├── app/
│   │   ├── main.py         # FastAPI app factory, router mounts, CORS
│   │   ├── worker.py       # Celery app + beat schedule (ET timezone)
│   │   ├── api/             # 10 routers: auth, data, ws, ai, backtest, execution, risk, analytics, system_settings, health
│   │   ├── core/            # config, database, auth, encryption, rate_limiter, redis_client, watchlist_priority
│   │   ├── models/          # SQLAlchemy ORM: user, trade, order, market, watchlist, alert, chat, universe, system_setting
│   │   ├── schemas/          # Pydantic request/response schemas
│   │   ├── services/        # watch_alerts
│   │   └── tasks/            # Celery tasks: ingest, ai, execution, risk, journal, backtest, failure_handling
│   ├── ingest/               # Market data ingestion: alpaca (rest+ws), polygon (rest+ws+keys), alpha_vantage, fmp, fred, edgar, sentiment, fundamentals, options
│   ├── analysis/             # Scoring engine: composite_score, fundamental_score, indicators, mtf, regime, scanner, valuation
│   ├── execution/            # Order execution: broker, executor, circuit_breaker, risk_gate, sizing, validation, reconcile
│   ├── risk/                 # metrics, monitor, stress testing
│   ├── ai/                   # Claude client, context builder, prompts
│   ├── backtest/             # engine, strategies, walkforward, montecarlo, optimize, slippage, approval
│   ├── journal/              # Trade journal: builder, analytics, wash_sale
│   ├── alembic/               # 28 DB migrations
│   └── tests/                 # 78 test files
├── frontend/                # React 18 + TypeScript + Vite + Zustand + Tailwind
│   └── src/
│       ├── pages/            # 14 pages: Overview, Trade, Watchlist, Scanner, Portfolio, Backtester, Journal, Automation, Chat, EasyMode, StockDetail, Settings, Glossary, Login
│       ├── components/       # UI components
│       ├── stores/            # Zustand: auth, ui, watchlist, dataFreshness
│       ├── api/                # client.ts (HTTP client), types.ts
│       ├── hooks/, lib/, theme/, i18n/, content/
│       └── __tests__/         # 21 test files (+ 1 e2e in frontend/e2e/)
├── docs/
│   ├── START_HERE.md          # Guided reading order for new devs
│   ├── PLATFORM_STATUS.md     # Current status / known gaps (verify against git log before trusting TODOs)
│   ├── WallStreet_Trading_Platform_Plan.md  # Original 8-phase build plan
│   ├── phases/                # phase1-summary.md .. phase8-summary.md
│   ├── deployment/
│   └── superpowers/           # implementation plans
├── infra/                     # docker-compose.yml, docker-compose.prod.yml
└── scripts/                   # dev-backend.sh, dev-frontend.sh, start-dev.sh
```

## 🚀 Entry Points

- **API server**: `backend/app/main.py` — FastAPI app factory, CORS, router mounts, admin user seeding, production-registration guard
- **Background worker**: `backend/app/worker.py` — Celery app (`trading_platform`), ET-timezone beat schedule, daily-rotating file logs (worker.log/beat.log)
- **Frontend**: `frontend/src/main.tsx` → `frontend/src/App.tsx` — React app root, routes defined in `frontend/src/nav.ts`
- **Dev scripts**: `scripts/dev-backend.sh`, `scripts/dev-frontend.sh`, `scripts/start-dev.sh`
- **Tests (backend)**: `backend/tests/` (78 files) — run via pytest
- **Tests (frontend)**: `frontend/src/__tests__/` (21 files, vitest) + `frontend/e2e/` (playwright)

## 📦 Core Modules

### Module: app.api
- Path: `backend/app/api/`
- Routers: auth, data, ws (websocket), ai, backtest, execution, risk, analytics, system_settings, health
- Purpose: HTTP/WebSocket surface for the FastAPI app; each router mounted in `main.py`

### Module: app.core
- Path: `backend/app/core/`
- Exports: `settings` (config.py), `sync_engine`/`async` DB session (database.py), auth helpers, encryption, rate_limiter, redis_client, watchlist_priority
- Purpose: cross-cutting infrastructure shared by API and tasks

### Module: ingest
- Path: `backend/ingest/`
- Exports: alpaca_rest, alpaca_websocket, polygon_rest, polygon_keys (2-key round-robin), alpha_vantage_keys/sentiment, fmp_macro/fmp_ratios, fred, edgar, fundamentals, news_sentiment, marketaux_sentiment, social_sentiment, options_chain, options_flow, ticker_aliases, sectors, universe, ohlcv_store
- Purpose: pulls and normalizes market/fundamental/news data from external providers into TimescaleDB

### Module: analysis
- Path: `backend/analysis/`
- Exports: score_engine, composite_score, fundamental_score, indicators, mtf (multi-timeframe), regime, scanner, valuation, aggregation
- Purpose: technical/fundamental/sentiment scoring pipeline that feeds the scanner and AI context

### Module: execution
- Path: `backend/execution/`
- Exports: broker (Alpaca wrapper, `broker_enabled`), executor, circuit_breaker, risk_gate, sizing, validation, reconcile
- Purpose: order placement/validation/sizing with risk gating and a circuit breaker for paper/live trading via Alpaca

### Module: ai
- Path: `backend/ai/`
- Exports: claude_client, context (builds trade context for prompts), prompts
- Purpose: Claude-powered trade analysis/chat backing `app/api/ai.py`

### Module: backtest
- Path: `backend/backtest/`
- Exports: engine, strategies, walkforward, montecarlo, optimize, slippage, approval, metrics, data
- Purpose: strategy backtesting with walk-forward and Monte Carlo analysis

### Module: risk
- Path: `backend/risk/`
- Exports: metrics, monitor, stress
- Purpose: portfolio risk metrics, live monitoring, stress testing

### Module: journal
- Path: `backend/journal/`
- Exports: builder, analytics, wash_sale
- Purpose: trade journal construction and wash-sale-aware analytics

### Module: app.tasks
- Path: `backend/app/tasks/`
- Exports: ingest_tasks, ai_tasks, execution_tasks, auto_trade_tasks, risk_tasks, journal_tasks, backtest_tasks, failure_handling
- Purpose: Celery task definitions scheduled by `worker.py`'s beat schedule

### Module: frontend/src
- Path: `frontend/src/`
- Exports: 14 route pages, Zustand stores (auth, ui, watchlist, dataFreshness), typed API client (`api/client.ts`, `api/types.ts`)
- Purpose: React dashboard for monitoring/trading/backtesting/journaling

## 🔧 Configuration

- `backend/app/core/config.py`: Pydantic-settings app config (env-driven, ~34 settings)
- `backend/.env` / `.env.example`: environment variables (API keys, DB, Redis, feature flags)
- `backend/pyproject.toml`, `backend/requirements.txt`: Python deps
- `backend/alembic.ini` + `backend/alembic/versions/` (28 migrations): DB schema migrations
- `frontend/package.json`: npm scripts (`dev`, `build`, `preview`, `test`) and deps
- `infra/docker-compose.yml`, `infra/docker-compose.prod.yml`: container orchestration
- `.github/`: CI workflows

## 📚 Documentation

- `docs/START_HERE.md`: guided reading order for a new developer
- `docs/PLATFORM_STATUS.md`: current status/known gaps — verify against git log before trusting TODOs (stale entries are common)
- `docs/WallStreet_Trading_Platform_Plan.md`: original 8-phase build plan
- `docs/phases/phase{1-8}-summary.md`: one summary per build phase
- `docs/deployment/`: deployment notes
- `docs/superpowers/plans/`: implementation plans
- `README.md`: architecture, stack, features, getting started, testing, env vars, scheduled tasks

## 🧪 Test Coverage

- Backend unit/integration tests: 78 files in `backend/tests/`
- Frontend unit tests: 21 files in `frontend/src/__tests__/`
- Frontend e2e: 1 suite in `frontend/e2e/` (Playwright)
- Run backend: `cd backend && pytest`
- Run frontend: `cd frontend && npm test`

## 🔗 Key Dependencies

- **Backend**: fastapi 0.115, sqlalchemy 2.0.35, alembic 1.13.3, celery 5.4.0, redis 5.1.0, anthropic 0.116.0, alpaca-py 0.43.5, pydantic-settings 2.5.2
- **Frontend**: react 18.3.1, react-router-dom 6.26, zustand 4.5.5, recharts 2.13, lightweight-charts 4.2, tailwindcss 3.4, vite 5.4, vitest 2.0

## 📝 Quick Start

1. Copy `.env.example` → `.env` (backend) and fill in API keys (Alpaca, Polygon, Alpha Vantage, FMP, Anthropic)
2. `cd backend && pip install -r requirements.txt && alembic upgrade head`
3. `./scripts/start-dev.sh` (or run `dev-backend.sh` / `dev-frontend.sh` separately) — starts FastAPI, Celery worker/beat, and the Vite dev server
4. Backend tests: `cd backend && pytest` — Frontend tests: `cd frontend && npm test`

---
*Data sources: Alpaca (broker + market data), Polygon (OHLCV + news, 2-key round-robin), Alpha Vantage (fundamentals/sentiment, 25 req/day cap), FMP (macro/ratios), FRED (macro), EDGAR (filings), Claude (AI trade analysis).*
