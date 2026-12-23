# Phase 3 Summary: AI Intelligence Layer

## Overview

Phase 3 builds the Claude-powered intelligence layer on top of Phase 2's analysis engine. The goal was to deliver every item in section 6 of the master plan:

- Claude API integration with model-tier routing, prompt caching, and structured outputs
- Pre-market daily brief (automated, 6:45 AM ET)
- Trade setup generator (on-demand + auto-triggered at composite score > 75)
- Earnings playbook generator (~48h pre-event)
- Portfolio risk analyzer (on-demand)
- AI trade chat (interactive, complexity-routed)
- Sector rotation weekly report (Sunday auto-run)
- Versioned prompt library

**Plan:** `docs/superpowers/plans/2026-07-09-phase3-ai-layer.md`

---

## What Was Built

### A. AI Core (`backend/ai/`)

#### Prompt Library (`ai/prompts.py`)
- `PROMPT_VERSION` constant stamped into every generated artifact — bump on prompt changes for an A/B trail
- `ANALYST_SYSTEM_PROMPT` — analyst persona (bottom-line-first, evidence, risks, levels)
- `TRADE_SETUP_TOOL` — JSON schema for the `submit_trade_setup` tool (thesis, direction, entry zone, targets, stop, R/R, confidence, key risks, position size, options strategy)
- Prompt builders for all six features; context injected as compact sorted JSON with the platform's own composite score included as a prior
- `is_complex_query()` — chat model router: analytical keywords, ≥2 tickers, or long queries → Sonnet; else Haiku

#### Context Assembly (`ai/context.py`)
- `build_symbol_context(symbol)` — last close, 20-day change, 52-week high/low, 20-day avg volume, cached composite score, market regime, VIX, latest fundamentals row, 7-day mean sentiment by source
- `build_market_context()` — regime, VIX, SPY trend, top-10 scored symbols from the Redis screener cache
- All reads are plain SQL via `sync_engine` + Redis; missing data yields `None` fields and never raises, so the AI degrades gracefully when a data source is down

#### Claude Client (`ai/claude_client.py`)
Model tier strategy per master plan [Section 6.1](../WallStreet_Trading_Platform_Plan.md#61-ai-architecture):

| Feature | Model | max_tokens |
|---------|-------|-----------|
| Trade setup generator | `claude-sonnet-4-6` | 1500 |
| Daily brief | `claude-sonnet-4-6` | 2500 |
| Earnings playbook | `claude-sonnet-4-6` | 2000 |
| Portfolio risk | `claude-sonnet-4-6` | 2000 |
| Sector rotation | `claude-sonnet-4-6` | 2000 |
| Chat (simple) | `claude-haiku-4-5-20251001` | 1000 |
| Chat (complex) | `claude-sonnet-4-6` | 1000 |

- **Prompt caching:** the system prompt is sent with `cache_control: {"type": "ephemeral"}` so eligible prefixes are served from the Anthropic prompt cache
- **Structured output:** trade setups force `tool_choice={"type": "tool", "name": "submit_trade_setup"}` — the response is guaranteed-schema JSON, no text parsing
- **Retries:** tenacity, 3 attempts with exponential backoff (1–10s) on connection errors, 429 rate limits, and 5xx/529 overload
- **No sampling params** — behavior steered by the prompt only
- `ai_enabled()` gate: features are cleanly disabled (API returns 503, tasks skip) when `ANTHROPIC_API_KEY` is unset

---

### B. AI API (`backend/app/api/ai.py`)

All routes require JWT Bearer auth (same `get_current_user` dependency as `/data/*`).

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/ai/trade-setup` | POST `{symbol}` | Structured trade setup; cached 1h at `ai:setup:{symbol}`; `?refresh=true` regenerates; 404 if no price data |
| `/ai/daily-brief` | GET | Cached pre-market brief; `?refresh=true` regenerates on demand |
| `/ai/earnings-playbook` | POST `{symbol}` | Cached playbook or on-demand generation |
| `/ai/portfolio-risk` | POST `{positions}` | Positions enriched with platform prices/scores, then analyzed |
| `/ai/chat` | POST `{messages}` | Complexity-routed chat; live market context injected into the latest user turn |
| `/ai/sector-rotation` | GET | Cached weekly report; `?refresh=true` regenerates |

Portfolio positions come from the request body (`[{symbol, quantity, cost_basis}]`) until the Phase 5 execution engine owns broker state.

---

### C. Scheduled Tasks (`backend/app/tasks/ai_tasks.py`)

| Task | Schedule | Output (Redis) | Cost control |
|------|----------|----------------|--------------|
| `premarket_daily_brief` | 06:45 ET weekdays | `ai:daily_brief` (24h TTL) | one Sonnet call/day |
| `auto_trade_setups` | 21:30 ET weekdays (after `nightly_score_refresh`) | `ai:trade_setups` (26h TTL) | top ≤5 symbols with score > 75 |
| `earnings_playbooks` | 07:30 ET weekdays | `ai:earnings_playbook:{symbol}` (3d TTL) | events ≤2 days out, cap 5 |
| `weekly_sector_rotation` | 18:00 ET Sunday | `ai:sector_rotation` (8d TTL) | one Sonnet call/week |

- Tasks reuse the Phase 2 `_on_failure` DLQ + alerting pattern
- Every task exits cleanly with a log line when `ANTHROPIC_API_KEY` is unset
- `select_auto_setup_symbols()` is a pure, unit-tested helper (threshold 75, cap 5, sorted by score)

### D. Configuration

- `ANTHROPIC_API_KEY` added to `Settings` (empty default — platform runs fully without AI) and `.env.example`
- `anthropic>=0.69.0` added to `requirements.txt`
- FastAPI app version bumped to 3.0.0; AI router registered in `app/main.py`; `ai_tasks` added to the Celery `include` list with 4 new beat entries

---

## Test Suite

**148 passed, 5 skipped** (the 5 skipped need live TimescaleDB/Redis, unchanged from Phase 2). No live Anthropic API calls in tests — the SDK client is mocked.

| New test file | What it covers |
|---------------|---------------|
| `test_ai_prompts.py` | Builders embed symbol/context, tool schema required fields, chat routing heuristics |
| `test_ai_client.py` | Model per feature, forced tool choice + input extraction, cache-marked system block, Haiku/Sonnet chat routing, rate-limit retry, missing-key RuntimeError |
| `test_ai_api.py` | All 6 endpoints: generation, cache hit/miss, 503 when disabled, 404 without price data, request validation, market-context injection into chat |
| `test_ai_tasks.py` | Task + beat registration, auto-setup selection (threshold/cap/empty), clean skip without API key |

---

## Quick Reference: New File Map

```
backend/
├── ai/
│   ├── prompts.py          ← versioned prompt library + tool schema + chat router
│   ├── context.py          ← symbol/market context JSON from TimescaleDB + Redis
│   └── claude_client.py    ← ClaudeAnalyst: tiers, caching, retries, structured output
├── app/
│   ├── api/ai.py           ← /ai/* endpoints (JWT-protected)
│   ├── tasks/ai_tasks.py   ← 4 scheduled AI tasks
│   ├── worker.py           ← +4 Phase 3 beat entries
│   ├── main.py             ← AI router, version 3.0.0
│   └── core/config.py      ← +ANTHROPIC_API_KEY
└── tests/
    ├── test_ai_prompts.py
    ├── test_ai_client.py
    ├── test_ai_api.py
    └── test_ai_tasks.py
docs/
├── superpowers/plans/2026-07-09-phase3-ai-layer.md
└── phase3-summary.md
```

---

## Verification Steps

### 1. Run the test suite

```bash
cd backend
python3 -m pytest tests/ -q --tb=short
# Expected: 148 passed, 5 skipped (skips need Docker)
```

### 2. Verify beat schedule includes Phase 3 tasks

```bash
cd backend
python3 -c "
from app.worker import celery_app
tasks = celery_app.conf.beat_schedule
for t in ['premarket-daily-brief', 'auto-trade-setups', 'earnings-playbooks', 'weekly-sector-rotation']:
    assert t in tasks
print('All Phase 3 beat tasks registered ✓')
"
```

### 3. Exercise the AI endpoints

```bash
docker compose -f infra/docker-compose.yml up -d
cd backend && alembic upgrade head
export ANTHROPIC_API_KEY=sk-ant-...   # or set in .env
uvicorn app.main:app --port 8000 &

TOKEN=$(curl -s -X POST http://localhost:8000/auth/login \
  -d "username=test@example.com&password=secret123" | python3 -c "import sys,json; print(json.load(sys.stdin)['access_token'])")

# On-demand daily brief
curl -H "Authorization: Bearer $TOKEN" "http://localhost:8000/ai/daily-brief?refresh=true"

# Structured trade setup (requires OHLCV data for the symbol)
curl -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"symbol": "AAPL"}' http://localhost:8000/ai/trade-setup

# Chat (routes to Haiku for simple queries, Sonnet for analytical ones)
curl -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"messages": [{"role": "user", "content": "Compare MSFT vs GOOG fundamentals"}]}' \
  http://localhost:8000/ai/chat
```

Without `ANTHROPIC_API_KEY` set, the AI routes return `503 AI layer disabled` and the scheduled tasks log a skip — the rest of the platform is unaffected.

---

## Known Gaps for Phase 4+

| Gap | Impact | Notes |
|-----|--------|-------|
| Portfolio risk takes positions from the request body | No persistent portfolio state | Phase 5 (execution engine) owns broker positions; swap the source then |
| No sector metadata on symbols | Sector rotation report infers sectors from tickers | Add a `sector` column to the universe (GICS mapping) for a proper relative-strength ranking |
| Earnings playbook on-demand endpoint has no event date | Uses fundamentals `eps_estimate` only; scheduled task has the full calendar event | Persist the earnings calendar to a table instead of fetching per task run |
| Chat has no conversation persistence | Client must resend history each turn | Add a conversations table + server-side history if the UI needs it |
| No per-user AI rate limiting | Authenticated users can drive up API spend via `?refresh=true` | Reuse `app/core/rate_limiter.py` against the `/ai/*` routes |
| Prompt A/B testing is version-stamping only | Can trace artifacts to prompts, but no experiment framework | Sufficient until there's a feedback signal to optimize against |
