# Phase 8: Trade Journaling & Performance Analytics Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Systematic review of trading performance per section 11 of `docs/WallStreet_Trading_Platform_Plan.md`: an auto-populated trade journal enriched with entry context, P&L analytics sliced across every dimension, rolling performance metrics, wash-sale automation (real-time pre-trade block + year-end report + Form 8949 export), per-trade AI post-mortems, a weekly digest, and an edge-identification report.

**Architecture:** A `backend/journal/` package. `builder.py` turns the Phase 5 `orders` audit trail into **closed round-trip trades** (FIFO pairing of filled buys/sells per symbol, partial-close splitting) stored in a new `trades` table, enriched at journaling time with the composite score, market regime, and dollar-volume cap tier. `analytics.py` slices realized P&L by strategy / symbol / cap tier / regime / holding bucket / entry session / weekday and computes overall + rolling metrics (rolling Sharpe/Sortino/Calmar and alpha/beta vs SPY from the Phase 7 `equity_snapshots` series). `wash_sale.py` implements [Section 11.3](../../WallStreet_Trading_Platform_Plan.md#113-wash-sale-rule-automation) detection, the year-end report, and the Form 8949 CSV; the **11th RiskGate check** blocks automated entries that would trigger a wash sale. AI features reuse the Phase 3 stack (post-mortem persisted on the trade row; Sunday digest cached + webhook-delivered). Everything is served by a JWT-protected `/analytics` API, and the dashboard's Journal module is rebuilt on top of it.

**Tech Stack:** Python 3.11, pandas/NumPy, SQLAlchemy + Alembic, Celery beat, existing `ClaudeAnalyst`, React.

## Scope decisions

- **API prefix is `/analytics`, not `/journal`** — the SPA already owns the `/journal` route; a same-name API prefix would recreate the `/backtester` proxy-swallowing bug the Phase 6 E2E caught.
- **Entry-context enrichment happens at journaling time** (nightly): the composite score and regime cached in Redis when the trade is journaled. For trades closed same-day this equals entry context; for older backfills the fields may be null. Capturing score-at-entry exactly would require writing it on the order row at submission — noted as a follow-up on the executor.
- **Commission is recorded as 0** — Alpaca equity trading is commission-free and the audit trail carries no commission field. The column exists for brokers that charge.
- **Sector stays null** (GICS metadata gap, running since Phase 3); cap tier uses the Phase 4 dollar-volume classifier. The analytics slicer treats null sector as "unknown".
- **Holding buckets:** day (<2 days), swing (2–15), position (>15). **Entry sessions:** morning (<12:00 ET) / afternoon.
- **Edge report is statistics, not AI:** win/loss cohort comparison per dimension, surfacing buckets with ≥5 trades that deviate ≥15 win-rate points from the base rate or carry negative expectancy. The weekly AI digest cites it.
- **Weekly digest delivery** goes to the existing Slack-compatible webhook + Redis cache; SMTP email remains the documented alert-channel gap.
- **AI strike-rate metric deferred:** trades aren't linked to the AI setups that inspired them (only a strategy tag). Needs setup-id propagation through the executor — documented.

---

## File Map

| Path | Action | Responsibility |
|------|--------|----------------|
| `backend/alembic/versions/d4e5f6a7b8c9_add_trades_table.py` | Create | `trades` journal table |
| `backend/app/models/trade.py` | Create | `Trade` model |
| `backend/journal/__init__.py` | Create | Package |
| `backend/journal/builder.py` | Create | FIFO order→trade pairing + enrichment + upsert |
| `backend/journal/analytics.py` | Create | Slicing, overall stats, rolling metrics, edge report |
| `backend/journal/wash_sale.py` | Create | Detection, year-end report, Form 8949 CSV |
| `backend/execution/risk_gate.py` | Modify | Check #11: wash-sale block (30-day loss window) |
| `backend/ai/prompts.py` / `ai/claude_client.py` | Modify | Post-mortem + weekly-digest prompts/methods |
| `backend/app/api/analytics.py` | Create | `/analytics/*` endpoints (JWT) |
| `backend/app/tasks/journal_tasks.py` | Create | `nightly_journal_sync`, `weekly_performance_digest` |
| `backend/app/worker.py` / `app/main.py` | Modify | Beat entries + router |
| `frontend/vite.config.ts` / `nginx.conf` | Modify | Add `analytics` to proxy regex |
| `frontend/src/pages/Journal.tsx` | Rewrite | Closed-trades journal + analytics + wash sales + digest |
| `backend/tests/test_journal_builder.py` | Create | Pairing (incl. partial closes), enrichment, annualization |
| `backend/tests/test_journal_analytics.py` | Create | Slice math, expectancy, rolling metrics, edge thresholds |
| `backend/tests/test_wash_sale.py` | Create | Detection windows, report, 8949 CSV |
| `backend/tests/test_analytics_api.py` | Create | Endpoint shapes |
| `backend/tests/test_execution_risk_gate.py` | Modify | Wash check + aggregate now 11 checks |
| `frontend/e2e/dashboard.spec.mjs` | Modify | Journal page renders the new module |
| `docs/phase8-summary.md` | Create | Summary (post-implementation) |

---

### Task 1: Schema + builder
- [ ] Migration `d4e5f6a7b8c9` (revises `c3d4e5f6a7b8`): `trades` — id, symbol(idx), strategy, side, quantity, entry_date(idx)/entry_price/entry_order_id, exit_date(idx)/exit_price/exit_order_id, commission, realized_pnl, pnl_pct, annualized_pnl_pct, holding_days, exit_reason?, entry_score?, market_regime?, cap_tier?, sector?, paper, post_mortem?, created_at; unique(entry_order_id, exit_order_id, quantity) guard for idempotent sync
- [ ] `builder.pair_orders(fills)` — pure FIFO matcher: chronological buy lots vs sells per symbol, splits partial closes, returns round-trips with per-leg prices/dates
- [ ] `builder.sync_trades(session)` — read filled orders, pair, enrich (Redis score/regime, dollar-volume tier), upsert new rows; returns created count
- [ ] Annualized P&L: `((1+pnl_pct/100)^(365/max(holding_days,1)) - 1) * 100`, capped for sanity

### Task 2: Analytics (`journal/analytics.py`)
- [ ] `overall_stats(trades)` — count, win rate, avg win/loss, profit factor, expectancy ($/trade), total P&L
- [ ] `slice_pnl(trades, dimension)` for: strategy, symbol, cap_tier, market_regime, holding_bucket, entry_session, day_of_week, sector — per-bucket stats
- [ ] `rolling_performance(equity_points, windows=[63, 126, 252])` — rolling Sharpe/Sortino/Calmar from Phase 7 equity snapshots + alpha/beta/information ratio vs the SPY column
- [ ] `edge_report(trades)` — cohort findings: buckets with n≥5 and |win-rate − base| ≥ 15 pts, or negative expectancy; human-readable finding strings + stats

### Task 3: Wash sales (`journal/wash_sale.py` + RiskGate)
- [ ] `detect_wash_sales(trades)` — [Section 11.3](../../WallStreet_Trading_Platform_Plan.md#113-wash-sale-rule-automation): loss trades with a repurchase (another trade's entry) within ±30 days of exit
- [ ] `year_end_report(trades, year)` — violations, total disallowed losses, adjusted cost basis per affected repurchase
- [ ] `form_8949_csv(trades, year)` — description, acquired, sold, proceeds, basis, code W + adjustment on wash rows, gain/loss
- [ ] RiskGate `check_wash_sale` (#11): block buys in symbols with a realized loss exit within 30 days (trades table); fail-open with note when the table is empty/unavailable

### Task 4: AI + API + tasks + frontend
- [ ] Prompts: `build_post_mortem_prompt(trade, notes)` (3-paragraph [Section 11.4](../../WallStreet_Trading_Platform_Plan.md#114-ai-trade-post-mortem) format), `build_weekly_digest_prompt(stats, slices, edge_findings)`; bump PROMPT_VERSION; `ClaudeAnalyst.trade_post_mortem`, `.weekly_digest`
- [ ] `/analytics` API: POST `/sync`; GET `/trades` (filters), `/summary?dimension=`, `/performance`, `/edge-report`, `/wash-sales?year=`, `/tax-export?year=` (text/csv attachment); POST `/trades/{id}/post-mortem` (persists to the row); GET `/digest` (?refresh)
- [ ] Tasks: `nightly_journal_sync` (20:15 ET weekdays), `weekly_performance_digest` (Sunday 17:00 ET) → Redis `ai:weekly_digest` + webhook
- [ ] Frontend: Journal page rebuilt — closed-trades table (sync button, persisted AI post-mortem per row), dimension-select analytics table, edge-report card, wash-sale card with tax-export download, weekly digest card; `analytics` added to both proxies

### Task 5: Verification & docs
- [ ] Unit tests per file map; update the RiskGate aggregate test (11 checks)
- [ ] Live: migration applied; seed synthetic filled orders → `/analytics/sync` pairs them → slices/wash-sales/tax CSV verified over HTTP; E2E re-run with the new Journal page
- [ ] `docs/phase8-summary.md`
