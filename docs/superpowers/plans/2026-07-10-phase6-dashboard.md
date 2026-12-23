# Phase 6: Dashboard & UI Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A professional, data-dense trading dashboard per section 9 of `docs/WallStreet_Trading_Platform_Plan.md`: all 9 modules routed and functional against the Phase 1–5 APIs, JWT auth with protected routes, live WebSocket quotes, TradingView-style candlestick charts, dark Bloomberg-inspired theme, and an nginx deployment template with IP restriction.

**Architecture:** A new `frontend/` app: Vite + React 18 + TypeScript + TailwindCSS, React Router for the 9 module routes, Zustand for auth/watchlist state (persisted to localStorage), `lightweight-charts` for price candles, Recharts for analytics (equity curves, allocation), and a native WebSocket hook over the existing `/ws/quotes` endpoint. The Vite dev server proxies all backend prefixes (`/auth`, `/data`, `/ai`, `/backtest`, `/execution`, `/ws`, `/health`) to FastAPI on :8000 — no CORS changes needed; production uses the same proxying via nginx, which also enforces the IP allowlist. One small backend addition: `GET /data/sentiment/{symbol}` for the sentiment timeline (the only module data with no existing endpoint).

**Tech Stack:** React 18, TypeScript 5, Vite 5, TailwindCSS 3, react-router-dom 6, Zustand 4, lightweight-charts 4, Recharts 2. Tests: Vitest + Testing Library; E2E smoke: Playwright against the live stack.

## Scope decisions

- **Plain Tailwind components instead of shadcn/ui.** shadcn brings a CLI, Radix trees, and theming machinery this single-user data-dense dashboard doesn't need; hand-rolled table/card/badge primitives keep the bundle and the diff small. (Same deviation spirit as Phase 2's pandas-ta and Phase 4's VectorBT calls.)
- **`lightweight-charts` is the "TradingView chart integration"** — it is TradingView's own open-source chart library; the hosted TradingView widget requires an external script the CSP/self-hosting posture shouldn't depend on.
- **Auth = login + protected routes + 401 auto-logout.** The backend issues 24h access tokens and has no refresh endpoint (known Phase 2 gap) — token refresh UI is deferred with it. Logout clears the persisted token.
- **Watchlists, chat history, and journal notes live in localStorage.** Single-user personal tool; no server-side watchlist/notes tables exist and the plan doesn't require multi-device sync. Documented gap if that changes.
- **Sector visuals use sector ETF proxies (XLK, XLF, …)** since the platform has no per-symbol GICS metadata (running gap since Phase 3). Cells render as no-data until those ETFs are ingested.
- **Portfolio performance-vs-SPY chart deferred:** there is no portfolio equity *history* endpoint (only live account state). The risk metrics panel, holdings, and allocation ship; the historical comparison chart lands with Phase 7/8 equity snapshots.
- **AI post-mortem reuses `/ai/chat`** with the trade's audit-trail row injected as context — no new backend surface.
- **Voice input (Whisper) deferred** — no Whisper integration exists platform-side.

---

## File Map

| Path | Action | Responsibility |
|------|--------|----------------|
| `backend/app/api/data.py` | Modify | Add `GET /data/sentiment/{symbol}` (timeline for Stock Detail) |
| `backend/tests/test_data_api.py` | Modify | Endpoint test |
| `frontend/package.json`, `vite.config.ts`, `tsconfig.json`, `tailwind.config.js`, `postcss.config.js`, `index.html` | Create | Scaffold + dev proxy |
| `frontend/src/api/client.ts` | Create | Fetch wrapper: JWT header, JSON, 401 → logout, error surfacing |
| `frontend/src/stores/auth.ts` | Create | Zustand auth store (token, login/logout), persisted |
| `frontend/src/stores/watchlist.ts` | Create | Multi-watchlist store, persisted |
| `frontend/src/hooks/useQuotes.ts` | Create | `/ws/quotes` WebSocket with resubscribe + reconnect |
| `frontend/src/components/*` | Create | Layout (sidebar, symbol search, `/` shortcut), ProtectedRoute, StatCard, ScoreBadge, CandleChart, Section, Spinner |
| `frontend/src/pages/Login.tsx` | Create | Login form → `/auth/login` (OAuth2 form encoding) |
| `frontend/src/pages/Overview.tsx` | Create | Module 1: indices, VIX + yields, sector ETF heat strip, AI daily brief card |
| `frontend/src/pages/Watchlist.tsx` | Create | Module 2: multi-list, live WS quotes, scores from screener cache |
| `frontend/src/pages/StockDetail.tsx` | Create | Module 3: candles + volume, fundamentals, sentiment timeline, AI setup card |
| `frontend/src/pages/Scanner.tsx` | Create | Module 4: filter builder over `/data/screener` + pre-built templates |
| `frontend/src/pages/Portfolio.tsx` | Create | Module 5: holdings, allocation donut, open orders, risk panel |
| `frontend/src/pages/Chat.tsx` | Create | Module 6: AI chat, persisted history, suggested prompts |
| `frontend/src/pages/Backtester.tsx` | Create | Module 7: strategy picker, config, equity/drawdown charts, trades, approval |
| `frontend/src/pages/Automation.tsx` | Create | Module 8: circuit-breaker status, halt/resume, close-all (confirmed), orders by strategy |
| `frontend/src/pages/Journal.tsx` | Create | Module 9: filled orders, local notes/tags, AI post-mortem |
| `frontend/src/__tests__/*` | Create | Vitest: api client, auth store, watchlist store, scanner templates |
| `frontend/nginx.conf` | Create | IP allowlist template + static serve + API/WS proxy |
| `frontend/Dockerfile` | Create | Node build stage → nginx |
| `infra/docker-compose.yml` | Modify | Optional `frontend` service |
| `e2e/dashboard.spec.mjs` | Create | Playwright smoke vs live stack (login → modules render) |
| `docs/phase6-summary.md` | Create | Phase 6 summary (post-implementation) |

---

### Task 1: Backend sentiment endpoint
- [ ] `GET /data/sentiment/{symbol}?days=30` — time, source, score, volume rows (JWT-protected, same style as siblings) + test

### Task 2: Scaffold + foundation
- [ ] Vite/TS/Tailwind scaffold; dev proxy for all backend prefixes (`/ws` with `ws: true`)
- [ ] Dark theme tokens (bg-zinc-950 base, green/red/yellow semantics), dense table styles
- [ ] `api/client.ts`: `api.get/post/del`, Bearer header from auth store, 401 → logout + redirect, typed errors
- [ ] `stores/auth.ts` (persist `token`), `Login.tsx` (form-encoded OAuth2 password flow), `ProtectedRoute`
- [ ] `Layout.tsx`: sidebar with the 9 modules, header symbol search, `/` focuses search, route highlighting
- [ ] `useQuotes(symbols)`: subscribe message, 1s pushes, exponential reconnect
- [ ] `CandleChart` (lightweight-charts, candles + volume, EMA toggle) and Recharts wrappers

### Task 3: The 9 modules (order: simplest-first)
- [ ] **Scanner** — score range sliders, regime note, limit; templates (High-Score Momentum, Oversold Quality, …) that pre-fill filters; results table linking to detail
- [ ] **Watchlist** — list CRUD (localStorage), symbol add/remove, live quote columns (bid/ask/spread), score column color-coded, link to detail
- [ ] **Overview** — SPY/QQQ/IWM cards (last close + 20d change from `/data/ohlcv`), VIX + DGS2/DGS10/DGS30 from `/data/macro`, sector ETF strip, AI daily brief card (expand/collapse, refresh)
- [ ] **StockDetail** — candles + volume with EMA9/21 overlay toggle, fundamentals table (last 4 quarters), sentiment timeline (new endpoint), AI trade-setup card (on-demand POST, renders structured fields), live quote via WS
- [ ] **Portfolio** — holdings table with P&L coloring, allocation donut (by market value), open orders, risk panel from `/execution/risk`; 503-aware empty state when broker unconfigured
- [ ] **Chat** — message thread (persisted), suggested prompts, Enter to send, renders assistant markdown-ish text
- [ ] **Backtester** — strategy dropdown from `/backtest/strategies` with param inputs, date range + config, run → metrics grid, approval checklist, equity + drawdown charts, trades table, optional Monte Carlo bands
- [ ] **Automation** — circuit-breaker status banner, halt/resume buttons, limits table, account gauges, orders grouped by strategy, close-all with typed confirmation
- [ ] **Journal** — filled orders from audit trail, per-trade notes/tags (localStorage), "AI post-mortem" button → `/ai/chat` with the trade JSON

### Task 4: Deployment infra
- [ ] `frontend/nginx.conf`: `allow <home-ip>; allow <vpn-ip>; deny all;` template, gzip static serve, proxy `/auth|/data|/ai|/backtest|/execution|/health` → backend, `/ws` with upgrade headers
- [ ] `frontend/Dockerfile` (node build → nginx:alpine) and compose service

### Task 5: Verification
- [ ] Vitest: api client (auth header, 401 logout), auth store, watchlist store, scanner template application
- [ ] `tsc --noEmit` + `vite build` clean; backend suite still green
- [ ] Playwright smoke against the live stack: login with a real user, assert Overview/Scanner/Backtester render real data, run a backtest through the UI
- [ ] `docs/phase6-summary.md`
