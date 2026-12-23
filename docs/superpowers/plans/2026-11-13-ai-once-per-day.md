# AI Once-Per-Day Generations Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Earnings playbook, daily brief and sector rotation become click-only; those three plus per-ticker trade setups are generated at most once per ET day and persisted in Postgres so the latest result is always shown.

**Architecture:** New `ai_generations` table (unique per kind/symbol/ET-date/language) behind a small helper module `app/core/ai_generations.py`. `/ai` routes read/write it instead of Redis caches; a Redis `SET NX` lock blocks concurrent duplicate generation. Three beat jobs and their toggles are removed; nightly `auto_trade_setups` reuses/saves rows.

**Tech Stack:** FastAPI, SQLAlchemy 2 (sync engine, `text()` SQL), Alembic, Celery beat, Redis, React + Vitest.

**Spec:** `docs/superpowers/specs/2026-11-13-ai-once-per-day-design.md`

## Global Constraints

- "Day" = `America/New_York` calendar date at generation time.
- Kinds (exact strings): `trade_setup`, `earnings_playbook`, `daily_brief`, `sector_rotation`.
- `symbol` is `''` (empty string, not NULL) for `daily_brief` / `sector_rotation`; upper-cased for per-ticker kinds.
- Language = `response_language(user_email)` (same as today's cache keys).
- Page-load (latest) reads never call the AI provider.
- Redis key `ai:trade_setups` (execution feed) is unchanged; `ai:setup:*`, `ai:earnings_playbook:*`, `ai:daily_brief:*`, `ai:sector_rotation:*` are no longer read or written.
- Never DELETE/TRUNCATE real DB data; tests run against the `_test` scratch DB (conftest) or mocks. DB-gated tests use the `db_ok` fixture.
- Shared worktree: stage files by name, never `git add -A`; never `git checkout -- <file>`. `backend/app/api/risk.py` has someone else's uncommitted change — don't stage it.
- Commit trailer per session reminder (`Co-Authored-By: Claude Opus 5.5 …`, `Claude-Session: …`).

## Review Focus

1. Generate clicked at 23:59 ET vs 00:01 ET → different days (UTC date would be wrong in the evening). Test pins ET boundary in Task 1.
2. Two Generate clicks in flight for the same ticker → exactly one provider call; second gets 409. Test in Task 2.
3. Provider call fails → no row saved, lock released, next click can retry. Test in Task 2.
4. Ticker case (`nvda` vs `NVDA`) → same row. Test in Task 2.
5. Nightly setups run after a user already generated that ticker today → no second call, `ai:trade_setups` still contains it. Test in Task 3.

---

### Task 1: `ai_generations` table + helper module

**Files:**
- Create: `backend/alembic/versions/a7b8c9d0e1f2_ai_generations.py` (revision `a7b8c9d0e1f2`, down_revision `7c4e91d2b8a3`)
- Create: `backend/app/models/ai_generation.py`
- Create: `backend/app/core/ai_generations.py`
- Test: `backend/tests/test_ai_generations.py`

**Interfaces:**
- Produces (all in `app.core.ai_generations`):
  - `Kind = Literal["trade_setup", "earnings_playbook", "daily_brief", "sector_rotation"]`
  - `et_today(now: datetime | None = None) -> date`
  - `get_today(kind: Kind, symbol: str, language: str) -> dict | None`
  - `get_latest(kind: Kind, symbol: str, language: str) -> dict | None`
  - `save(kind: Kind, symbol: str, language: str, payload: dict, source: str, user_email: str | None) -> dict`
    — `INSERT … ON CONFLICT (kind, symbol, trade_date, language) DO NOTHING`, then returns today's row (the racing winner's if conflict).
  - Row dict shape returned by all three: `{**payload, "generated_at": <iso str of created_at>, "generated_today": <trade_date == et_today()>}`
  - `class GenerationInProgress(Exception)`
  - `generation_lock(kind: Kind, symbol: str, language: str)` — context manager; `redis_client.set(f"ai:gen_lock:{kind}:{symbol}:{et_today()}:{language}", "1", nx=True, ex=300)`; raises `GenerationInProgress` if not acquired; deletes key in `finally`.
- Helper uses `app.core.database.sync_engine` and `app.core.redis_client.redis_client` (module-level imports so tests can patch `app.core.ai_generations.redis_client`).

Table columns exactly as in the spec table; unique constraint `uq_ai_generations_kind_symbol_date_lang`, index `ix_ai_generations_lookup (kind, symbol, language, created_at)`. Model registered in `backend/alembic/env.py` imports like the others.

- [ ] **Step 1: Write failing tests** (`db_ok` for DB ones; Redis mocked for lock)

```python
def test_et_today_uses_new_york_date():
    # 2026-11-14 03:30 UTC is still 2026-11-13 in New York (EST, UTC-5)
    assert et_today(datetime(2026, 11, 14, 3, 30, tzinfo=timezone.utc)) == date(2026, 11, 13)

def test_save_then_get_today_and_latest(db_ok):
    row = save("daily_brief", "", "en", {"brief": "# B"}, "http", "a@x.com")
    assert row["brief"] == "# B" and row["generated_today"] is True
    assert get_today("daily_brief", "", "en")["brief"] == "# B"
    assert get_latest("daily_brief", "", "en")["brief"] == "# B"
    assert get_today("daily_brief", "", "zh-TW") is None

def test_save_conflict_returns_existing_row(db_ok):
    save("trade_setup", "NVDA", "en", {"setup": {"thesis": "first"}}, "http", None)
    row = save("trade_setup", "NVDA", "en", {"setup": {"thesis": "second"}}, "http", None)
    assert row["setup"]["thesis"] == "first"

def test_get_latest_returns_older_day_with_generated_today_false(db_ok):
    # insert a row with trade_date = et_today() - 1 via raw SQL
    ...
    row = get_latest("earnings_playbook", "AAPL", "en")
    assert row["generated_today"] is False and get_today("earnings_playbook", "AAPL", "en") is None

def test_generation_lock_raises_when_held(mocker):
    redis = mocker.patch("app.core.ai_generations.redis_client")
    redis.set.return_value = None
    with pytest.raises(GenerationInProgress):
        with generation_lock("daily_brief", "", "en"):
            pass

def test_generation_lock_releases_on_exception(mocker):
    redis = mocker.patch("app.core.ai_generations.redis_client")
    redis.set.return_value = True
    with pytest.raises(ValueError):
        with generation_lock("daily_brief", "", "en"):
            raise ValueError
    redis.delete.assert_called_once()
```

DB tests clean up only their own rows in the scratch DB (`DELETE FROM ai_generations WHERE …` in a fixture — scratch DB only, asserted by the conftest `_test` suffix).

- [ ] **Step 2:** `cd backend && .venv/bin/pytest tests/test_ai_generations.py -v` → FAIL (ImportError).
- [ ] **Step 3:** Write migration, model, helper per Interfaces. ET date via `zoneinfo.ZoneInfo("America/New_York")`; `save` passes `trade_date=et_today()` explicitly (not a DB default).
- [ ] **Step 4:** Re-run → PASS (DB tests must PASS, not SKIP — see Task 5 note on local Postgres).
- [ ] **Step 5:** Commit migration, model, env.py, helper, test.

---

### Task 2: `/ai` routes use `ai_generations`

**Files:**
- Modify: `backend/app/api/ai.py` (trade_setup, daily_brief, earnings_playbook, sector_rotation; add two GETs; drop `_SETUP_TTL`, `_PLAYBOOK_TTL`, `_cached_or_none`, `_localized_cache_key` if unused afterwards)
- Modify: `backend/tests/test_ai_api.py`

**Interfaces:**
- Consumes: Task 1 helper (import as `from app.core import ai_generations`; tests patch `app.api.ai.ai_generations`).
- Produces (HTTP):
  - `POST /ai/trade-setup {symbol}` → today's row if exists (no provider call), else generate + `save` → `{"symbol", "setup", "context", "prompt_version", "generated_at", "generated_today": true}`. 404 when no price (only on generate path).
  - `GET /ai/trade-setup/{symbol}` → `get_latest` or `{"symbol", "setup": null, "generated_today": false}`.
  - `POST /ai/earnings-playbook {symbol}` / `GET /ai/earnings-playbook/{symbol}` → same pattern, field `playbook`.
  - `GET /ai/daily-brief` (no refresh) → latest or `{"brief": null, "generated_today": false}`; `?refresh=true` → today's or generate. Field `brief`.
  - `GET /ai/sector-rotation` same, field `report`.
  - `GenerationInProgress` → HTTP 409 `"Already generating — try again shortly"`.
- Order inside generate path: `get_today` → if hit return → `with generation_lock(...)`: `get_today` again (lost race) → provider call → `save` → return.

- [ ] **Step 1: Rewrite/replace the Redis-cache tests** with (using `ai_mocks` + a mocked `ai_generations`):
  - `test_trade_setup_returns_today_row_without_calling_provider` — `get_today` returns row → `analyst.get_trade_setup.assert_not_called()`, body has `generated_today: True`.
  - `test_trade_setup_generates_and_saves_when_none_today` — `get_today` None → called once; `save` called with `("trade_setup", "NVDA", "en", …, "http", "test@example.com")`.
  - `test_trade_setup_lowercase_symbol_normalized` — POST `{"symbol": "nvda"}` → `get_today` called with `"NVDA"`.
  - `test_trade_setup_latest_get_never_calls_provider` — GET `/ai/trade-setup/NVDA` with latest None → `{"setup": None, "generated_today": False}`, provider not called.
  - `test_concurrent_generate_returns_409` — `generation_lock` raises `GenerationInProgress` → 409.
  - `test_provider_failure_saves_nothing` — analyst raises API error → 502, `save.assert_not_called()`.
  - Same today/generate/latest trio for earnings playbook, daily brief, sector rotation.
  - Keep existing 503/502/429/chat/portfolio tests passing (adjust their mocks for `ai_generations` where they hit these routes).
- [ ] **Step 2:** `.venv/bin/pytest tests/test_ai_api.py -v` → new tests FAIL.
- [ ] **Step 3:** Implement per Interfaces.
- [ ] **Step 4:** Re-run → PASS.
- [ ] **Step 5:** Commit `backend/app/api/ai.py backend/tests/test_ai_api.py`.

---

### Task 3: Remove three scheduled jobs; nightly setups reuse/save rows

**Files:**
- Modify: `backend/app/worker.py` (delete beat entries `premarket-daily-brief`, `earnings-playbooks`, `weekly-sector-rotation`)
- Modify: `backend/app/tasks/ai_tasks.py` (delete `premarket_daily_brief`, `earnings_playbooks`, `weekly_sector_rotation`, `PLAYBOOK_WINDOW_DAYS`, `PLAYBOOK_CAP`, their `_JOB_ENABLED_KEYS` entries; update module docstring; `auto_trade_setups` change below)
- Modify: `backend/tests/test_ai_tasks.py`
- Check: `backend/app/models/market.py:124` docstring mentions earnings_playbooks — update the example wording only if it's now false.

**Interfaces:**
- Consumes: Task 1 `get_today`, `save`.
- `auto_trade_setups` per selected symbol: `row = get_today("trade_setup", symbol, lang)`; if row → use `row["setup"]` (no provider call); else generate and `save("trade_setup", symbol, lang, {"setup", "context", "prompt_version"}, source, email)`. `lang = response_language(user_email if manual else None)`. Still writes `ai:trade_setups` with the same payload shape as today.

- [ ] **Step 1: Tests**
  - Replace `test_ai_beat_schedule_entries`: beat has `auto-trade-setups`, and none of `premarket-daily-brief`, `earnings-playbooks`, `weekly-sector-rotation`.
  - `test_ai_tasks_registered`: removed task names absent, `auto_trade_setups` present.
  - `test_auto_trade_setups_reuses_today_row` — `get_today` returns row for NVDA → `analyst.get_trade_setup` not called for NVDA; `ai:trade_setups` payload contains NVDA with that setup.
  - `test_auto_trade_setups_saves_new_rows` — `get_today` None → `save` called with kind `trade_setup`, source `celery_beat`.
  - Delete tests for the removed tasks (`test_earnings_playbooks_*`, `test_premarket_daily_brief_*`); keep `_ai_ready` tests, retargeted to `auto_trade_setups`.
- [ ] **Step 2:** `.venv/bin/pytest tests/test_ai_tasks.py -v` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** PASS.
- [ ] **Step 5:** Commit.

---

### Task 4: Remove the three job toggles / Run-now entries

**Files:**
- Modify: `backend/app/core/config.py` (drop `AI_JOB_DAILY_BRIEF_ENABLED`, `AI_JOB_EARNINGS_PLAYBOOKS_ENABLED`, `AI_JOB_SECTOR_ROTATION_ENABLED`)
- Modify: `backend/app/core/system_settings.py:24-26` (same keys)
- Modify: `backend/app/api/system_settings.py` (`_AI_JOB_KEYS`, `SettingKey`, `_AI_JOBS`, `AiJobName` → keep only `auto_trade_setups`, `weekly_digest`; fix "5 scheduled AI jobs" docstring)
- Modify: `backend/tests/test_system_settings.py`
- Modify: `frontend/src/components/settings/ScheduledJobsPanel.tsx` (AI_JOBS list → two entries; i18nKey union; "5" comment)
- Modify: `frontend/src/i18n/en.ts`, `frontend/src/i18n/zh-TW.ts`, `frontend/src/i18n/types.ts` if keyed there (remove `dailyBrief`/`earningsPlaybooks`/`sectorRotation` job labels in the scheduled-jobs section; hint text at en.ts:819 stays accurate)
- Modify: `frontend/src/__tests__/Settings.test.tsx`

Existing `system_settings` DB rows for removed keys are left alone (no migration deleting them). Confirm the settings resolver tolerates unknown stored keys (grep how rows are loaded); if it would crash on an unknown key, filter instead of deleting.

- [ ] **Step 1: Tests** — `test_run_ai_job_rejects_removed_jobs`: POST `/settings/system/ai-jobs/daily_brief/run` → 422; Settings.test: scheduled-jobs card shows exactly the auto-trade-setups and weekly-digest rows.
- [ ] **Step 2:** `.venv/bin/pytest tests/test_system_settings.py -v` and `cd frontend && npx vitest run src/__tests__/Settings.test.tsx` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Both PASS; `npx tsc --noEmit` clean.
- [ ] **Step 5:** Commit.

---

### Task 5: Frontend panels show latest, button disabled when generated today

**Files:**
- Modify: `frontend/src/api/types.ts` (`DailyBrief`, `SectorRotationResponse`, `EarningsPlaybookResponse`, `TradeSetupResponse`: drop `cached`, add `generated_at?: string; generated_today?: boolean`; `setup`/`playbook` become nullable)
- Modify: `frontend/src/components/stock/AiTradeSetupPanel.tsx`, `EarningsPlaybookPanel.tsx` (GET `/ai/trade-setup/${sym}` / `/ai/earnings-playbook/${sym}` on mount and when `sym` changes, quiet on failure; render via existing markup + `AsOfFooter`; remove cached notes)
- Modify: `frontend/src/pages/Overview.tsx` (brief + rotation buttons disabled and labelled "Generated today" when `generated_today`)
- Modify: `frontend/src/i18n/en.ts`, `zh-TW.ts`: add `generatedToday` ("Generated today" / "今日已產生") where the panels read strings; remove `cachedNote`, `playbookCachedNote` and the `regenerate` usage if now unused.
- Test: `frontend/src/__tests__/StockDetail.test.tsx`, add Overview cases to the existing Overview test file if present, else to a new `frontend/src/__tests__/OverviewAi.test.tsx`

- [ ] **Step 1: Tests**
  - StockDetail: on mount `mockGet` called with `/ai/earnings-playbook/AAPL` and `/ai/trade-setup/AAPL`; `mockPost` NOT called on mount (keep the existing no-auto-fire assertion).
  - Latest with `generated_today: true` → Generate button disabled with text "Generated today".
  - Latest with `generated_today: false` and content → content rendered, button enabled "Generate".
  - Overview: daily brief response `generated_today: true` → its button disabled "Generated today".
- [ ] **Step 2:** `cd frontend && npx vitest run` → new tests FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** `npx vitest run` PASS; `npx tsc --noEmit` and `npm run lint` clean.
- [ ] **Step 5:** Commit.

---

### Task 6: Full verification

- [ ] Local Postgres must be reachable so `db_ok` tests run (it was down 2026-11-13: nothing on :5433). If still down, ask the user how they start the dev DB — do not report DB tests as passing if they skipped.
- [ ] `cd backend && .venv/bin/pytest -q` → all pass; note any pre-existing failures separately.
- [ ] `cd backend && .venv/bin/alembic upgrade head` against the scratch DB happens via conftest; also confirm `alembic heads` shows single head `a7b8c9d0e1f2`.
- [ ] `cd frontend && npx vitest run && npx tsc --noEmit && npm run lint`.
- [ ] `grep -rn "ai:daily_brief\|ai:sector_rotation\|ai:earnings_playbook\|ai:setup:" backend/app frontend/src` → no hits.
- [ ] Deploy is out of scope; report to user and offer it (droplet procedure in memory; migration must run there).
