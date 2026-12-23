# Phase 2 Summary: Analysis Engine, Sentiment Pipeline & Data API

## Overview

Phase 2 builds the intelligence layer on top of Phase 1's data foundation. The goal was to deliver:
- A fully operational analysis engine (technical indicators, fundamental scoring, composite scoring, market regime detection)
- A sentiment and alternative data pipeline (news, options flow, social)
- A complete data-serving API layer (OHLCV queries, screener, universe, macro, WebSocket)
- Authentication and infrastructure hardening (JWT auth, rate limiting, dead-letter queue, alerting)

**Timeline:** Completed across ~10 commits on `master` branch, building directly on Phase 1's `phase1-data-pipeline` merge.

---

## What Was Built

### A. Deferred Phase 1 Items (Completed)

All three previously-deferred items are now complete:

| Item | File | Resolution |
|------|------|------------|
| Form 4 XML parsing | `ingest/edgar.py` | `parse_form4_xml()` + `enrich_form4_transactions()` fetch and parse individual filing XML |
| Alpha Vantage CSV fallback | `ingest/edgar.py` | `_call_earnings_api()` requests `datatype=csv` explicitly; parses with `csv.DictReader` |
| `/health/data` wiring | `app/api/health.py` | Real DB row counts, live Redis quote check, and 10-min candle gap detection |

---

### B. Analysis Engine

All five modules live in `backend/analysis/`.

#### Multi-Timeframe Aggregation (`aggregation.py`)
- `aggregate_bars(df, target_tf)` — pandas `resample()` on 5m OHLCV to 1h or 1d (OHLC first/max/min/last, volume sum)
- `derive_and_persist(symbol, df, target_tf, session)` — aggregates and upserts to `ohlcv` with `on_conflict_do_nothing`
- Supports `"1h"` and `"1d"` target timeframes

#### Technical Indicators (`indicators.py`)
Pure-NumPy/pandas implementations (no `pandas-ta` or `TA-Lib` dependency):

| Indicator | Formula | Column Name |
|-----------|---------|-------------|
| RSI (14) | Wilder EWM smoothing | `RSI_14` |
| MACD (12/26/9) | Fast/slow EMA difference + signal EWM | `MACD_12_26_9`, `MACDh_12_26_9`, `MACDs_12_26_9` |
| Bollinger Bands (20, 2σ) | 20-period SMA ± 2×stddev, %B | `BBL/BBM/BBU/BBP_20_2.0` |
| ATR (14) | True range EWM | `ATRr_14` |
| EMA (9, 21) | Exponential moving average | `EMA_9`, `EMA_21` |
| SMA (50, 200) | Simple moving average | `SMA_50`, `SMA_200` |

`technical_score(snapshot)` converts the latest bar's indicators to a 0–100 bull/bear signal:
- RSI weight: 30%, MACD histogram: 20%, EMA9/21 cross: 20%, SMA50/200 cross: 15%, BB%B: 15%
- Missing indicators are excluded and weights redistributed

#### Fundamental Scoring (`fundamental_score.py`)
`score_fundamentals(record)` normalises 6 financial metrics to 0–100:

| Metric | Range | Weight |
|--------|-------|--------|
| EPS beat % | -10% → +15% | 25% |
| Gross margin | 0% → 80% | 20% |
| Operating margin | -5% → 35% | 20% |
| P/E ratio | 40 → 10 (lower = better) | 15% |
| EV/EBITDA | 30 → 5 (lower = better) | 10% |
| Debt/equity | 3.0 → 0.0 (lower = better) | 10% |

#### Market Regime Detector (`regime.py`)
`classify_regime(spy_closes, vix)` — priority-ordered rules:
1. VIX > 30 → `HIGH_VOLATILITY`
2. Fewer than 200 closes → `RANGE_BOUND`
3. Price > SMA50 > SMA200 → `TRENDING_BULL`
4. Price < SMA50 < SMA200 → `TRENDING_BEAR`
5. Otherwise → `RANGE_BOUND`

`refresh_regime(session, redis)` — reads SPY 1d closes from DB and VIXCLS from Redis, caches result at `market:regime` with 1-hour TTL.

#### Composite Bull/Bear Score (`composite_score.py`)
`compute_composite_score(technical, fundamental, sentiment, regime)`:
- Weights: technical 40%, fundamental 30%, sentiment 30%
- Sentiment defaults to 50.0 (neutral) when absent
- Regime multiplier adjusts deviation from 50:

| Regime | Multiplier | Effect |
|--------|-----------|--------|
| `TRENDING_BULL` | 1.00 | No adjustment |
| `RANGE_BOUND` | 0.85 | Pull 15% toward neutral |
| `HIGH_VOLATILITY` | 0.75 | Pull 25% toward neutral |
| `TRENDING_BEAR` | 0.70 | Pull 30% toward neutral |

---

### C. Sentiment & Alternative Data Pipeline

#### News Sentiment (`ingest/news_sentiment.py`)
- `fetch_news_sentiment(symbol)` — Polygon `/v2/reference/news` endpoint, up to 50 headlines
- `_score_headline(title)` — financial keyword lexicon (40 bullish + 40 bearish terms), returns score in [-1, 1]
- `aggregate_symbol_sentiment(articles)` — recency-weighted average: most recent article weight=1.0, each older decays by ×0.85, output 0-100
- `ingest_news_sentiment(symbol, session)` — normalises scores to [0,1] and upserts into `sentiment` table with `source='polygon_news'`

#### Options Flow Detector (`ingest/options_flow.py`)
- `fetch_options_trades(symbol, trade_date)` — Polygon `/v3/trades/options`
- `detect_sweeps(trades)` — flags trades where: size ≥ 500 contracts OR size ≥ 10× open interest
- Sweep scoring: call sweep = 1.0 (bullish), put sweep = 0.0 (bearish), unknown = 0.5
- Persists to `sentiment` table with `source='options_flow'`

#### Social Sentiment (`ingest/social_sentiment.py`)
- `fetch_stocktwits(symbol)` — StockTwits public API (no auth required)
- Respects StockTwits' native Bullish/Bearish labels; falls back to lexicon scoring when label absent
- `ingest_social_sentiment(symbol, session)` — aggregates all messages to single score, upserts to `sentiment` with `source='stocktwits'`

---

### D. Options Chain Ingest (`ingest/options_chain.py`)
- `fetch_options_snapshot(symbol)` — Polygon `/v3/snapshot/options/{symbol}` with automatic pagination (cursor-based), up to 2000 contracts
- `_parse_contract(underlying, contract, snapshot_time)` — extracts strike, expiration, call/put, bid/ask, greeks (Δ, Γ, Θ, Vega), IV, OI, volume
- `ingest_options_chain(symbol, session)` — upserts into `options_chain` table

---

### E. Data API Layer

**File:** `backend/app/api/data.py` — all endpoints require JWT Bearer authentication

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/data/ohlcv` | GET | OHLCV candles with `?symbol=`, `?timeframe=`, `?from=`, `?to=`, `?limit=` |
| `/data/universe` | GET | Point-in-time tradeable universe with `?as_of=` |
| `/data/screener` | GET | Top symbols by composite score from Redis cache with `?min_score=`, `?max_score=`, `?regime=`, `?limit=` |
| `/data/macro` | GET | FRED macro series from fundamentals table with `?series=`, `?from=`, `?to=` |
| `/data/fundamentals/{symbol}` | GET | Per-symbol earnings and financial ratios |

**File:** `backend/app/api/ws.py`

| Endpoint | Protocol | Description |
|----------|----------|-------------|
| `/ws/quotes` | WebSocket | Live Redis quote stream; clients subscribe with `{"subscribe": ["AAPL", "TSLA"]}`; pushes every 1 second |

---

### F. Authentication

**Files:** `app/models/user.py`, `app/core/auth.py`, `app/api/auth.py`, `alembic/versions/a1b2c3d4e5f6_add_users_table.py`

| Component | Details |
|-----------|---------|
| `User` model | `id`, `email` (unique index), `hashed_password`, `is_active`, `created_at` |
| Password hashing | bcrypt via `passlib` |
| JWT | HS256, 24-hour expiry, `python-jose` |
| `POST /auth/register` | Creates user with bcrypt-hashed password |
| `POST /auth/login` | OAuth2 password flow, returns `access_token` |
| `get_current_user` | FastAPI `Depends()` used on all `/data/*` routes |

Migration `a1b2c3d4e5f6` creates the `users` table and `ix_users_email` unique index, chained after Phase 1's `ec1851ab291b`.

---

### G. Infrastructure & Reliability

#### Rate Limiter (`app/core/rate_limiter.py`)
- Redis counter with 61-second sliding window TTL
- `check_rate_limit(provider, max_per_minute)` — returns True if capacity remains
- `record_api_call(provider)` — increments counter; sets TTL on first call
- Used at ingest call sites to guard Polygon free-tier (5/min) limits

#### Dead-Letter Queue
- Task failures push a JSON record to Redis list `celery:dlq` (capped at 500 entries)
- Entry contains: task name, error message, args/kwargs, Unix timestamp
- `_push_dlq()` and `_on_failure()` helpers in `app/tasks/ingest_tasks.py`

#### Candle Gap Detection (`detect_candle_gaps` task)
- Runs every 15 minutes during market hours (9:30–16:00 ET, Mon–Fri)
- Queries symbols where most recent 5m bar is > 30 minutes old
- Sends alert per gap and logs to Redis list `candle_gap_alerts`

#### Alerting (`app/core/alerting.py`)
- `send_alert(message, level)` — logs warning and POSTs to `ALERT_WEBHOOK_URL` (Slack-compatible JSON payload)
- `ALERT_WEBHOOK_URL` configured in `.env`; silently degrades to log-only if unset
- Called by: task failure handler, candle gap detection

#### Nightly Score Refresh (`nightly_score_refresh` task)
- Runs 9 PM ET weekdays (after market regime update)
- Computes `compute_composite_score()` for every symbol with 30-day OHLCV history
- Caches result at `score:{symbol}` in Redis with 26-hour TTL
- Feeds the `/data/screener` endpoint

---

### H. Updated Celery Beat Schedule

| Task | Schedule | Purpose |
|------|----------|---------|
| `nightly_universe_sync` | 23:00 ET daily | Symbol sync from Polygon |
| `scheduled_ohlcv_ingest` | */5 min, 9–16 ET weekdays | Live 5m candle ingest |
| `morning_historical_backfill` | 06:00 ET weekdays | Prior day 1d OHLCV |
| `nightly_macro_refresh` | 20:30 ET weekdays | VIXCLS → Redis |
| `hourly_regime_refresh` | :00 every hour | SPY regime → Redis |
| `nightly_options_chain` *(new)* | 17:30 ET weekdays | Options snapshots for top 100 symbols |
| `hourly_news_sentiment` *(new)* | :15 every hour | Polygon news score for top 200 symbols |
| `detect_candle_gaps` *(new)* | */15 min market hours | Gap alert + DLQ push |
| `nightly_score_refresh` *(new)* | 21:00 ET weekdays | Composite score cache for all symbols |

---

## Test Suite

**111 passing, 5 skipped** (the 5 skipped tests require live TimescaleDB or Redis; they skip cleanly via `conftest.py` fixtures locally and pass fully in CI with Docker services).

| New test file | What it covers |
|---------------|---------------|
| `test_news_sentiment.py` | Lexicon scorer, recency weighting, Polygon news response parsing |
| `test_options_flow.py` | Sweep detection thresholds, call/put scoring, empty input |
| `test_options_chain.py` | Contract parsing, missing field handling |
| `test_auth.py` | Password hashing, JWT encode/decode, invalid token rejection |
| `test_rate_limiter.py` | Redis counter increment, TTL on first call, cap check |
| `test_data_api.py` | Endpoint shape/validation, auth bypass in test context |
| `test_social_sentiment.py` | StockTwits label mapping, lexicon fallback |
| `test_aggregation.py` | 5m→1h/1d resample (Phase 2a) |
| `test_composite_score.py` | Weighted scoring, regime multipliers (Phase 2a) |
| `test_fundamental_score.py` | Metric normalisation ranges (Phase 2a) |
| `test_regime.py` | VIX threshold, SMA cross rules (Phase 2a) |
| `test_indicators.py` | RSI, MACD, BB, ATR warmup (Phase 2a) |

---

## Quick Reference: New File Map

```
backend/
├── analysis/
│   ├── aggregation.py          ← 5m → 1h/1d resample + DB upsert
│   ├── indicators.py           ← RSI/MACD/BB/ATR/EMA/SMA + technical_score()
│   ├── fundamental_score.py    ← EPS/margin/P/E/EV-EBITDA normalised to 0-100
│   ├── regime.py               ← SPY+VIX → TRENDING_BULL/BEAR/RANGE_BOUND/HIGH_VOLATILITY
│   └── composite_score.py      ← tech 40% + fund 30% + sentiment 30%, regime-adjusted
├── ingest/
│   ├── news_sentiment.py       ← Polygon news + keyword lexicon + recency weighting
│   ├── options_flow.py         ← Unusual sweep detector (size ≥500 or 10×OI)
│   ├── options_chain.py        ← Polygon snapshot → options_chain table (paginated)
│   └── social_sentiment.py     ← StockTwits public API + label/lexicon scoring
├── app/
│   ├── api/
│   │   ├── auth.py             ← POST /auth/register + /auth/login (OAuth2)
│   │   ├── data.py             ← GET /data/ohlcv, /universe, /screener, /macro, /fundamentals
│   │   └── ws.py               ← WebSocket /ws/quotes (Redis quote fan-out)
│   ├── core/
│   │   ├── auth.py             ← bcrypt + JWT encode/decode + get_current_user dep
│   │   ├── rate_limiter.py     ← Redis sliding-window API call counter
│   │   └── alerting.py         ← Slack-compatible webhook + log fallback
│   ├── models/
│   │   └── user.py             ← User(id, email, hashed_password, is_active, created_at)
│   ├── tasks/
│   │   └── ingest_tasks.py     ← +4 new tasks: options chain, news sentiment, gap detect, score refresh
│   ├── main.py                 ← now includes auth + data + ws routers
│   └── worker.py               ← +4 new beat entries
└── alembic/versions/
    └── a1b2c3d4e5f6_add_users_table.py  ← users table + unique email index
```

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
cd backend && python -m pytest tests/ -q --tb=short
# Expected: 111 passed, 5 skipped
# Skips need live TimescaleDB/Redis (Docker) and pass fully in CI — see the New test
# file table above for what's new in Phase 2; the full suite also re-runs every
# Phase 1 test file.
```

### 2. Verify the Alembic migration chain

```bash
cd backend
alembic history
# a1b2c3d4e5f6 -> (head), add_users_table
# ec1851ab291b -> a1b2c3d4e5f6, initial_schema
alembic upgrade head

# Confirm the users table landed:
psql postgresql://trader:123456@localhost:5433/trading -c "\d users"
# Expected columns: id, email, hashed_password, is_active, created_at — unique index on email
```

### 3. Start the server and verify auth

```bash
cd backend && uvicorn app.main:app --port 8000 --reload
```
```bash
curl http://localhost:8000/ | python3 -m json.tool
# {"message": "Trading Platform API", "docs": "/docs", "version": "2.0.0"}
# http://localhost:8000/docs should show four tag groups: health, auth, data, websocket

# Register + log in
curl -s -X POST http://localhost:8000/auth/register \
  -H "Content-Type: application/json" -d '{"email":"team@example.com","password":"secret123"}'
TOKEN=$(curl -s -X POST http://localhost:8000/auth/login \
  -d "username=team@example.com&password=secret123" \
  | python3 -c "import sys,json; print(json.load(sys.stdin)['access_token'])")

# Unauthenticated requests must be rejected
curl -s http://localhost:8000/data/universe
# {"detail":"Not authenticated"}  (401)
```

### 4. Verify data API endpoints

All commands require `$TOKEN` from step 3.

```bash
curl -s -H "Authorization: Bearer $TOKEN" \
  "http://localhost:8000/data/ohlcv?symbol=AAPL&timeframe=1d&limit=5" | python3 -m json.tool
# {"symbol": "AAPL", "timeframe": "1d", "count": 0, "candles": []}   (count 0 until OHLCV is ingested)

curl -s -H "Authorization: Bearer $TOKEN" "http://localhost:8000/data/universe" | python3 -m json.tool
# {"as_of": "...", "count": 0, "symbols": []}

curl -s -H "Authorization: Bearer $TOKEN" \
  "http://localhost:8000/data/screener?min_score=60&limit=10" | python3 -m json.tool
# {"regime": "RANGE_BOUND", "count": 0, "results": []}   (empty until nightly_score_refresh runs)

curl -s -H "Authorization: Bearer $TOKEN" "http://localhost:8000/data/macro?series=DGS10" | python3 -m json.tool
# {"series": "DGS10", "count": 0, "observations": []}

curl -s -H "Authorization: Bearer $TOKEN" "http://localhost:8000/data/fundamentals/AAPL" | python3 -m json.tool
# {"symbol": "AAPL", "count": 0, "records": []}

# Invalid params are rejected (400)
curl -s -H "Authorization: Bearer $TOKEN" "http://localhost:8000/data/ohlcv?symbol=AAPL&timeframe=WRONG"
curl -s -H "Authorization: Bearer $TOKEN" "http://localhost:8000/data/screener?regime=INVALID"
```

### 5. Verify analysis modules end-to-end

```bash
cd backend
python3 -c "
import pandas as pd, numpy as np
from analysis.indicators import compute_indicators, latest_indicator_snapshot, technical_score
from analysis.fundamental_score import score_fundamentals
from analysis.composite_score import compute_composite_score
from analysis.regime import classify_regime

np.random.seed(42)
closes = pd.Series(np.cumprod(1 + np.random.normal(0.001, 0.01, 250)) * 100)
df = pd.DataFrame({'open': closes, 'high': closes*1.01, 'low': closes*0.99, 'close': closes, 'volume': 1e6})
df = compute_indicators(df)
snap = latest_indicator_snapshot(df)
tech = technical_score(snap)
fund = score_fundamentals({'eps_beat_pct': 0.05, 'gross_margin': 0.40, 'pe_ratio': 20})
regime = classify_regime(list(closes), vix=18.0)
score = compute_composite_score(tech, fund, regime=regime)
print(f'Tech={tech:.1f} Fund={fund:.1f} Regime={regime} Composite={score:.1f}')
assert 0 <= tech <= 100 and 0 <= fund <= 100 and 0 <= score <= 100
print('All analysis modules OK')
"
```

### 6. Verify the Celery beat schedule

```bash
cd backend
python3 -c "
from app.worker import celery_app
schedule = celery_app.conf.beat_schedule
required = [
    'nightly-universe-sync', 'ohlcv-5min-ingest', 'morning-backfill',
    'nightly-macro-refresh', 'hourly-regime-refresh',
    'nightly-options-chain', 'hourly-news-sentiment',
    'candle-gap-detection', 'nightly-score-refresh',
]
missing = [t for t in required if t not in schedule]
assert not missing, f'Missing tasks: {missing}'
print('All 9 beat tasks registered OK')
"
```

### 7. Verify the rate limiter

```bash
cd backend
python3 -c "
from unittest.mock import MagicMock, patch
mock_redis = MagicMock()
mock_redis.get.return_value = b'3'
with patch('app.core.rate_limiter.redis_client', mock_redis):
    from app.core.rate_limiter import check_rate_limit
    assert check_rate_limit('polygon', max_per_minute=5) is True
mock_redis.get.return_value = b'5'
with patch('app.core.rate_limiter.redis_client', mock_redis):
    assert check_rate_limit('polygon', max_per_minute=5) is False
print('Rate limiter OK')
"
```

### 8. Verify the dead-letter queue

```bash
# After a task failure (real or triggered intentionally):
redis-cli lrange celery:dlq 0 4              # each entry: {"task": "...", "error": "...", "ts": ...}
redis-cli lrange candle_gap_alerts 0 4
```

### 9. Verify WebSocket connectivity

```bash
npm install -g wscat   # once
wscat -c ws://localhost:8000/ws/quotes
# After connecting, send: {"subscribe": ["AAPL", "TSLA"]}
# Server pushes {"quotes": {"AAPL": {...}, "TSLA": {...}}} every second (if quotes exist in Redis)
```

### 10. Run with real API keys

Fill in `POLYGON_API_KEY`, `FRED_API_KEY`, `ALPHA_VANTAGE_API_KEY`, `JWT_SECRET` (and optionally `ALERT_WEBHOOK_URL`) in `backend/.env`, then:

```bash
cd backend
python3 -c "
from app.tasks.ingest_tasks import nightly_score_refresh
nightly_score_refresh()
"
redis-cli keys 'score:*' | head -10
redis-cli get score:AAPL

python3 -c "
import asyncio
from app.core.database import AsyncSessionLocal
from ingest.news_sentiment import ingest_news_sentiment
async def run():
    async with AsyncSessionLocal() as session:
        n = await ingest_news_sentiment('AAPL', session)
        print(f'Inserted {n} rows')
asyncio.run(run())
"
```

---

## Known Gaps for Phase 3

| Gap | Impact | Notes |
|-----|--------|-------|
| `/data/macro` uses `eps` column for value storage | Macro series stored in `fundamentals.eps` — semantically incorrect | Phase 3 should add a dedicated `macro_series` table |
| Social sentiment (StockTwits) has no scheduling | Only runs on-demand; no beat task | Add `hourly_social_sentiment` beat entry once rate limits are understood |
| Options flow has no beat task | Unusual sweeps not ingested automatically | Add a task after determining Polygon options tier access |
| Screener requires nightly score pre-computation | Empty screener results until `nightly_score_refresh` runs | Add an on-demand score computation path for fresh symbols |
| Auth has no refresh token | 24-hour token only; no silent renewal | Add `POST /auth/refresh` with sliding refresh tokens |
| No pagination on `/data/ohlcv` | Returns up to 5000 rows; no cursor | Add `cursor`-based pagination for large date ranges |
| No rate limiting on API endpoints | Authenticated clients can DDoS the DB | Add Redis-based per-user rate limits with `slowapi` |
| Social sentiment Reddit scraping not implemented | Reddit r/WSB signal absent | Requires PRAW library + Reddit API credentials |
