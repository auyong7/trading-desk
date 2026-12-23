# Phase 6 Summary: Dashboard & UI

## Overview

Phase 6 delivers the trading dashboard from section 9 of the master plan: a dark, data-dense React app (`frontend/`) with all 9 modules wired to the Phase 1–5 APIs, JWT-protected routes, live WebSocket quotes, TradingView-library candlestick charts, and an nginx deployment template with the IP-restriction posture the plan requires.

**Plan:** `docs/superpowers/plans/2026-07-10-phase6-dashboard.md`

**Stack:** Vite + React 18 + TypeScript, TailwindCSS, react-router 6, Zustand (persisted), `lightweight-charts` (price), Recharts (analytics). The Vite dev server proxies every backend prefix to FastAPI (no CORS config needed); nginx does the same in production.

### Deviations (documented in the plan)

- **Plain Tailwind components instead of shadcn/ui** — a single-user data-dense dashboard doesn't need the Radix/CLI machinery; hand-rolled table/card/badge primitives keep the bundle small.
- **`lightweight-charts` *is* the TradingView integration** — it's TradingView's own open-source library; the hosted widget would pull an external script.
- **Token refresh deferred with the backend gap** — the API issues 24h tokens and has no refresh endpoint (Phase 2 gap); the client auto-logs-out on any 401.
- **Watchlists / chat history / journal notes persist in localStorage** — single-user tool, no server tables required yet.
- **Voice input (Whisper) deferred** — no Whisper integration exists platform-side.

---

## What Was Built

### Foundation

| Piece | Details |
|-------|---------|
| **Auth** | Login page (OAuth2 form flow), Zustand-persisted token, `ProtectedRoute` redirect, API client injects `Bearer` and auto-logs-out on 401 |
| **API client** | `api.get/post/del` with typed `ApiError` carrying backend `detail` (503 "disabled" notes render verbatim in the UI) |
| **Live quotes** | `useQuotes(symbols)` — native WebSocket to `/ws/quotes`, subscribe message, 1s pushes, exponential reconnect (cap 30s) |
| **Charts** | `CandleChart` (lightweight-charts candles + volume + EMA 9/21 overlay), `EquityChart` + `AllocationDonut` (Recharts) |
| **Layout** | Sidebar with the 9 modules, header symbol search, **`/` keyboard shortcut** focuses search, Bloomberg-ish dense dark theme (green = bullish, red = bearish, yellow = caution) |
| **Dev proxy** | Regex proxy `^/(auth\|data\|ai\|backtest\|execution\|health)(/\|$)` + `/ws` — the `(/\|$)` matters: a plain `/backtest` prefix swallowed the SPA route `/backtester` (caught by E2E, fixed in both Vite and nginx) |

### The 9 modules

| # | Module | Backed by |
|---|--------|-----------|
| 1 | **Overview** | Index cards (SPY/QQQ/IWM price + 20d change), VIX + 2/10/30Y yields (`/data/macro`), sector-ETF heat strip, AI daily brief card (expand/refresh) |
| 2 | **Watchlist** | Multi-list CRUD (persisted), live bid/ask/spread via WS, composite score column from the screener cache, links to detail |
| 3 | **Stock Detail** (`/stocks/:symbol`) | Daily candles + volume + EMA toggle, last-4-quarters fundamentals, sentiment timeline (**new** `GET /data/sentiment/{symbol}`), on-demand AI trade setup card (entry/targets/stop/R-R/risks), live quote |
| 4 | **Scanner** | Score-range filter builder over `/data/screener`, pre-built templates, regime-aware results |
| 5 | **Portfolio** | Broker holdings with P&L coloring, allocation donut, recent orders, risk panel from `/execution/risk`; clean 503 note when the broker is unconfigured |
| 6 | **AI Chat** | Persisted thread, suggested prompts, bounded history sent per turn (live market context injected server-side) |
| 7 | **Backtester** | Strategy picker from the registry with per-strategy param inputs, date range, run → metrics grid, approval checklist chips, equity + drawdown charts, Monte Carlo bands, trade-by-trade table |
| 8 | **Automation** | Circuit-breaker status banner, pause/resume automation, limits table, account gauges (paper/live badge), orders grouped by strategy, close-all armed by typing `CLOSE ALL` |
| 9 | **Journal** | Auto-populated from the execution audit trail, per-trade notes + tags (persisted), **AI post-mortem** via `/ai/chat` with the trade row as context |

### Backend addition

`GET /data/sentiment/{symbol}?days=` — the sentiment timeline had no serving endpoint; added in the existing `data.py` style with a test.

### Deployment (master plan [Section 9.2](../WallStreet_Trading_Platform_Plan.md#92-authentication--authorization))

- `frontend/nginx.conf` — static SPA serve, API proxy (long timeouts for backtests/AI), `/ws` upgrade headers, and the **IP allowlist template** (`allow <home>; allow <vpn>; deny all;`) with an explicit warning that the dashboard reaches broker credentials and must sit behind TLS
- `frontend/Dockerfile` (node build → nginx:alpine) and a `frontend` service in `infra/docker-compose.yml` (port 8080)

---

## Verification

**Unit/build:** `tsc --noEmit` + `vite build` clean; **15 Vitest tests** (API client auth header, 401 auto-logout, error detail surfacing, OAuth2 form encoding; auth + watchlist store behavior; scan template invariants). Backend suite: **251 passed, 0 skipped** with live infra (246 + 5 infra without).

**Live E2E (Playwright, pre-installed Chromium, against the real stack):** `frontend/e2e/dashboard.spec.mjs` — **12/12 checks**:

- unauthenticated route → login redirect; real login lands on a protected page
- Overview renders a real SPY price from TimescaleDB
- Scanner runs a live screener query with regime
- **Backtester runs a real backtest through the UI** (strategy select → run → approval checklist, equity curve, 3 trades)
- Automation halt → breaker banner → resume (live Redis round-trip)
- Watchlist add-symbol renders; AI cards degrade cleanly without an API key; Journal + Portfolio render their empty/503 states

The E2E caught one real bug: the string-prefix dev proxy swallowed the `/backtester` SPA route (backend 404 JSON instead of the app) — fixed with the regex proxy above.

```bash
cd frontend && npm install
npm test               # 15 unit tests
npm run build          # tsc + vite build
npm run dev            # http://localhost:5173 (backend on :8000)
node e2e/dashboard.spec.mjs   # full live smoke (stack must be up)
```

---

## Quick Reference: New File Map

```
frontend/
├── package.json / vite.config.ts / tailwind.config.js / tsconfig.json / index.html
├── nginx.conf                ← IP allowlist + proxy template
├── Dockerfile                ← node build → nginx
├── e2e/dashboard.spec.mjs    ← Playwright live smoke (12 checks)
└── src/
    ├── api/{client,types}.ts
    ├── stores/{auth,watchlist}.ts
    ├── hooks/useQuotes.ts
    ├── components/{Layout,ProtectedRoute,CandleChart,charts,ui}.tsx
    ├── pages/{Login,Overview,Watchlist,StockDetail,Scanner,Portfolio,
    │          Chat,Backtester,Automation,Journal}.tsx
    └── __tests__/{setup,client,stores,scanner}.test.ts
backend/app/api/data.py       ← + GET /data/sentiment/{symbol}
infra/docker-compose.yml      ← + frontend service (:8080)
```

## Known Gaps for Phase 7+

| Gap | Impact | Notes |
|-----|--------|-------|
| No token refresh | Re-login after 24h | Blocked on the Phase 2 backend gap (`POST /auth/refresh`) |
| Portfolio vs SPY performance chart | No historical comparison | Needs portfolio equity snapshots (Phase 7 risk loop is the natural producer) |
| Sector heatmap uses ETF proxies | True per-holding sector allocation absent | Blocked on GICS metadata (running gap) |
| Watchlist alerts (price/score bells) | Display-only watchlist | Needs a server-side alert-rule store + evaluator |
| Scanner indicator filters (RSI/MACD/volume triggers) | Score-range filtering only | `/data/screener` exposes score bounds only; extend it to serve indicator snapshots |
| Journal analytics (win/loss patterns) | Notes + post-mortem only | Phase 8 owns performance attribution |
| Bundle is one chunk (~780KB min) | Slower first paint | Code-split recharts/lightweight-charts if it ever matters for LAN use |
