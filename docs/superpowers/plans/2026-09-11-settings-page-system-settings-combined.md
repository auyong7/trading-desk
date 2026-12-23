# Settings Page: Avatar, Change Password, Sessions, DB-Driven System Settings — Combined Plan & Results

**Status: ✅ Implemented, reviewed, and merged to `master` (2026-09-11).**

Source docs (this file merges them — originals kept for the full step-by-step spec):
- `2026-09-11-settings-page-system-settings.md` — full 15-task implementation plan
- `2026-09-11-settings-page-system-settings-results.md` — what shipped, verification, follow-ups

Built via Subagent-Driven Development: 15 tasks, fresh implementer + task review per task, plus a final whole-branch review (Opus) that found 2 Critical + 5 Important issues, all fixed and re-reviewed clean, plus one more test-isolation bug found and fixed post-merge. 22 commits total, merged to `master` as a fast-forward.

## Goal & architecture

Build a working Settings page (avatar upload, change password, "log out of all other sessions") and move six operational values — `ANTHROPIC_API_KEY`, `AI_RATE_LIMIT_PER_MINUTE`, `AUTO_EXECUTE_AI_SETUPS`, `ALPACA_API_KEY`, `ALPACA_SECRET_KEY`, `ALPACA_PAPER` — from `.env`-only configuration to an encrypted, database-backed store editable at runtime from that same page.

FastAPI + SQLAlchemy backend, one Alembic migration adding `users.avatar_path` and a `system_settings` table; a Fernet-encrypted resolver (`get_effective_setting`) that every consumer of those six values reads instead of `settings.X` directly, falling back to the env value only when no DB row exists yet. React/zustand frontend gets a `profile` slice (avatar, loaded via `GET /auth/me`) and an extended `Settings.tsx` with four new sections.

Deliberately deferred (per the plan's Roadmap, not built here): self-serve registration, email verification, forgot-password, and any admin/role concept — see Todo items below.

## Task checklist (all shipped)

- [x] **Task 1** — Encrypted settings storage: Fernet module (`backend/app/core/encryption.py`) + `SETTINGS_ENCRYPTION_KEY` config
- [x] **Task 2** — Migration: `users.avatar_path` + `system_settings` table (`backend/alembic/versions/e7f8a9b0c1d2_*.py`)
- [x] **Task 3** — Settings resolver: `get_effective_setting`/`_bool`/`_int` (`backend/app/core/system_settings.py`)
- [x] **Task 4** — Session reverse-index: `revoke_all_sessions`, `get_refresh_jti` (`backend/app/core/auth.py`)
- [x] **Task 5** — `deps.py` + `POST /auth/change-password` + `POST /auth/logout-others`
- [x] **Task 6** — `GET /auth/me` + avatar upload/delete endpoints + `/uploads` static mount
- [x] **Task 7** — System Settings API router: `GET/PUT/DELETE /settings/system(/{key})`
- [x] **Task 8** — Wire resolver into broker/execution (`execution/broker.py`, `execution/circuit_breaker.py`, `app/api/execution.py`, `app/tasks/execution_tasks.py`)
- [x] **Task 9** — Wire resolver into the AI layer (`ai/claude_client.py`, `app/api/ai.py`) + retire the six `.env` entries
- [x] **Task 10** — Frontend: `profile` in the auth store + `ProtectedRoute` wiring
- [x] **Task 11** — Frontend: avatar image in `AccountMenu`
- [x] **Task 12** — Frontend: avatar upload widget in Settings
- [x] **Task 13** — Frontend: change-password form
- [x] **Task 14** — Frontend: "log out of all other sessions"
- [x] **Task 15** — Frontend: System Settings panel
- [x] **Final whole-branch review (Opus)** — 2 Critical + 5 Important issues found, all fixed, re-reviewed clean
- [x] **Post-merge fix** — one additional test-isolation bug found and fixed

## Verification (as shipped, 2026-09-11)

- Backend: 74/74 pass on the scoped suite covering every file this work touched. Full bare suite: 715/725 (10 known pre-existing failures, see Bug #1 below — nothing new).
- Frontend: 98/104 (6 known pre-existing `Trade.test.tsx` failures, see Bug #2 below — nothing new). `npx tsc --noEmit` clean.
- Final review traced `ALPACA_SECRET_KEY` end-to-end (UI save → encryption → broker use), confirmed it never appears in a log/response/error. Verified the session-revocation `except_jti` comparison works correctly under `decode_responses=True`.
- Manual: `/settings/system` and `/uploads` routing verified by direct inspection of `vite.config.ts`/`nginx.conf` regex/location-block specificity.

## Verification (after fixing items 1–17, 2026-09-12)

- Backend: full bare `pytest` suite — **747/747 pass**, run 3 times consecutively with no flakiness (the item-14 cache and item-15 sub-second `iat` timing were both specifically stress-tested this way).
- Frontend: **106/106 pass** (`npx vitest run`), `npx tsc --noEmit` clean.
- Migration `f1a2b3c4d5e6_add_user_is_admin` applied to the dev database; confirmed the earliest-registered real user was promoted to `is_admin=true` and no other row was.
- Housekeeping (unrelated to the fixes, done at the user's request during this session): deleted 1,259 `@example.com` test-artifact rows from the `users` table accumulated by repeated test runs — confirmed no foreign keys reference `users.id` before deleting; the real account and its `is_admin` flag were untouched.

## Outstanding items — Todo / Bug / Issue tracker

Each item below is tagged **[BUG]** (something behaves wrong today), **[ISSUE]** (a code smell / minor risk, not wrong per se), or **[TODO]** (deferred/roadmap work, not started), followed by the concrete remediation fix. **Items 1–17 were fixed on 2026-09-12** (see ✅ FIXED lines); items 18–21 remain future roadmap work.

### Cross-cutting, pre-existing

1. **[BUG] ✅ FIXED — `app.dependency_overrides[get_current_user]` leaks across ~10 backend test files**, causing 10 false failures in a bare full `pytest` run (`test_avatar_upload.py`, `test_change_password.py`, `test_sessions.py`, `test_system_settings.py` — the 4 files whose tests need the caller's *real* identity, tripped up by module-level overrides set in `test_ai_api.py`, `test_data_api.py`, `test_execution_api.py`, `test_analytics_api.py`, `test_backtest_api.py`, `test_watchlists.py`, `test_watch_alerts.py`, `test_mtf.py`, `test_risk_api.py`, `test_scan_templates.py`).
   **Remediation:** converted each of the 10 files' module-level override to an autouse `yield`-based fixture that reverts `app.dependency_overrides[get_current_user]` after each test. Bare `pytest` now runs 738/738 clean (later 747/747 as more fixes landed).

2. **[BUG] ✅ FIXED — 6 pre-existing failures in `frontend/src/__tests__/Trade.test.tsx`** — a `getByLabelText`/qty-field selector issue. Confirmed present on `master` before this work; unrelated to anything this work touched.
   **Remediation:** the "Qty" label's accessible name was being swallowed by testing-library's label-text extraction because the label text lived inside a nested `<button>` (the `Glossy` tooltip trigger). Added an explicit `aria-label="Qty"` on both `#trade-qty` and `#trade-sell-qty` inputs in `Trade.tsx`, which also matches real assistive-tech behavior more reliably. All 11 tests in the file now pass.

### Minor, deferred during review (none load-bearing)

3. **[ISSUE] ✅ FIXED — Unused `monkeypatch` fixture parameter** in two tests in `test_system_settings_resolver.py` (cosmetic, left over from a mechanical edit).
   **Remediation:** dropped the unused `monkeypatch` parameter from both test signatures.

4. **[BUG] ✅ FIXED — `get_effective_int`'s env-fallback can raise `ValueError`** on a malformed `.env` string for `AI_RATE_LIMIT_PER_MINUTE`. Mostly closed now that the PUT endpoint validates int values at write time, but a directly-malformed `.env` value still hits this.
   **Remediation:** wrapped the env-fallback in its own `try/except (TypeError, ValueError)` returning `0`. New test: `test_effective_int_falls_back_to_zero_on_malformed_env`.

5. **[ISSUE] ✅ FIXED — Avatar upload trusts client-supplied `Content-Type`** (no magic-byte sniffing) and reads the whole file into memory before checking the 2MB cap. Low-risk at the current limit.
   **Remediation:** added `_matches_declared_image_type()` magic-byte checks (PNG/JPEG/WebP signatures) and switched to a chunked read loop that aborts with 413 as soon as the cap is exceeded, instead of buffering the whole body first. New test: `test_upload_avatar_rejects_content_not_matching_declared_type`.

6. **[ISSUE] ✅ FIXED — `test_paper_flag_comes_from_settings` has a stale name** — it now exercises the DB-miss→env-fallback path through the resolver, not a direct settings read.
   **Remediation:** renamed to `test_paper_flag_falls_back_to_env_when_no_db_row` with an explanatory docstring.

7. **[ISSUE] ✅ FIXED — "configured" (a DB row exists) is conflated with "value is non-empty"** in `system_settings.py`'s `_status()` — the Clear button's disabled state relies on this. Mostly closed by the empty-string-rejected-on-PUT fix; the conflation in the response shape remains.
   **Remediation:** added a distinct `has_db_row: bool` field to `SettingStatus`; the frontend's Clear button now disables on `!s.has_db_row` instead of `!s.configured`. New test: `test_has_db_row_distinct_from_configured_via_env_fallback`.

8. **[TODO] ✅ FIXED — `Settings.tsx` shows seams from being built incrementally across 4 tasks** — avatar/password use a boolean `success` flag, sessions uses a string `message`, System Settings has no success feedback at all (just an implicit re-render after save).
   **Remediation:** introduced a shared `Feedback = {status: 'idle'|'success'|'error', message?: string}` type and migrated avatar, change-password, sessions, and per-row System Settings save/clear to it — including adding "Saved"/"Cleared" feedback to System Settings, which previously had none.

9. **[ISSUE] ✅ FIXED — `SECRET_KEYS` is duplicated** as a constant in both `Settings.tsx` (frontend) and `_SECRET_KEYS` in `system_settings.py` (backend).
   **Remediation:** dropped the frontend constant; secrecy is now derived as `s.value === null` (a secret key's API response always has `value: null`, never the backend's list).

10. **[ISSUE] ✅ FIXED — `update_setting()` opens a nested `Session`** (via `_status()` → `get_effective_setting()`) inside an already-open transaction on the same engine. Works fine today, minor smell.
    **Remediation:** `_status()` now takes an optional `effective` value; `update_setting()` decrypts the row it just wrote directly instead of calling `get_effective_setting()` again, and the status is built after the `with Session` block closes.

11. **[BUG] ✅ FIXED — Secret values (API keys) are entered in a plain `<input type="text">`**, visible on-screen while typing — not masked like a password field.
    **Remediation:** secret-key rows now render `<input type="password">` with a Show/Hide toggle button (`revealKeys` state) in `Settings.tsx`.

12. **[BUG] ✅ FIXED — Avatar URLs have no cache-busting query param** — a same-extension re-upload reuses the identical URL, so a browser may show a stale cached image until a hard refresh.
    **Remediation:** added `_avatar_url()` helper that appends `?v=<file mtime>` to the URL, used by both the upload response and `GET /auth/me`. New test: `test_reupload_changes_avatar_url_for_cache_busting`.

13. **[ISSUE] ✅ FIXED — A malformed `PUT /settings/system/{key}` body's 422 error echoes the submitted value back** in the response body (pydantic's default behavior). Low severity — only visible to the same caller who sent it.
    **Remediation:** added a `RequestValidationError` handler in `main.py`, scoped to `/settings/system` paths, that strips each error's `input` field before returning; every other route keeps FastAPI's default handler. New tests: `test_put_rejects_unknown_key` (extended), `test_put_rejects_malformed_body_without_echoing_it`.

### Explicitly-deferred, larger/structural

14. **[TODO] ✅ FIXED — No caching on the settings resolver.** Every `get_effective_setting`/`_bool`/`_int` call opens a fresh DB session, runs a SELECT, and Fernet-decrypts. Placing one order currently costs ~7 DB round-trips.
    **Remediation:** added a 5-second in-process TTL cache in `get_effective_setting()`, with `invalidate_effective_setting_cache(key)` called from `update_setting()`/`clear_setting()`. Tests that write `system_settings` rows directly (bypassing the API) were updated to invalidate the cache too, plus an autouse `_clear_settings_cache` fixture in `conftest.py` resets it around every test. New test: `test_get_effective_setting_caches_briefly`.

15. **[BUG] ✅ FIXED — Access tokens are not revoked by "change password" or "log out of all other sessions."** JWT access tokens are stateless with an 8-hour lifetime; `revoke_all_sessions` only handles refresh tokens. A stolen/leaked access token keeps working for up to 8h after either action. Pre-existing architecture; the final review only softened the UI copy ("will be signed out within 8 hours" instead of "were logged out").
    **Remediation:** added `iat` (issued-at, sub-second precision) to every token and a per-user `sessions_valid_after` Redis key, set via `invalidate_sessions_before_now(email)` and called from both `change-password` and `logout-others`; `decode_token` rejects any access token with `iat` before that cutoff. The current tab's own (now-invalidated) access token is transparently replaced by the frontend's existing silent-refresh-and-retry logic. UI copy updated to "have been signed out" (immediate, not "within 8 hours"). New tests: `test_change_password_invalidates_access_tokens_immediately`, extended `test_logout_others_endpoint`.

16. **[TODO] ✅ FIXED — The System Settings panel has no admin/role gate.** Any authenticated user can currently read/write all 6 platform-wide settings, including real trading credentials and the paper/live toggle. Fine today (effectively single-account), but **must** be gated before Phase 3 opens registration to multiple people.
    **Remediation:** added `users.is_admin` (migration `f1a2b3c4d5e6`, backfilled by promoting whoever registered first), a `get_current_admin_user` dependency gating the whole `system_settings` router, auto-promotion of the very first self-registered user on a fresh install (`/auth/register`), and an `is_admin` field on `GET /auth/me` / the frontend `profile` — `Settings.tsx` now only renders `SystemSettingsPanel` when `profile.is_admin`. New tests: `test_non_admin_forbidden_from_reading_or_writing`, `test_register_new_user_is_not_admin_by_default`. This turned out to be a live gap, not just a future-phase concern — `/auth/register` was already reachable whenever `REGISTRATION_ENABLED=true`.

17. **[TODO] ✅ FIXED — `AUTO_EXECUTE_AI_SETUPS`'s DB-backed fallback default has no UI control.** Its *live* Redis override has a dedicated toggle (`/execution/auto-execute`, unchanged), but the DB row that acts as the fallback-when-no-override-set is excluded from the generic panel by design and currently only changeable via direct SQL.
    **Remediation:** added a second, clearly-labeled "Fallback default" toggle directly below the existing live toggle in `Settings.tsx`, backed by `PUT /settings/system/AUTO_EXECUTE_AI_SETUPS`. New test: `test toggles the AUTO_EXECUTE_AI_SETUPS fallback default via /settings/system`.

### Roadmap (not built, not started)

18. **[TODO] Phase 2:** retrofit `watchlists`/`watch_alerts`/`chat_messages` from a denormalized `user_email` string column to a real `user_id` FK.
    **Remediation:** schema migration adding `user_id` FK columns, backfill from `user_email`, update all three models' query sites, then drop the string column.

19. **[TODO] Phase 3:** self-serve registration, email verification, forgot-password, plus per-user broker account connections (each user brings their own encrypted Alpaca credentials; requires refactoring `AlpacaBroker` from a process-wide singleton to a per-user instantiation).
    **Remediation:** build registration/verification/reset-password flows first, then land the admin gate (Todo #16), then refactor `AlpacaBroker` to be instantiated per-user with per-user encrypted credentials.

20. **[TODO] Phase 4:** migrate `orders`/`trades`/`equity_snapshots`/risk/circuit-breaker/backtest/journal to per-user, and rewrite the Celery tasks that currently assume one global account to loop over active users.
    **Remediation:** add `user_id` to each of those tables, then rewrite the relevant Celery tasks to iterate over active users instead of assuming a single global account.

21. **[TODO] Phase 5:** per-user risk-limit configuration.
    **Remediation:** extend the risk-limits model/config to be keyed by `user_id`, sourced through the same DB-backed settings pattern established in this phase.

## Files changed (highlights)

New: `backend/app/core/{encryption,system_settings,deps}.py`, `backend/app/api/system_settings.py`, `backend/app/models/system_setting.py`, `backend/alembic/versions/e7f8a9b0c1d2_*.py`, 8 new backend test files, `frontend/src/__tests__/{Settings,authStore}.test.*`

Modified: `backend/app/core/auth.py`, `backend/app/api/auth.py`, `backend/execution/{broker,circuit_breaker}.py`, `backend/app/api/execution.py`, `backend/app/tasks/execution_tasks.py`, `backend/ai/claude_client.py`, `backend/app/api/ai.py`, `backend/ingest/alpaca_websocket.py`, `backend/app/main.py`, `frontend/src/pages/Settings.tsx`, `frontend/src/components/{AccountMenu,ProtectedRoute}.tsx`, `frontend/src/stores/auth.ts`, `frontend/src/api/client.ts`, `frontend/vite.config.ts`, `frontend/nginx.conf`, `infra/docker-compose.prod.yml`, `docs/deployment/DEPLOY_DIGITALOCEAN.md`, `.env.example`, i18n files.
