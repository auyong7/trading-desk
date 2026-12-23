# Phase 8 Summary: Trade Journaling & Performance Analytics

## Overview

Phase 8 implements section 11 of the master plan: systematic review of trading performance. The Phase 5 `orders` audit trail is FIFO-paired into closed round-trip **trades** enriched at journaling time with entry context (composite score, market regime, dollar-volume cap tier). On top of the journal: P&L analytics sliced across 8 dimensions, rolling performance metrics from the Phase 7 equity snapshots, wash-sale automation (pre-trade block as **RiskGate check #11**, year-end report, Form 8949 CSV export), per-trade AI post-mortems persisted on the journal row, a Sunday AI performance digest, and a statistical edge-identification report. The dashboard's Journal page is rebuilt on the new `/analytics` API.

**Plan:** `docs/superpowers/plans/2026-07-10-phase8-journal.md`

### Scope decisions

- **API prefix is `/analytics`, not `/journal`** — the SPA owns the `/journal` route; a same-name API prefix would recreate the `/backtester` proxy-swallowing bug the Phase 6 E2E caught.
- **Entry-context enrichment happens at journaling time** — score/regime come from the Redis caches when the trade is journaled; exact score-at-entry would require stamping it on the order at submission (documented follow-up on the executor).
- **Commission recorded as 0** — Alpaca equities are commission-free; the column exists for brokers that charge.
- **Sector stays null** (the running GICS metadata gap); the slicer buckets it as "unknown".
- **Edge report is statistics, not AI** — cohorts with ≥5 trades deviating ≥15 win-rate points from base, or carrying negative expectancy. The AI digest cites it.
- **AI strike-rate metric deferred** — trades aren't linked to the AI setups that inspired them (only a strategy tag); needs setup-id propagation through the executor.

---

## What Was Built

### A. Journal schema (`alembic d4e5f6a7b8c9`, `app/models/trade.py`)

`trades` table: one row per closed round trip — symbol/strategy/side/quantity, entry & exit legs (date, price, order id), commission, realized P&L ($ and %), annualized P&L %, holding days, exit reason, entry context (score, regime, cap tier, sector), paper flag, persisted `post_mortem` text. Unique index on `(entry_order_id, exit_order_id, quantity)` makes sync idempotent.

### B. Auto-journal builder (`journal/builder.py`)

- `pair_orders(fills)` — pure FIFO matcher per symbol: buy lots consumed chronologically by sells; partial closes split lots; one sell can consume multiple lots (one round trip per slice); unmatched buys stay open, orphan sells log a warning.
- `sync_trades(conn)` — loads filled orders, pairs, skips already-journaled leg pairs, enriches (Redis `score:{sym}`, cached regime, 20-day dollar-volume tier via the Phase 4 classifier) and inserts. Returns created count.
- Annualized P&L: `((1+pct/100)^(365/max(days,1)) − 1) × 100`, capped at ±(10,000% / −100%) so same-day moonshots stay sane.

### C. Analytics (`journal/analytics.py`) — pure functions

- `overall_stats` — count, total P&L, win rate, avg win/loss, profit factor (999.0 JSON-safe cap), expectancy ($/trade), avg holding days.
- `slice_pnl(trades, dim)` for 8 dimensions: strategy, symbol, cap_tier, market_regime, holding_bucket (day <2d / swing 2–15d / position >15d), entry_session (morning/afternoon ET), day_of_week, sector.
- `rolling_performance(points)` — daily-resampled equity → rolling Sharpe/Sortino/Calmar over 63/126/252-day windows + annualized alpha, beta, information ratio vs the SPY column of the Phase 7 snapshots.
- `edge_report` — [Section 11.4](../WallStreet_Trading_Platform_Plan.md#114-ai-trade-post-mortem) pattern mining: per-dimension cohorts (n≥5) that deviate ≥15 win-rate points from base or carry negative expectancy, with human-readable findings.

### D. Wash sales (`journal/wash_sale.py` + RiskGate #11)

- `detect_wash_sales` — [Section 11.3](../WallStreet_Trading_Platform_Plan.md#113-wash-sale-rule-automation): realized-loss trades with a repurchase (another trade's **entry**) within ±30 days of the loss exit. Split partial closes of one buy lot share an `entry_order_id` and are **not** counted as repurchases (found live: a split NVDA lot self-flagged before this guard).
- `year_end_report(trades, year)` — short/long-term split (365-day boundary), gross gains/losses, net, wash-disallowed total + violation list.
- `form_8949_csv(trades, year)` — one row per round trip: description, acquired/sold dates, proceeds, basis, gain/loss, **code W + adjustment** on wash rows, term.
- **RiskGate `check_wash_sale` (#11)**: blocks buys in symbols with a realized-loss exit in the trades table within 30 days; sells exempt; fails open with a `data_unavailable` note if the journal is unreadable. `check_all` now runs 11 checks.

### E. AI (`ai/prompts.py`, `ai/claude_client.py`) — PROMPT_VERSION → 2026-07-10.2

- `trade_post_mortem(trade, notes)` — three-paragraph [Section 11.4](../WallStreet_Trading_Platform_Plan.md#114-ai-trade-post-mortem) review (right / wrong / the lesson), judged process-over-outcome. **Haiku** (cheap per-row).
- `weekly_digest(stats, slices, edge_findings)` — Sunday performance digest citing the edge report. **Sonnet**.

### F. API (`app/api/analytics.py`) — all JWT-protected

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/analytics/sync` | POST | Pair filled orders into trades (idempotent) |
| `/analytics/trades` | GET | Journal rows (symbol/strategy/limit filters) |
| `/analytics/summary?dimension=` | GET | Overall stats + slice(s); 400 on unknown dimension |
| `/analytics/performance` | GET | Rolling metrics from equity snapshots |
| `/analytics/edge-report` | GET | Statistical edge/leak findings |
| `/analytics/wash-sales?year=` | GET | Violations; with year, the tax report |
| `/analytics/tax-export?year=` | GET | Form 8949 CSV attachment |
| `/analytics/trades/{id}/post-mortem` | POST | AI review, persisted to the row |
| `/analytics/digest?refresh=` | GET | Weekly digest (Redis-cached) |

AI endpoints degrade cleanly: 503 when `ANTHROPIC_API_KEY` is unset (checked **before** client construction — a live test caught the 500), 503/502 on auth/API errors.

### G. Tasks (`app/tasks/journal_tasks.py`) + beat

- `nightly_journal_sync` — 20:15 ET weekdays, after order status sync settles.
- `weekly_performance_digest` — Sunday 17:00 ET → Redis `ai:weekly_digest` (8-day TTL) + webhook notification. Skips cleanly without AI key or trades.

### H. Frontend

- `analytics` added to both proxy regexes (vite dev + nginx).
- `Journal.tsx` rebuilt: stat cards (trades, P&L, win rate, profit factor, expectancy), closed-trades table with per-row AI post-mortem (persisted server-side now, not localStorage), dimension-select P&L slicing, edge-report card, wash-sale card with Form 8949 download, weekly digest card with refresh.

## Tests

47 Phase 8 tests; full suite **319 passed** against live infra.

| File | Covers |
|------|--------|
| `test_journal_builder.py` | FIFO pairing, partial-close splits, multi-lot sells, cross-symbol isolation, annualization caps, idempotent sync |
| `test_journal_analytics.py` | Stats math, PF cap, holding/session buckets, unknown-dimension rejection, rolling metrics on synthetic β=0.8 series, edge/leak thresholds, minimum sample |
| `test_wash_sale.py` | ±30-day windows (before & after), split-lot exclusion, term split, disallowed totals, 8949 CSV W-code rows |
| `test_analytics_api.py` | All endpoint shapes, CSV attachment headers, AI-disabled 503, post-mortem persistence |
| `test_execution_risk_gate.py` | check #11 block/pass/sell-exempt/fail-open; aggregate now 11 checks |

## Live Verification

Against TimescaleDB + Redis + uvicorn with 9 seeded filled orders (AAPL win, MSFT loss + repurchase, NVDA partial closes):

- `POST /analytics/sync` → `{"created": 5}`; re-sync → `{"created": 0}` (idempotent)
- NVDA 20-share lot correctly split into 8- and 12-share round trips
- Summary: 5 trades, 60% win rate, PF 1.91, expectancy $29 — hand-checked
- Wash sales: exactly the MSFT loss+repurchase flagged (NVDA split-lot false positive fixed); tax report shows $160 disallowed → $100 after the fix validated per year
- Form 8949 CSV downloads with `code=W, adjustment=100.00` on the MSFT row
- RiskGate live: MSFT buy blocked ("loss exit on 2026-07-04"), AAPL/GOOG pass, MSFT sell exempt
- Digest without API key → clean 503
- Playwright E2E: **19/19 checks** including the new Journal page sections

## Known Gaps / Follow-ups

| Gap | Impact | Notes |
|-----|--------|-------|
| Score-at-entry is journaling-time, not submission-time | Entry score may drift for multi-day holds | Stamp `score`/`regime` on the order row in the executor |
| AI strike-rate metric absent | Can't measure AI setup accuracy | Needs setup-id propagation from `/ai/trade-setup` through the executor to orders |
| Long-only journal | Short round trips unhandled | Matches Phases 4/5; extend `pair_orders` when shorting lands |
| Sector slice is always "unknown" | One of 8 dimensions inert | The running GICS gap — now blocks 4 phases' features |
| Wash-sale check is symbol-exact | "Substantially identical" (e.g. ETF equivalents) not modeled | Fine for a single-name equity book |
| Digest delivery is webhook-only | No email | The standing SMTP gap |
