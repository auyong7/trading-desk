# Trading Desk — Phases 1–8 Status Report

**Original audit date:** 2026-07-10 · **Last reconciled with the codebase:** 2026-09-28 · **Master plan:** `docs/WallStreet_Trading_Platform_Plan.md`

All eight phases of the master plan are implemented. This document is the single reference for what was built, what remains, and what to watch out for in each phase. Per-phase deep dives live in [`docs/phases/phaseN-summary.md`](phases/); implementation plans in `docs/superpowers/plans/`.

> The verification counts below are the 2026-07-10 audit snapshot, not a claim about the current working tree. Production deployment and the 60-day paper-trading validation remain operational work; see [`deployment/DEPLOY_DIGITALOCEAN.md`](deployment/DEPLOY_DIGITALOCEAN.md).

## Verification snapshot (this date, live stack)

| Check | Result |
|-------|--------|
| Backend test suite vs live TimescaleDB + Redis | **319 passed, 0 failed** |
| Frontend unit tests (Vitest) | 15 passed |
| Production build (`tsc` + Vite) | clean |
| Playwright E2E vs live stack (login → scanner → backtest → automation → risk → journal) | **19/19 checks** |
| Alembic migrations | at head `d4e5f6a7b8c9` (6-migration chain applies cleanly) |
| Celery worker | loads 5 task modules, **20 beat entries** |
| Every API router live-probed | 200s; AI/broker endpoints return clean 503s without credentials |

**"Cleanly disabled" pattern (platform-wide):** features that need external credentials degrade to explicit 503s / skipped tasks instead of crashing. Currently unset in this environment: `ANTHROPIC_API_KEY` (AI), `ALPACA_API_KEY/SECRET` (broker), `POLYGON_API_KEY` etc. (ingestion), `ALERT_WEBHOOK_URL` (alerts). Set them in `backend/.env` to activate those layers — no code changes needed.

---

## Phase 1 — Data Pipeline & Market Feed (master plan [Section 4](WallStreet_Trading_Platform_Plan.md#4-phase-1--data-pipeline--market-feed))

### Done
- TimescaleDB schema (hypertables for `ohlcv`), SQLAlchemy models, Alembic migration chain
- Ingestion clients: Polygon (candles, universe), Alpha Vantage (fundamentals), FRED (macro), SEC EDGAR (Form 4 filings + XBRL company-facts fundamentals, no API key), FMP (fundamentals ratios/EPS-estimate; also sector-metadata fallback, 2026-09-09 — see below)
- Live quotes stream from Alpaca's IEX WebSocket (`ingest/alpaca_websocket.py`), writing the `quote:{symbol}` Redis contract `/ws/quotes` reads from. There is no second feed. A `feed:heartbeat:alpaca` key plus the `detect_feed_staleness` Celery task alert if that single feed stalls during market hours while someone has a symbol open, and `RiskGate.check_spread` fails closed (blocks) rather than open for market orders with no cached quote.
- Symbol universe sync with `universe_events` (listings/delistings — powers Phase 4's survivorship-bias fix; the latest event decides, so re-listings count; a sync that would delist over 10% is refused with an alert); capped-prefix ingestion selection now orders by staleness (was arbitrary DB order, causing permanent starvation of some symbols)
- Watchlist-priority ingestion: a Redis set, derived from the `watchlist_symbols` table (`app/core/watchlist_priority.py::restore_priority_symbols_from_db`), that reorders all 9 capped-selection tasks so a user's own watchlist symbols get ingested ahead of the broad volume/staleness scan; re-derived on FastAPI startup and after every watchlist mutation (`app/api/data.py`'s `/data/watchlists/*` endpoints) — no separate mirror table or frontend sync call needed since watchlists themselves became the source of truth (2026-09-07)
- On-demand backfill for OHLCV (fires when a symbol has too few rows to be useful, not just zero), fundamentals, and macro series — each cooldown-gated so a bad/delisted symbol isn't refetched every page view; manual `POST /data/ohlcv/refresh` endpoint
- Shared Polygon rate limiter now also covers `news_sentiment`/`options_flow` (previously bypassed it via direct httpx calls) plus tenacity retry with backoff
- Celery + Redis task infrastructure with beat schedules: nightly universe sync, 5-minute OHLCV ingest during market hours, morning historical backfill (now runs daily, not just weekdays), nightly macro/fundamentals refresh, hourly regime refresh
- Alpha Vantage earnings calendar parses the free tier's CSV response (`ingest/edgar.py::_call_earnings_api`, `datatype=csv` + `csv.DictReader`) instead of assuming JSON
- `requirements.txt` pins the direct dependencies; CI and the backend image install from `requirements.lock`, which also pins the transitive ones by hash, 2026-12-22 (`websockets`, `anthropic`, `optuna`, `alpaca-py` were still open-ended ranges — pinned to the versions actually tested, 2026-09-06)

### Todo
- **No options-data entitlement on the current Polygon plan** — both `/v3/trades/options` and `/v3/snapshot/options/{symbol}` 403 permanently; `options_flow_scan` and `nightly_options_chain` each stop on the first 403 rather than looping through the full symbol list every run, but produce nothing until the plan is upgraded
- **On-demand foreground fetches have no reserved Polygon quota, so they lose the race to background ingestion** — the shared 5/min budget is kept essentially always-saturated by the scheduled ingest tasks (13k+ symbol universe with permanent backfill work queued), so `_backfill_missing_ohlcv` triggered by a live page view typically fails (429) or blocks the request. A fresh symbol's history may need 2-3 page reloads a minute apart before it appears. Real fix would reserve a small slice of the per-minute budget for foreground requests instead of one shared pool. **`_backfill_missing_symbol_meta` (company name/sector) is no longer part of this problem** (fixed 2026-09-09): `ingest/sectors.py`'s `fetch_ticker_details()` now tries SEC EDGAR first — free, no API key, ~10 req/sec fair-use limit, so it never touches the Polygon budget — and falls back to FMP (not Polygon) only for the rare symbol SEC has no CIK for (some ADRs/ETFs/foreign private issuers), sharing FMP's 240-calls/day cap with `ingest/fmp_ratios.py`. The SEC ticker→CIK/name map (`company_tickers.json`) is downloaded to `backend/data/company_tickers.json` and refreshed weekly (`weekly_company_tickers_refresh` Celery task, plus a lazy self-refresh in `ingest/fundamentals.py` if that file is missing or stale) rather than fetched per-request. Fixed 2026-09-06: a symbol-meta failure retries in 60s instead of hiding the name for a full hour — still true post-fix, just no longer usually caused by Polygon contention.

### Notes
- TimescaleDB hypertables only activate in Docker; plain PostgreSQL silently degrades to regular tables (works, but no compression/chunking)
- All ingestion tasks skip cleanly when API keys are unset — an empty environment is a valid state
- Docker images must be pulled via `mirror.gcr.io` in this dev environment (Docker Hub CDN blocked); containers `infra-timescaledb-1` / `infra-redis-1` restart with `docker start`
- **Trading-day-cutoff bug, twice:** the 1d OHLCV timeframe's only writer was the 6am ET morning backfill, so prices always lagged ≥1 trading day. First fix attempt (settle-window logic in `_last_completed_trading_day` + an after-close job) was reverted — live testing showed Polygon's EOD-only plan rejects the *current calendar date* outright, not "still settling". The actual bug was simpler: the backfill job was scheduled weekdays-only, so a Saturday's already-available Friday close sat unfetched until Monday. Fixed by running it daily. Lesson: verify the actual API response before attributing a staleness bug to timing/settlement logic.

## Phase 2 — Analysis Engine, Sentiment & Data API ([Section 5](WallStreet_Trading_Platform_Plan.md#5-phase-2--analysis-engine))

### Done
- Technical indicators in pure NumPy (RSI, MACD, Bollinger, EMAs, ATR, OBV…) — **deviation:** no `pandas-ta`/TA-Lib (dependency conflicts), documented
- Composite 0–100 bull/bear score (technical + fundamental + sentiment weights), cached nightly to Redis `score:{symbol}` — and now also computable **on demand**: `analysis/score_engine.py` extracts the same per-symbol logic so `GET /data/screener?symbols=` can backfill any symbol missing from a cold/wiped Redis cache instead of waiting for the next nightly run
- Market regime detection (SPY trend + VIX), cached hourly — consumed by Phases 3, 5, 8
- Sentiment pipeline: Polygon news scoring hourly; options-chain snapshots nightly; Form 4 insider transactions nightly (fixed 2026-09-06 — EFTS search hits carry `{accession}:{filename}`, not a bare accession, and the CIK embedded in the accession number is the filing agent's, not the issuer's; `_parse_form4_hits` now resolves the real issuer CIK via `ingest/fundamentals.py`'s `get_cik()` and builds a direct XML URL instead of a nonexistent manifest endpoint)
- Data API: `/data/ohlcv`, `/data/screener`, `/data/universe`, `/data/macro`, `/data/fundamentals`, `/data/sentiment`, `/ws/quotes` WebSocket
- JWT auth (`/auth/register`, `/auth/login`), rate limiting, dead-letter queue for failed tasks, and config-gated alerting through webhook, SMTP email, and Twilio SMS (`app/core/alerting.py`); the System Status page tests them, and going live needs a test from the last 30 days
- Candle-gap detection: from 13:00 ET, one alert a day naming watchlist symbols whose 5m bars for the last session never arrived
- JWT refresh flow (P2-11): the browser keeps the access token in memory only and gets a new one from the refresh cookie on each page load; access tokens now 8h (not 24h); `POST /auth/refresh` exchanges a valid refresh token for a rotated access+refresh pair (old refresh token revoked via a Redis jti allowlist), `POST /auth/logout` revokes it early; `frontend/src/api/client.ts` refreshes silently on a 401 and retries the request once (de-duped across concurrent 401s), only falling back to a login redirect if the refresh itself fails
- **Social sentiment source swapped from StockTwits to ApeWisdom (2026-09-07)** — `api.stocktwits.com` (and its `api-gw-prd.stocktwits.com` gateway) sit behind a Cloudflare managed JS challenge that returns 403 to any plain HTTP client; the `full-articles` partner endpoint was also tried with issued credentials but returned 401 (account not authorized for that endpoint). `ingest/social_sentiment.py` now pulls Reddit-mention data from `apewisdom.io` (free, unauthenticated) instead: `source='apewisdom'`, hourly beat task unchanged. Caveat — ApeWisdom has no bullish/bearish tag, so score is a heuristic (net upvotes per mention, clamped to [-1, 1]); treat it as an attention signal more than true polarity.
- **Added Alpha Vantage `NEWS_SENTIMENT` as a supplementary, real Bullish/Bearish-tagged source (2026-09-07)** — `ingest/alpha_vantage_sentiment.py`, `source='alpha_vantage_news'`, new `daily-av-news-sentiment` beat task (weekdays, 20:45 ET). Alpha Vantage's `tickers=` filter is AND not OR (confirmed live: `AAPL,XOM` only returned articles mentioning both), so per-symbol coverage needs one call per symbol — expensive against the free tier's 25-requests/day cap, which `ingest/edgar.py`'s daily earnings-calendar refresh also draws from (1 call/weekday). Capped at 20 symbols/day (watchlist-prioritized, via a new `check_daily_limit`/`record_daily_api_call` pair in `app/core/rate_limiter.py`) to leave headroom.
- **Added Marketaux per-entity news sentiment (2026-09-07)** — `ingest/marketaux_sentiment.py`, `source='marketaux_news'`, new `hourly-marketaux-sentiment` beat task (`:30` past every hour). Confirmed live: `symbols=` is OR (unlike Alpha Vantage's AND), so one call covers the whole watchlist at once — `AAPL,XOM,MSFT` returned distinct articles per symbol. Free tier: 100 req/day, capped to 3 articles/page regardless of the `limit` param requested. Caveat — entities only carry a numeric `sentiment_score` (-1..1), no discrete bullish/bearish label (confirmed live), so it's a better-quality numeric signal than apewisdom's upvote heuristic (real NLP on article text vs. Reddit upvote ratio) but not a true tag like alpha_vantage_news. Finnhub's social-sentiment (Reddit/Twitter/StockTwits buzz, closest analog to StockTwits itself) was also researched but not wired — needs a paid plan.

### Todo
- Reddit/X sentiment still never wired independently of the above
- Options chain has no history before Phase 2 deployment (snapshots accumulate forward only)

### Notes
- The composite score is the platform's spine: screener, AI setups, score-driven backtest strategies, and journal enrichment all read the same Redis keys — keep `nightly_score_refresh` healthy (the on-demand path in `score_engine.py` is a fallback for individual cold symbols, not a replacement for the nightly batch job)
- Per-user rate limiting now also covers `/ai/*` routes (see Phase 3) — this doc previously lagged the fix

## Phase 3 — AI Intelligence Layer ([Section 6](WallStreet_Trading_Platform_Plan.md#6-phase-3--ai-intelligence-layer))

### Done
- `ClaudeAnalyst` on the Anthropic SDK: Sonnet (`claude-sonnet-4-6`) for complex analysis, Haiku (`claude-haiku-4-5`) for chat, per-query complexity routing
- Cost/robustness: prompt caching (`cache_control` on the system block), forced tool use for guaranteed-schema trade setups, tenacity retries (3×, exponential) on connection/429/5xx
- Features: pre-market daily brief (6:45 ET), trade-setup generator (on-demand + auto at score >75), earnings playbooks (~48h pre-event), portfolio risk analyzer, interactive chat, Sunday sector-rotation report
- Versioned prompt library (`PROMPT_VERSION`, currently `2026-07-10.2`)
- Clean error mapping: `AuthenticationError` → 503, `APIError` → 502 (regression-tested after a live-verification catch)
- Per-user AI rate limiting: `enforce_ai_rate_limit` dependency on the whole `/ai` router keys off the JWT user (not IP), capped at `AI_RATE_LIMIT_PER_MINUTE` (20/min) via `app/core/rate_limiter.py` — covers `?refresh=true` regenerations too since it gates the route, not the cache path
- Chat conversation persistence (2026-09-06): `chat_messages` table (migration `c4d5e6f7a8b9`); `POST /ai/chat` persists both turns, `GET/DELETE /ai/chat/history` serve/clear them; frontend Chat page hydrates from the server on mount instead of `localStorage`
- Earnings calendar persisted (2026-09-06): `earnings_calendar` table (migration `d5e6f7a8b9c0`) — `refresh_earnings_calendar` (5:30 ET) upserts into it (in addition to its existing Redis blackout-check hash), and `earnings_playbooks` (7:30 ET) now reads that table instead of independently re-fetching the same Alpha Vantage endpoint

### Todo
- Prompt "A/B testing" is version-stamping only — no experiment framework

### Notes
- Everything degrades to 503 without `ANTHROPIC_API_KEY`; beat tasks skip with a log line
- Model IDs are pinned in `ai/claude_client.py` — revisit as new models ship

## Phase 4 — Strategy & Backtesting Engine ([Section 7](WallStreet_Trading_Platform_Plan.md#7-phase-4--strategy--backtesting-engine))

### Done
- **Deviation:** pure pandas/NumPy engine instead of VectorBT (it force-upgrades pinned numpy/pandas) — documented
- No-look-ahead execution: signal on close *t*, fill at open *t+1*; intrabar stop/target checks; gap-through fills at the open
- Liquidity-tiered slippage from 20-day dollar volume (mega 0.1% → micro 3.0%) + commission
- Bias prevention: point-in-time universe (survivorship), `report_date`-filtered fundamentals (look-ahead)
- 8 strategy templates in 3 categories (trend, mean-reversion, score-driven); the 2 event-driven ones are withdrawn for lack of earnings announcement dates; score strategies reuse the canonical Phase 2 scorer
- Walk-forward validation with per-window Optuna optimization, Monte Carlo (1000 shuffled paths), [Section 7.4](WallStreet_Trading_Platform_Plan.md#74-backtesting-standards) approval checklist (9 gates) that Phase 5 consumes
- Full metric set with JSON-safe 999.0 sentinel for undefined ratios (regression-tested `inf` bug)
- Async backtest jobs (P2-15): `POST /backtest/jobs` enqueues the same `_execute_run` pipeline as a Celery task (`run_backtest_job`), polled at `GET /backtest/jobs/{job_id}`; the synchronous `POST /backtest/run` stays for short single-symbol runs
- Composite-score backtests replay real history (P2-16): nightly composite scores persist to a `score_history` table (`alembic/versions/a7b8c9d0e1f2_add_score_history.py`); `backtest/data.py::attach_score_history` joins it in per symbol/day (forward-filled), so score-driven strategies backtest against the actual historical composite, not just the technical component — falls back to the rolling technical score before history began

### Todo
- **Long/flat only** — no short strategies (blocked on a shorting/margin decision, consistent across Phases 4/5/8)
- Options strategy templates — no historical options surface exists yet

### Notes
- The approval checklist is the contract between backtesting and live execution — don't loosen its thresholds without touching `execution/validation.py` expectations
- Engine accepts any bar frequency but the API loads 1d only

## Phase 5 — Automated Execution Engine ([Section 8](WallStreet_Trading_Platform_Plan.md#8-phase-5--automated-execution-engine))

### Done
- Alpaca integration (paper/live via `ALPACA_PAPER` toggle); **IBKR deferred** (plan marks it optional)
- Pipeline: signal → **RiskGate** → sizing → bracket order → audit trail → alert
- RiskGate: **now 11 checks** (10 from [Section 8.4](WallStreet_Trading_Platform_Plan.md#84-risk-controls-non-negotiable) + Phase 8's wash-sale guard). Fail-closed: halt, position size, market hours, liquidity, drawdown, and sector concentration when sector metadata exists. Fail-open with explicit `data_unavailable` notes only where input data is absent: sector metadata for an unmapped symbol, spread (no live quote), beta/correlation (thin history), or earnings blackout (no calendar entry)
- GICS-style sector metadata: `symbol_metadata` is populated from SEC EDGAR with an FMP fallback and is consumed by the RiskGate, risk monitor, journal sector slices, and AI symbol context
- Sizing: fixed-fractional (2% risk, 10% cap) + half-Kelly
- Circuit breakers in Redis: daily loss (-3.5%), drawdown from peak, manual halt — all TTL'd/alerted
- Append-only `audit_events` table: halts, resumes (a typed reason is required), automatic flattens, peak resets, auto-buy and Easy Mode changes, settings (never secret values), going live, logins and account security changes via `app/core/audit.py`; every order state via a trigger on `orders`. No screen for it yet
- `orders` audit-trail table (every status transition synced every 2 minutes in market hours)
- Paper-trading validation checklist ([Section 8.7](WallStreet_Trading_Platform_Plan.md#87-paper-trading-protocol)) as an endpoint; auto-execution of AI setups is **opt-in and paper-only**

### Todo
- Long-only execution; no short orders
- Live position ↔ strategy attribution relies on the `orders.strategy` tag (Phase 8 journal joins on it, but broker positions aren't strategy-mapped in real time)

### Notes
- **Never point this at live capital without walking [Section 8.7](WallStreet_Trading_Platform_Plan.md#87-paper-trading-protocol):** ≥60 paper days, paper metrics within 15% of backtest, then 25% sizing for 30 days
- `check_market_hours` blocks market orders off-hours but allows limit orders — intended
- Order sync (not fills websocket) is the source of truth; a fill can lag up to 2 minutes in the audit trail

## Phase 6 — Dashboard & UI ([Section 9](WallStreet_Trading_Platform_Plan.md#9-phase-6--dashboard--ui))

### Done
- Vite + React 18 + TS + Tailwind + Zustand (persisted) + react-router; 9 modules: Overview, Scanner, Chart (lightweight-charts), Backtester, Portfolio, Automation, Journal, Watchlist, AI chat
- JWT-protected routes with auto-logout on 401; live quotes over `/ws/quotes`
- **Proxy regex fix (important):** both vite dev and nginx proxy `^/(auth|data|ai|backtest|execution|risk|analytics|health)(/|$)` — string prefixes swallowed SPA routes (`/backtester` hit the `/backtest` API); the E2E now guards this
- nginx template with IP-allowlist posture + gzip + SPA fallback; frontend Dockerfile
- **Deviations:** plain Tailwind primitives instead of shadcn/ui; `lightweight-charts` *is* the TradingView integration; voice input (Whisper) deferred
- Branding: renamed "Trading Platform" → "Trading Desk" across the app title/browser tab and docs; favicon actually wired up (`index.html` never linked it before)
- Overview: new watchlist row (same StatCard grid as the index cards); index/watchlist cards show a live 1d change (bid/ask mid vs. yesterday's close, over `/ws/quotes`) as the primary delta with the 20d trend folded into a muted sub-line, falling back to a close-to-close 1d change when no live quote is flowing (market closed, feed down)
- Watchlist and Easy Mode lists fully mirror each other in both directions (add/remove on either cascades to the other); their add-forms and the top-nav quick-jump search all validate a ticker by format **and** an actual price-history existence check, not shape alone
- Easy Mode stock cards: 2-column layout on desktop, all per-tile explainer captions consolidated into one "Remarks" section at the page bottom (was duplicated per card), redundant "Current price" tile dropped, and the % delta badge now tracks the same live price shown next to it (was silently computed from a stale static EOD change)
- Stock Detail: watchlist toggle (mirrors into Easy Mode too) + a manual "Refresh" button wired to `POST /data/ohlcv/refresh`
- Site-wide button pass: every action button unified onto `.btn`/`.btn-primary`/`.btn-danger`/new `.btn-secondary`, each with a matching icon
- Route-level code-splitting (2026-09-06): every page except `Login` is now `React.lazy`-loaded behind a `<Suspense>` boundary in `App.tsx`, so the `manualChunks` split in `vite.config.ts` (already separating `react` and `charts`/`recharts`+`lightweight-charts` into their own files) actually pays off — the 577KB `charts` chunk was previously forced into the initial load anyway because every page was statically imported. Initial JS on first paint dropped from ~290KB (index+react, charts excluded from this count but still eagerly fetched) to a 39KB `index` chunk + the unavoidable 164KB `react` chunk; `charts` now loads only when a chart-using page is visited.
- Watchlist alerts (§9.1 module 2 / P2-13): full stack was already live and this doc hadn't caught up — `watch_alerts` table, `GET/POST/DELETE /data/alerts`, the `evaluate_watch_alerts` beat task (fires through the same webhook `send_alert`), and a "🔔 Alerts" section on the Watchlist page to create/list/delete price/score triggers
- Scanner indicator-level filters (2026-09-06): `GET /data/screener` gains `min_rsi`/`max_rsi`/`macd_signal` (bullish/bearish by MACD histogram sign), backed by a new `indicators:{symbol}` Redis cache written alongside the nightly composite score; Scanner page exposes matching filter inputs and shows the RSI/MACD columns when active
- Token refresh UX (P2-11, see Phase 2): silent renewal on 401 means no forced re-login within a session

### Todo
_None outstanding._

### Notes
- **When adding any new API prefix, update both proxy regexes** (vite.config.ts + nginx.conf) — this has bitten twice; the Phase 8 `/analytics` prefix was chosen specifically to avoid colliding with the SPA's `/journal` route
- Playwright must use the pre-installed Chromium (`executablePath: /opt/pw-browsers/chromium`); Vitest excludes `e2e/**`
- Watchlists (named lists + symbols) are server-side (`watchlists`/`watchlist_symbols` tables, `GET/POST/DELETE /data/watchlists*`) as of 2026-09-07 — previously localStorage-only, which didn't survive a browser data wipe; chat history and journal notes are also server-side (Phase 3 `chat_messages` / Phase 8 `trades.post_mortem`). Ingestion priority (which symbols get fetched first) is derived from `watchlist_symbols` directly, not a separate mirror
- **Overview index cards went through several iterations before landing on ETF proxies:** raw index tickers (`I:DJI`, `I:COMP`, `I:SPX`) were tried for a "real index, not ETF" feel, but S&P Dow Jones Indices licenses `I:DJI`/`I:SPX` more restrictively than Nasdaq's `I:COMP` — both 403 on this Polygon plan. Settled back on QQQ/SPY/VOO ETF proxies, all of which have live data today

## Phase 7 — Risk Management System ([Section 10](WallStreet_Trading_Platform_Plan.md#10-phase-7--risk-management-system))

### Done
- Pure risk math: parametric + historical VaR (95/99), CVaR/Expected Shortfall, portfolio beta, max pairwise correlation, concentration, liquidity tiers, portfolio Greeks (structurally zero until options exist)
- 60-second monitor loop (Celery, market hours): full [Section 10.1](WallStreet_Trading_Platform_Plan.md#101-real-time-risk-metrics) snapshot → Redis, deduplicated threshold alerts, invokes Phase 5 circuit breakers, persists `equity_snapshots` (portfolio + SPY) — which powers both the Phase 6 vs-SPY chart and Phase 8 rolling metrics
- Stress testing: 4 historical scenarios (COVID crash, 2022 rates, 2018 Q4, dot-com) + custom shocks, beta-scaled per position
- AI hedge recommendations endpoint (protective puts, index put spreads, VIX calls) — advisory text only, deliberately not auto-executed
- Dashboard risk widget + portfolio performance chart

### Todo
- Stress model is single-factor (beta vs SPY) — no rate/sector/FX factor model
- Sector coverage is only as complete as `symbol_metadata`; unmapped symbols are explicitly reported as data-unavailable rather than assigned a guessed sector
- Greeks activate only when options positions exist

### Notes
- The equity-snapshot series **starts when the monitor first runs with a configured broker** — rolling metrics and the vs-SPY chart stay sparse until sessions accumulate
- Snapshot cadence is 60s but the loop gates itself to 9:30–16:00 ET weekdays

## Phase 8 — Trade Journaling & Performance Analytics ([Section 11](WallStreet_Trading_Platform_Plan.md#11-phase-8--trade-journaling--performance-analytics))

### Done
- `trades` table + FIFO auto-journal builder over the orders audit trail: partial-close splitting, multi-lot sells, idempotent sync via a unique leg-pair index; enrichment (entry score, regime, cap tier) at journaling time
- Analytics: overall stats, P&L sliced by 8 dimensions (strategy, symbol, cap tier, regime, holding bucket, entry session, weekday, sector), rolling Sharpe/Sortino/Calmar + alpha/beta/IR vs SPY, statistical edge report (n≥5, ≥15-pt win-rate delta or negative expectancy)
- Wash sales ([Section 11.3](WallStreet_Trading_Platform_Plan.md#113-wash-sale-rule-automation)): ±30-day detection (split lots correctly excluded — live-verification catch), year-end tax report, Form 8949 CSV with W-codes, and **RiskGate check #11** blocking repurchases after a loss exit
- AI: per-trade post-mortem (Haiku, persisted on the row), weekly digest Mondays 06:00 ET (Sonnet, Redis-cached + webhook)
- `/analytics` API (10 endpoints) + 2 beat tasks (nightly sync 20:15 ET, digest Monday 06:00 ET; scheduled AI jobs skip non-market days)
- Journal page rebuilt on the new API: stat cards, closed-trades table, dimension slicer, edge report, wash-sale card with tax export, digest card
- Score and setup-id stamped on the order row at submission (P2-17, `execution/executor.py`): `orders.entry_score`/`orders.setup_id` are set from the live composite score / AI setup at the moment the order is placed; `journal/builder.py` reads `trip.entry.entry_score` first and only falls back to recomputing from current data for orders predating this column
- AI setup strike-rate (2026-09-06): `setup_id` now also flows onto `trades.setup_id` at journaling time (migration `b3c4d5e6f7a8`); `GET /analytics/ai-strike-rate` splits closed trades into AI-auto-executed vs. everything else and reports win rate/expectancy/profit factor for both, surfaced as a table on the Journal page
- Wash-sale matching now also catches substantially identical ETFs (2026-09-06): `journal/wash_sale.py`'s `SUBSTANTIALLY_IDENTICAL_GROUPS` covers a few well-known index-tracking families (S&P 500: SPY/VOO/IVV; Nasdaq-100: QQQ/QQQM; total market: VTI/ITOT) — a SPY loss repurchased as VOO within 30 days now flags, not just an exact SPY repurchase

### Todo
- Long-only journal (matches Phases 4/5); commissions hardcoded 0 (Alpaca)

### Notes
- Sync is idempotent — safe to run `POST /analytics/sync` any time
- Sector slices use `symbol_metadata`; only symbols that have not yet been mapped fall into `unknown`

---

## Cross-phase themes

### The recurring gaps (worth resolving next)
1. **Shorting/margin** — Phases 4 (backtest), 5 (execution), and 8 (journal) are long-only by a single consistent decision; extending them requires agreed margin, borrow, liquidation, and tax-lot mechanics.
2. **Options execution/history** — the current Polygon entitlement does not provide options data, so options strategy backtests and execution remain deferred.
3. **Operational go-live** — production compose, TLS, backups, and monitoring instructions are checked in, but a real deployment, provider credentials, CI confirmation, and the ≥60-day paper-trading validation require external access and calendar time.

### Documented deviations from the master plan
| Deviation | Phase | Reason |
|-----------|-------|--------|
| Pure-NumPy indicators (no pandas-ta/TA-Lib) | 2 | dependency conflicts |
| Pure pandas/NumPy backtest engine (no VectorBT) | 4 | VectorBT force-upgrades pinned numpy/pandas |
| IBKR deferred | 5 | plan marks it optional; no options/futures trading yet |
| Plain Tailwind (no shadcn/ui); lightweight-charts as the TradingView layer | 6 | single-user bundle economy; self-contained |
| `/analytics` API prefix (plan says "journal") | 8 | avoids the SPA-route/proxy collision |

### Operational runbook (dev environment)
- Infra: `docker start infra-timescaledb-1 infra-redis-1` (pull via `mirror.gcr.io` if recreating)
- Migrations: `cd backend && alembic upgrade head`
- API: `python -m uvicorn app.main:app --port 8000` · worker: `celery -A app.worker worker -B`
- Frontend dev: `cd frontend && npx vite` · tests: `pytest` (backend), `npx vitest run`, `node e2e/dashboard.spec.mjs` (needs live stack)
- Stop uvicorn with a targeted `kill $(pgrep -f 'uvicorn app.main' | head -1)` — `pkill -f uvicorn` kills the parent shell

### Go-live checklist (unchanged from Phase 5, [Section 8.7](WallStreet_Trading_Platform_Plan.md#87-paper-trading-protocol))
1. Configure real keys in `backend/.env` (Alpaca **paper** first, Anthropic, Polygon, webhook)
2. Run the full stack ≥60 paper-trading days; `/execution/paper-validation` must pass (paper return & Sharpe within 15% of backtest)
3. Go live at 25% sizing for 30 days with circuit breakers armed; full size only after live validation
4. Never expose the dashboard without the nginx IP allowlist + TLS
