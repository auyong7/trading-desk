# Phase 1 Summary: Data Pipeline & Market Feed

## Overview

Phase 1 establishes the data foundation for the entire trading platform. The goal was to build a reliable, production-grade pipeline that ingests, stores, and schedules market data from multiple sources — all before any analysis, AI, or trading logic is layered on top. No frontend exists yet; this phase is purely backend infrastructure.

**Timeline:** Completed in ~23 commits on the `phase1-data-pipeline` branch, merged via PR #2.

---

## Technology Stack

| Layer | Choice | Reason |
|-------|--------|--------|
| API Framework | FastAPI 0.115.0 | Async-native, fast, ideal for data APIs |
| Database | TimescaleDB (PostgreSQL 15) | Purpose-built for time-series financial data |
| Cache / Broker | Redis 7 | Sub-millisecond latency for tick data; doubles as Celery broker |
| Task Queue | Celery 5.4.0 + Beat | Scheduled ingestion jobs; simpler than Kafka for solo dev |
| ORM | SQLAlchemy 2.0.35 + Alembic | Type hints, async support, migration management |
| HTTP Client | httpx + tenacity | Async requests with retry/backoff built in |
| WebSocket | websockets library | Polygon.io real-time feed |
| Auth (installed, unused) | python-jose + passlib[bcrypt] | Ready for Phase 6 dashboard |
| CI | GitHub Actions | Spins up TimescaleDB + Redis containers for every push |
| Infra | Docker Compose | 5-service local dev environment |

---

## What Was Built

### 1. Database Schema

One Alembic migration (`ec1851ab291b`) creates 6 tables:

| Table | Type | Purpose |
|-------|------|---------|
| `ohlcv` | TimescaleDB hypertable | Price candles — 1m / 5m / 1h / 1d timeframes |
| `options_chain` | Regular | Options bids/asks/greeks per expiration + strike |
| `fundamentals` | Regular | Earnings, financials, and macro data series |
| `sentiment` | TimescaleDB hypertable | News and social sentiment scores per symbol |
| `universe_events` | Regular | IPO / delist / split / ticker-change event log |
| `ticker_aliases` | Regular | Historical symbol renames (e.g., FB → META) |

Key design decisions:
- `ohlcv` uses `(time, symbol, timeframe)` as a unique constraint — upserts via `on_conflict_do_nothing`
- All timestamps are `TIMESTAMPTZ` (timezone-aware)
- `universe_events` + `ticker_aliases` enable **point-in-time universe reconstruction** — critical for avoiding survivorship bias in backtests

**Files:** `backend/app/models/market.py`, `backend/app/models/universe.py`, `backend/alembic/versions/ec1851ab291b_initial_schema.py`

---

### 2. Data Ingestion Modules

All five modules live in `backend/ingest/`.

#### Polygon REST (`polygon_rest.py`)
- Fetches historical OHLCV bars via `/v2/aggs/ticker/{symbol}/range/...`
- Supports 1m, 5m, 1h, 1d timeframes
- Normalizes millisecond timestamps to `datetime`
- Flags outliers: candles with >20% open→close move
- Upserts into `ohlcv` with conflict handling (no duplicates)
- Retry logic: 3 attempts + exponential backoff via tenacity

#### Polygon WebSocket (`polygon_websocket.py`)
- Connects to `wss://socket.polygon.io/stocks` and subscribes to quote events (`Q.*`)
- Writes latest bid/ask/timestamp to Redis as JSON with 5-minute TTL (`quote:{symbol}`)
- Exponential backoff reconnect: 1s → 2s → 4s → ... capped at 60s
- Handles JSON parse errors and missing symbol fields gracefully

#### Universe Management (`universe.py`)
- `sync_universe(as_of_date)` — compares Polygon active tickers against stored universe; records adds/removes as `UniverseEvent` rows
- `get_tradeable_universe(as_of_date)` — point-in-time query: returns symbols added but not yet removed by that date
- `record_split(symbol, ratio, date)` — logs stock splits
- `record_ticker_change(old, new, date)` — creates both a `TickerAlias` and a `UniverseEvent`

#### SEC EDGAR (`edgar.py`)
- **Earnings calendar:** Fetches 30/60/90-day horizon from Alpha Vantage `EARNINGS_CALENDAR` endpoint; stores in `fundamentals`
- **Form 4 insider transactions:** Searches SEC EFTS full-text index; extracts filing date, symbol, filer name, and filing URL; stores in `fundamentals`
- Known gap: `shares`, `price`, and `transaction_type` fields are not exposed by EFTS — require parsing individual XML filings (deferred)

#### FRED Macro Data (`fred.py`)
- Fetches 8 macro series from the Federal Reserve API:
  - `DFF` — Fed Funds Rate (daily)
  - `DGS2`, `DGS10`, `DGS30` — Treasury yields (2Y, 10Y, 30Y)
  - `CPIAUCSL` — CPI all items
  - `PCEPILFE` — PCE core (Fed's preferred inflation gauge)
  - `UNRATE` — Unemployment rate
  - `VIXCLS` — VIX (fear index)
- Filters out missing-value markers (`.`)
- Stores observations in `fundamentals` table with point-in-time dates

---

### 3. Celery Task Scheduler

**Files:** `backend/app/worker.py`, `backend/app/tasks/ingest_tasks.py`

| Task | Schedule | Action |
|------|----------|--------|
| `nightly_universe_sync` | 23:00 ET daily | Sync active tickers from Polygon |
| `scheduled_ohlcv_ingest` | Every 5min, 9am–4pm ET, weekdays | Pull latest 5m bars for first 500 symbols |
| `morning_historical_backfill` | 06:00 ET weekdays | Backfill yesterday's daily OHLCV for 500 symbols |

- Each task wraps async code in `asyncio.run()` for Celery compatibility
- Symbol limit of 500 respects Polygon API rate quotas
- Errors are logged per-symbol; one failure doesn't abort the batch

---

### 4. FastAPI API Endpoints

**File:** `backend/app/api/health.py`

Only two endpoints exist in Phase 1:

```
GET /health
  → { "status": "ok", "db": "ok", "redis": "ok", "timestamp": "..." }

GET /health/data
  → { "symbols_tracked": 0, "last_ingestion": null, "feed_status": "unknown", "missing_candle_alerts": [] }
```

No data-serving endpoints exist yet. The analysis, AI, backtest, execution, and schemas directories are scaffolded but empty.

---

### 5. Core Infrastructure

**Config** (`backend/app/core/config.py`): pydantic-settings v2; all secrets from `.env`
Required vars: `DATABASE_URL`, `DATABASE_SYNC_URL`, `REDIS_URL`, `POLYGON_API_KEY`, `FRED_API_KEY`, `JWT_SECRET`

**Database** (`backend/app/core/database.py`): async `AsyncSessionLocal` (FastAPI) + sync `SessionLocal` (Celery/Alembic)

**Redis** (`backend/app/core/redis_client.py`): shared connection with response decoding

---

### 6. Docker Compose

**File:** `infra/docker-compose.yml` — 5 services:

| Service | Image | Port |
|---------|-------|------|
| timescaledb | timescale/timescaledb:latest-pg15 | 5433 |
| redis | redis:7-alpine | 6380 |
| backend | local Dockerfile | 8000 |
| celery_worker | local Dockerfile | — |
| celery_beat | local Dockerfile | — |

Persistent volume `tsdb_data` for database storage.

---

### 7. CI/CD Pipeline

**File:** `.github/workflows/ci.yml`

Triggers on every push to `main`/`develop` and every PR to `main`.

Steps:
1. Spin up TimescaleDB + Redis as Docker service containers
2. Install Python 3.11 + requirements
3. Run `alembic upgrade head` (validates migrations)
4. Run `pytest tests/ -x --tb=short -q` (fail-fast)

---

### 8. Test Suite

26 tests passing, 1 skipped (requires live TimescaleDB extension).

| File | What It Tests |
|------|---------------|
| `test_core.py` | Settings load, Redis ping |
| `test_migrations.py` | All 6 tables created, hypertable exists |
| `test_polygon_rest.py` | Bar normalization, outlier detection, upsert |
| `test_polygon_websocket.py` | Redis write, exponential backoff cap |
| `test_universe.py` | Point-in-time queries, splits, ticker aliases |
| `test_worker.py` | 3 Celery tasks registered in beat schedule |
| `test_edgar.py` | Earnings calendar parsing, Form 4 extraction |
| `test_fred.py` | Series fetch, missing-value filtering |
| `test_health.py` | `/health` and `/health/data` response shape |
| `test_ci_smoke.py` | All ingest/app/models modules importable |

Frozen fixtures in `tests/fixtures/` (5 JSON files) — no live API calls hit in CI.

---

## Verification Steps

### Quick start: local environment

```bash
# Start PostgreSQL (adjust path/port to your local install)
/usr/lib/postgresql/17/bin/pg_ctl -D ~/pgdata -l ~/pgdata/logfile -o "-p 5433 -k ~/pgdata" start

# Start Redis
redis-server --daemonize yes

# Activate the venv
cd backend && source .venv/bin/activate
```

### 1. Run the test suite

```bash
cd backend && python -m pytest tests/ -v
# Expected: 26 passed, 1 skipped
# The skip (test_ohlcv_is_hypertable) needs the TimescaleDB extension — Docker only.
```

### 2. Inspect the database schema

```bash
psql postgresql://trader:123456@localhost:5433/trading
```
```sql
\dt
-- Expected: alembic_version, fundamentals, ohlcv, options_chain, sentiment, ticker_aliases, universe_events
\d ohlcv
SELECT * FROM alembic_version;  -- should match the head revision in alembic/versions/
```

### 3. Start the FastAPI server and check health

```bash
cd backend && uvicorn app.main:app --port 8000 --reload
```
```bash
curl http://localhost:8000/health | python3 -m json.tool
# {"status": "ok", "db": "ok", "redis": "ok", "timestamp": "..."}

curl http://localhost:8000/health/data | python3 -m json.tool
# {"symbols_tracked": 0, "last_ingestion": null, "feed_status": "unknown", "missing_candle_alerts": []}
# symbols_tracked is 0 until a universe sync has run with a real Polygon key.
```

Interactive docs: `http://localhost:8000/docs`.

### 4. Verify Redis

```bash
redis-cli ping                # PONG
redis-cli keys "quote:*"      # empty until the WebSocket feed runs with a real Polygon key
```

### 5. Run with real API keys

Fill in `POLYGON_API_KEY`, `FRED_API_KEY`, `ALPHA_VANTAGE_API_KEY` in `backend/.env`, then:

```bash
cd backend
python3 -c "
import asyncio
from ingest.fred import fetch_series
from datetime import date
results = asyncio.run(fetch_series('DGS10', date(2024, 1, 1)))
print(f'Got {len(results)} observations'); print(results[-1])
"
python3 -c "
import asyncio
from ingest.polygon_rest import fetch_ohlcv
from datetime import date
bars = asyncio.run(fetch_ohlcv('AAPL', '1d', date(2024, 1, 1), date(2024, 1, 31)))
print(f'Got {len(bars)} bars for AAPL'); print(bars[0])
"
```

---

## Known Gaps from Phase 1

These items were identified and intentionally deferred:

| Gap | Impact | Notes |
|-----|--------|-------|
| Form 4 XML parsing not done | Insider transaction data is incomplete — missing shares, price, transaction_type | EFTS search finds filings; individual XML parsing needed |
| Alpha Vantage earnings returns CSV, not JSON | Earnings calendar ingestion may fail on live data | Code expects JSON; need CSV fallback parser or API key upgrade |
| `options_chain` table has no ingestion pipeline | Options data stays empty | No Polygon options fetch implemented |
| `sentiment` table has no ingestion pipeline | Sentiment data stays empty | No news/social source wired up |
| `/health/data` returns mostly null/defaults | Not useful for monitoring | Not wired to real DB counts |
| No data-serving API endpoints | Nothing to query the stored data | Only `/health` routes exist |
| No authentication | All endpoints are open | JWT deps installed but no middleware |
| No missing-candle alerting | Data gaps go undetected | Field exists in `/health/data` but never populated |
| TimescaleDB hypertable only active in Docker | Local PostgreSQL silently degrades to a regular table | Not a bug, but needs documentation |
| `uv.lock` not fully populated | Reproducibility risk | `requirements.txt` is authoritative |

---

## Phase 2 Enhancement Opportunities

### A. Complete Deferred Phase 1 Items (High Priority)

1. **Form 4 XML parsing** — Write a parser that fetches the individual filing XML from the `filing_url` already stored, extracts `<transactionShares>`, `<transactionPricePerShare>`, and `<transactionCode>` elements, and back-fills the `fundamentals` table rows.

2. **Alpha Vantage CSV fallback** — Either add a CSV parser for the free-tier earnings endpoint, or replace with a different source (e.g., Polygon's earnings endpoint at `/vX/reference/financials`).

3. **`/health/data` wiring** — Query actual row counts from `ohlcv`, check Redis for a live quote, and detect symbols with candle gaps > 10 minutes during market hours.

---

### B. Analysis Engine (Core Phase 2 Deliverable)

**File target:** `backend/analysis/` (currently empty)

4. **Technical indicators** — Compute RSI, MACD, Bollinger Bands, ATR, and EMA/SMA over stored OHLCV data using `pandas-ta` or `TA-Lib`. Store results or compute on-demand. Cover 1d and 5m timeframes.

5. **Multi-timeframe aggregation** — Derive 1h and 1d bars from 5m OHLCV data in the database, so timeframes stay consistent even when the ingest window is missed.

6. **Fundamental scoring** — Normalize EPS, revenue growth, P/E, and FCF yield into a 0–100 score per symbol per quarter.

7. **Market regime detector** — Classify the current market as `TRENDING_BULL`, `TRENDING_BEAR`, `RANGE_BOUND`, or `HIGH_VOLATILITY` using SPY trend, VIX level, and breadth indicators. One enum value stored in Redis so all downstream systems see the same regime.

8. **Composite Bull/Bear Score (0–100)** — Weighted combination of technical score + fundamental score + sentiment score + macro backdrop, regime-adjusted. This is the single number the dashboard and AI will use to rank symbols.

---

### C. Sentiment & Alternative Data Pipeline

**File target:** `backend/ingest/` (new modules)

9. **News sentiment (FinBERT)** — Fetch headlines from Polygon's news endpoint (`/v2/reference/news`), run FinBERT or a fast classifier, store a per-symbol sentiment score in the `sentiment` table.

10. **Options flow** — Ingest unusual options activity from Polygon's options trades endpoint; detect large call/put sweeps above open interest thresholds; store as `sentiment` rows with source `options_flow`.

11. **Social sentiment** — Scrape or subscribe to Reddit (r/wallstreetbets, r/investing) mentions and StockTwits volume for high-activity symbols.

---

### D. Data API Layer

**File target:** `backend/app/api/` (new route files)

12. **OHLCV query endpoint** — `GET /data/ohlcv?symbol=AAPL&timeframe=1d&from=2024-01-01&to=2024-06-01` — returns candles from TimescaleDB.

13. **Universe endpoint** — `GET /data/universe?as_of=2024-01-15` — returns the point-in-time tradeable universe.

14. **Screener endpoint** — `GET /data/screener?min_score=70&regime=TRENDING_BULL&limit=50` — returns top symbols filtered by composite score and market regime.

15. **Fundamentals / macro endpoint** — `GET /data/macro?series=DGS10&from=2024-01-01` — returns FRED series from the `fundamentals` table.

16. **WebSocket data stream** — Push live Redis quote data to frontend consumers via a FastAPI WebSocket endpoint at `/ws/quotes`.

---

### E. Options Data Ingestion

17. **Options chain ingestion** — Wire up Polygon's options chain endpoint (`/v3/snapshot/options/{symbol}`) to populate the `options_chain` table. Schedule nightly after market close for top 100 symbols by volume.

---

### F. Infrastructure & Reliability

18. **Rate-limit budget tracking** — Polygon free tier: 5 calls/min. Paid tiers: unlimited. Track API call counts in Redis and back off before hitting limits rather than failing.

19. **Backfill gap detection** — On startup (or as a scheduled task), compare `ohlcv` row counts against expected candle counts for each symbol and timeframe. Queue backfill jobs for detected gaps.

20. **Dead-letter queue** — Failed Celery tasks currently log and continue. Route failures to a Redis dead-letter list so they can be retried or inspected.

21. **Alerting** — Send a notification (email / Slack webhook / Telegram) when: WebSocket feed disconnects and stays down > 5 minutes, a symbol's OHLCV gap exceeds 30 minutes, or a scheduled task fails 3 times in a row.

---

### G. Authentication (Prerequisite for Dashboard)

22. **User model + JWT middleware** — Add a `users` table, a `POST /auth/login` endpoint that issues a JWT, and `Depends(get_current_user)` middleware protecting all data routes. The auth deps (python-jose, passlib) are already installed.

---

## Quick Reference: File Map

```
backend/
├── app/
│   ├── api/
│   │   └── health.py          ← only routes in Phase 1
│   ├── core/
│   │   ├── config.py          ← pydantic-settings v2
│   │   ├── database.py        ← async + sync engines
│   │   └── redis_client.py
│   ├── models/
│   │   ├── market.py          ← OHLCV, OptionsChain, Fundamentals, Sentiment
│   │   └── universe.py        ← UniverseEvent, TickerAlias
│   ├── tasks/
│   │   └── ingest_tasks.py    ← 3 Celery beat tasks
│   ├── main.py
│   └── worker.py              ← Celery + Beat schedule
├── ingest/
│   ├── polygon_rest.py        ← historical OHLCV
│   ├── polygon_websocket.py   ← real-time quotes → Redis
│   ├── universe.py            ← symbol sync + point-in-time
│   ├── edgar.py               ← earnings + Form 4
│   └── fred.py                ← 8 macro series
├── analysis/                  ← empty, Phase 2 target
├── ai/                        ← empty, Phase 3 target
├── alembic/versions/
│   └── ec1851ab291b_*.py      ← single migration (all 6 tables)
└── tests/
    ├── fixtures/              ← frozen API responses (5 JSON files)
    └── test_*.py              ← 10 test files, 26 passing
```
