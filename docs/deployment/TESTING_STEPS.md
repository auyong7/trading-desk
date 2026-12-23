# Testing Guide

Step-by-step guide to verifying the platform, from a single unit test to a full manual QA pass. Assumes you already have a local stack running — see [`DEPLOY_LOCALHOST.md`](DEPLOY_LOCALHOST.md) if not.

## 1. Backend — pytest

```bash
cd backend
pytest tests/ -x --tb=short -q
```

- 55+ test files, one per backend module (`test_indicators.py`, `test_execution_risk_gate.py`, `test_journal_builder.py`, `test_wash_sale.py`, and so on) plus API-level tests (`test_*_api.py`) and `test_ci_smoke.py` / `test_migrations.py` for infra sanity.
- Needs TimescaleDB + Redis reachable via the `DATABASE_URL`/`REDIS_URL` in `backend/.env`. Tests that depend on infra skip cleanly (not fail) if it's unavailable — a run with 0 infra will still show mostly-green with skips.
- All tests use frozen fixtures (`tests/conftest.py`, `tests/backtest_fixtures.py`) — **no live API calls**, so they're safe to run without real provider keys.

Run a subset while iterating on one area:
```bash
pytest tests/test_execution_risk_gate.py -v          # single file
pytest tests/ -k "risk" -v                            # by keyword
pytest tests/ -x --tb=short -q --lf                    # only last-failed
```

Expected baseline (per `docs/PLATFORM_STATUS.md`, live stack): **319 passed, 0 failed**.

## 2. Frontend — Vitest + typecheck + build

```bash
cd frontend
npm test           # vitest unit tests — client, scanner, stores
npm run build      # tsc --noEmit, then production Vite build
```

- `npm test` covers `src/__tests__/`: API client behavior, scanner logic, Zustand store persistence. Vitest excludes `e2e/**`.
- `npm run build` is the fastest way to catch type errors across the whole SPA — run it before any PR that touches `frontend/src`.

Expected baseline: **15 unit tests passing**, clean typecheck + build (no errors).

## 3. Browser E2E — Playwright

Requires a **live stack**: vite dev server on `:5173` (or the full Docker frontend) proxying to FastAPI on `:8000`, with TimescaleDB/Redis up, and a registered user.

```bash
cd frontend
E2E_EMAIL=you@example.com E2E_PASSWORD=yourpassword node e2e/dashboard.spec.mjs
```

No default credentials are baked in by design — you must supply `E2E_EMAIL`/`E2E_PASSWORD` for an account you've already registered (see [`DEPLOY_LOCALHOST.md`](DEPLOY_LOCALHOST.md#5-create-your-account)).

What it checks, in order:
1. Unauthenticated hit on `/scanner` redirects to login
2. Login succeeds, Overview renders live index data (SPY price)
3. Scanner runs a real screener query against the API
4. Backtester completes a full run through the UI
5. Automation page shows circuit-breaker status and can halt/resume
6. Watchlist: local store + live quote table
7. AI Chat page degrades cleanly without an `ANTHROPIC_API_KEY`
8. Risk widget + stress tools degrade cleanly
9. Journal renders closed trades + analytics off `/analytics`

Expected baseline: **19/19 checks passing**. A non-zero exit code means at least one check failed — the script prints `✓`/`✗` per check with details.

If Playwright can't find a browser, set `CHROMIUM_PATH` to a pre-installed Chromium binary (defaults to `/opt/pw-browsers/chromium`).

## 4. CI

`.github/workflows/ci.yml` runs on every push/PR to `master`: spins up TimescaleDB + Redis service containers, applies Alembic migrations, then runs the full backend `pytest` suite with dummy provider keys (`test_key`). Frontend checks and the Playwright E2E are not currently wired into CI — run them locally before merging UI changes.

## 5. Manual QA checklist

Use this after any change that touches the dashboard or a full request path the automated suites don't exercise end-to-end (e.g. a new provider key configured, a new Celery task). Run against a stack with `ANTHROPIC_API_KEY` and `ALPACA_API_KEY` (paper) set so AI/execution paths are live rather than 503.

**Auth**
- [ ] Register a new account (if `REGISTRATION_ENABLED=true`), log in, log out
- [ ] Hitting a protected route while logged out redirects to `/login`
- [ ] Session survives a page refresh; expires/logs-out cleanly after JWT expiry

**Overview**
- [ ] Index snapshot (SPY) shows a live price
- [ ] Portfolio-vs-SPY chart renders once `equity_snapshots` has data (requires the risk monitor to have run at least once with a broker configured)

**Scanner**
- [ ] Screener query returns results with score bounds applied
- [ ] Clicking a result opens the stock detail / chart page

**Chart (Stock Detail)**
- [ ] Candles render via lightweight-charts for a valid symbol
- [ ] Timeframe/indicator controls (if present) update the chart

**Backtester**
- [ ] Configure a strategy, run a backtest, see metrics + equity curve
- [ ] Walk-forward and Monte Carlo options run without error
- [ ] Approval checklist reflects the [Section 7.4](../WallStreet_Trading_Platform_Plan.md#74-backtesting-standards) gates

**Portfolio / Automation**
- [ ] Live positions (if broker configured) match Alpaca's paper account
- [ ] Circuit-breaker status displays correctly; halt and resume both work
- [ ] Order audit trail shows recent status transitions

**Risk**
- [ ] VaR/CVaR/beta/concentration figures populate
- [ ] Stress-test scenarios run and return beta-scaled shock estimates
- [ ] AI hedge recommendations render as advisory text (never auto-executed)

**Journal**
- [ ] Closed trades list matches recent fills
- [ ] Dimension slicer (strategy/symbol/cap tier/regime/etc.) filters correctly
- [ ] Edge report and wash-sale card populate; Form 8949 CSV export downloads
- [ ] Weekly digest card shows the latest Sunday digest (or "none yet" cleanly)

**Watchlist**
- [ ] Add/remove symbols persists across refresh (localStorage)
- [ ] Live quotes update over the WebSocket

**AI Chat**
- [ ] Chat responds with `ANTHROPIC_API_KEY` set
- [ ] Page degrades cleanly (clear message, no crash) without the key

**Cross-cutting**
- [ ] New API prefixes are reachable through both the vite dev proxy (`frontend/vite.config.ts`) and nginx (`frontend/nginx.conf`) — this has broken SPA routing twice before, see `docs/PLATFORM_STATUS.md` Phase 6 notes
- [ ] `/health` and `/health/data` (needs a bearer token) return `ok` for all subsystems

## Next steps

Once tests are green locally, see [`DEPLOY_DIGITALOCEAN.md`](DEPLOY_DIGITALOCEAN.md) for production deploy, and the [go-live checklist](../PLATFORM_STATUS.md#go-live-checklist-unchanged-from-phase-5-section-87) in `PLATFORM_STATUS.md` before connecting real capital.
