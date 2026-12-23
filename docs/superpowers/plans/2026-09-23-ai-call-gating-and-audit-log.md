# AI calls: button-only triggering + audit log + scheduled-job controls

## Context

Every AI-backed frontend action (trade-setup, earnings-playbook, hedge-recommendations, chat, post-mortem, and the `?refresh=true` variants of daily-brief/sector-rotation/digest) is already gated behind an explicit button click — verified across `StockDetail.tsx`, `Portfolio.tsx`, `Chat.tsx`, `Journal.tsx`, `Overview.tsx`.

However, investigation turned up a real bug that violates the user's stated goal: the plain (non-`refresh`) GET routes — `GET /ai/daily-brief`, `GET /ai/sector-rotation`, `GET /analytics/digest` — fall through to a **live Anthropic API call** on a Redis cache miss, and these routes are called automatically on component mount (`Overview.tsx`, `Journal.tsx`), with `Overview.tsx` additionally re-polling them every 60 minutes. So simply opening the Overview or Journal page, with an empty/expired cache, silently spends a real Claude call with zero user action. This needs a real fix, not just relocation of existing button-gated calls.

Separately, 5 Celery-beat cron jobs (`premarket_daily_brief`, `auto_trade_setups`, `earnings_playbooks`, `weekly_sector_rotation`, `weekly_performance_digest`) call Claude automatically on a schedule, independent of any HTTP request. Per the user's decision, these are **not** being disabled — instead each gets an on/off toggle plus a manual "generate now" trigger, surfaced in a new Settings page section, with their cadence (daily vs weekly) labeled.

Finally, every Anthropic call anywhere in the app (button-triggered, cache-miss-refresh, scheduled, or manually-forced) must be written to a new audit table: timestamp, method, model, request data, full response data, triggering user (null for unattended runs), and how it was triggered.

**Decisions made while planning (confirmed against existing code, not just the literal ask):**
- The log's `source` column has **three** values, not two — `"http"` (direct button/API-triggered call), `"celery_beat"` (unattended cron), `"manual_run"` (admin clicked "Generate Now" on a scheduled job, still executes async via Celery but is attributable to a person). This distinction only costs a couple of extra kwargs and is exactly what an audit log is for.
- `model` is logged as the literal Anthropic model string used per call (`claude-sonnet-4-6` / `claude-haiku-4-5-20251001`), not a hardcoded `"anthropic"` constant, so it's meaningful if/when other providers are added later.
- All 5 job-enabled toggles default to **on** (`True`), preserving current always-on behavior for existing deployments with no DB row yet — matches the `ALPACA_PAPER: bool = True` convention in `backend/app/core/config.py`.
- No log-viewing UI is built — the user only asked for storage. A follow-up if wanted.

---

## Goal 1 — Fix the cache-miss-triggers-generation bug (backend + frontend)

### `backend/app/api/ai.py`
- `daily_brief` (lines 117-137) and `sector_rotation` (lines 259-279): when `refresh=False` and the Redis cache is empty, **return immediately** instead of falling through to `_get_analyst()` / `_call(...)`. Return shape becomes `{"cached": False, "brief": None}` / `{"cached": False, "report": None}` (drop straight through, no generation). The `refresh=True` branch is untouched — it must keep skipping the cache-read and always regenerating, exactly as today.
- Add a tiny shared helper near `_call()` (line 51) to avoid duplicating this branch twice, e.g. `_cached_or_none(cache_key: str, field: str, refresh: bool) -> dict | None` returning the cache-hit dict, the cache-miss stub dict, or `None` to signal "proceed to generate" — used by both routes.

### `backend/app/api/analytics.py`
- `digest` (lines 210-235): restructure so `_load_trades()` / stats / `_ai_call("weekly_digest", ...)` only run inside the `refresh=True` branch. Non-refresh cache-miss returns `{"cached": False, "digest": None}` (drops the old `"detail"` key — confirmed safe, `Journal.tsx:95-96` only reads `r.digest`).

### `frontend/src/api/types.ts`
- `DailyBrief.brief: string` → `brief: string | null` (line ~45).
- `SectorRotationResponse.report: string` → `report: string | null` (line ~48).

### `frontend/src/pages/Overview.tsx`
- The mount-load `useEffect` (~line 152-158) keeps calling `GET /ai/daily-brief` / `GET /ai/sector-rotation` with no `refresh` param — after the backend fix these are now genuinely side-effect-free (cache read only). No change needed there. The 60-minute `setInterval` (line ~165) is left as-is — it now just re-reads cache, harmless.
- Render guards must change because `brief`/`sectorRotation` state holds the whole response object, which is truthy even when `.brief`/`.report` is `null`: change `brief ? (...) : !briefError && <Empty .../>` (~line 372) to `brief?.brief ? (...) : !briefError && <Empty .../>`, and the equivalent for `sectorRotation?.report` (~line 406). `AsOfFooter iso={brief?.generated_at}` is already optional-chained, no change needed.

### `frontend/src/pages/Journal.tsx`
- No change — `digest` is already stored as a bare `string | null` and rendered with `digest ? (...) : (...)` directly on the scalar.

---

## Goal 2 — Audit log every Anthropic call (do this before Goal 3 so "Generate Now" is covered on day one)

### `backend/app/models/ai_call_log.py` (new)
ORM model, following `backend/app/models/universe.py`'s style (JSONB + `Index` in `__table_args__`) and `backend/app/models/noob_mode.py`'s `TIMESTAMP(timezone=True)` convention:
```python
__tablename__ = "ai_call_logs"
id: int (PK, autoincrement)
timestamp: TIMESTAMP(timezone=True), server_default=func.now(), nullable=False
method: String(64), nullable=False        # e.g. "get_trade_setup", "generate_daily_brief"
model: String(128), nullable=False        # e.g. "claude-sonnet-4-6"
request_data: JSONB, nullable=True
response_data: JSONB, nullable=True
user_email: String(254), nullable=True    # null for celery_beat
source: String(16), nullable=False        # "http" | "celery_beat" | "manual_run"
__table_args__ = (Index("ix_ai_call_logs_timestamp", "timestamp"),
                   Index("ix_ai_call_logs_user_email", "user_email"))
```

### `backend/alembic/versions/<new>_add_ai_call_log.py` (new)
`down_revision = 'c7d8e9f0a1b2'` (confirmed current head). `op.create_table('ai_call_logs', ...)` mirroring the columns above (`postgresql.JSONB(astext_type=sa.Text())` for the two JSON columns, matching existing migrations' style), plus the two indexes. Standard `downgrade()` drops indexes then table.

### `backend/ai/claude_client.py` — centralize logging in one place
- `ClaudeAnalyst.__init__(self, user_email: str | None = None, source: str = "celery_beat")` — store `self._user_email`, `self._source`. Defaulting to `source="celery_beat"` means the existing bare `ClaudeAnalyst()` calls inside `ai_tasks.py`/`journal_tasks.py` need **no changes** and log correctly by default.
- Add `_log(self, method: str, model: str, request_data: dict, response_data) -> None` (after `_text()`, ~line 95): JSON-safe-serializes both payloads via `json.loads(json.dumps(x, default=str))` (matches the `default=str` pattern already used at every Redis cache-write site, needed because context dicts contain `datetime`/`Decimal`), writes one row via `with Session(sync_engine) as session: session.add(AiCallLog(...)); session.commit()`, wrapped in `try/except Exception: logger.warning(..., exc_info=True)` — a logging failure must never break an already-computed AI result that's about to be returned.
- Call `self._log(...)` immediately before `return` in **all 9 public methods**, passing exactly the value that method already computed and is about to return (no re-derivation), and the exact `model` constant/variable that method's `messages.create(model=...)` used:

| Method | model | request_data |
|---|---|---|
| `get_trade_setup` | `SONNET` | `{"symbol": symbol, "context": context}` |
| `generate_daily_brief` | `SONNET` | `{"market_context": market_context}` |
| `generate_earnings_playbook` | `SONNET` | `{"symbol": symbol, "context": context, "earnings_event": earnings_event}` |
| `analyze_portfolio_risk` | `SONNET` | `{"positions": positions, "market_context": market_context}` |
| `recommend_hedges` | `SONNET` | `{"risk_snapshot": risk_snapshot, "positions": positions}` |
| `generate_sector_rotation` | `SONNET` | `{"market_context": market_context}` |
| `trade_post_mortem` | `HAIKU` | `{"trade": trade, "notes": notes}` |
| `weekly_digest` | `SONNET` | `{"stats": stats, "slices": slices, "edge_findings": edge_findings}` |
| `chat` | the already-computed local `model` (`SONNET`/`HAIKU`) | `{"messages": messages, "is_complex": is_complex}` |

For `get_trade_setup`, assign `result = dict(block.input)` to a local, log it, then `return result` (currently returns the expression directly) — same result logged and returned, no double-parsing.

### Threading `user_email`/`source="http"` through HTTP call sites (Celery call sites need zero changes — they keep the constructor defaults)

| File | Helper/call site | Change |
|---|---|---|
| `backend/app/api/ai.py:45` | `_get_analyst()` | → `_get_analyst(user_email: str \| None = None) -> ClaudeAnalyst: ...; return ClaudeAnalyst(user_email=user_email, source="http")`. Update its 6 call sites (`trade_setup`, `daily_brief`, `earnings_playbook`, `portfolio_risk`, `chat`, `sector_rotation`) to pass that route's `_user`/`user` param. |
| `backend/app/api/analytics.py:76` | `_ai_call()` | → `_ai_call(method, *args, user_email=None, **kwargs): ...; return getattr(ClaudeAnalyst(user_email=user_email, source="http"), method)(*args, **kwargs)`. Update `post_mortem` (line 203) and `digest`'s `refresh=True` branch (line 231) to pass `user_email=_user`. |
| `backend/app/api/risk.py:175` | inline `ClaudeAnalyst()` | → `ClaudeAnalyst(user_email=_user, source="http").recommend_hedges(...)`. |

---

## Goal 3 — Settings page: per-job on/off toggle + "Generate Now" + cadence labels

### `backend/app/core/config.py` (~line 25, beside `AUTO_EXECUTE_AI_SETUPS`)
Add, defaulting `True`:
```python
AI_JOB_DAILY_BRIEF_ENABLED: bool = True
AI_JOB_AUTO_TRADE_SETUPS_ENABLED: bool = True
AI_JOB_EARNINGS_PLAYBOOKS_ENABLED: bool = True
AI_JOB_SECTOR_ROTATION_ENABLED: bool = True
AI_JOB_WEEKLY_DIGEST_ENABLED: bool = True
```

### `backend/app/core/system_settings.py`
Add the 5 keys to `SETTING_KEYS` (line 20-23).

### `backend/app/api/system_settings.py`
- Add the 5 keys to `_BOOL_KEYS` (line 31) and to the `SettingKey` Literal (line 34-37) — they inherit the existing admin-only `PUT`/`DELETE /settings/system/{key}` handlers and validation automatically, no new code needed for toggling.
- Add a job registry + manual-run route:
```python
_AI_JOBS: dict[str, tuple[str, str]] = {   # job_name -> (module, function)
    "daily_brief": ("app.tasks.ai_tasks", "premarket_daily_brief"),
    "auto_trade_setups": ("app.tasks.ai_tasks", "auto_trade_setups"),
    "earnings_playbooks": ("app.tasks.ai_tasks", "earnings_playbooks"),
    "sector_rotation": ("app.tasks.ai_tasks", "weekly_sector_rotation"),
    "weekly_digest": ("app.tasks.journal_tasks", "weekly_performance_digest"),
}
AiJobName = Literal["daily_brief", "auto_trade_setups", "earnings_playbooks",
                    "sector_rotation", "weekly_digest"]

@router.post("/ai-jobs/{job_name}/run")
def run_ai_job(job_name: AiJobName, admin: Annotated[User, Depends(get_current_admin_user)]) -> dict:
    module_path, fn_name = _AI_JOBS[job_name]
    task = getattr(__import__(module_path, fromlist=[fn_name]), fn_name)
    try:
        task.delay(manual=True, user_email=admin.email)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to enqueue {job_name}: {exc}")
    return {"message": f"{job_name} enqueued"}
```
This route deliberately raises a real error on enqueue failure (unlike `data.py`'s best-effort `_dispatch_ondemand_backfill`) since it's a deliberate user click, not a reservation-based background convenience.

### `backend/app/tasks/ai_tasks.py`
- `_ai_ready(task_name: str, manual: bool = False) -> bool` (line 24): after the existing `ai_enabled()` check, add — only when `not manual` — a lookup of a per-task enabled flag via `get_effective_bool`:
```python
_JOB_ENABLED_KEYS = {
    "premarket_daily_brief": "AI_JOB_DAILY_BRIEF_ENABLED",
    "auto_trade_setups": "AI_JOB_AUTO_TRADE_SETUPS_ENABLED",
    "earnings_playbooks": "AI_JOB_EARNINGS_PLAYBOOKS_ENABLED",
    "weekly_sector_rotation": "AI_JOB_SECTOR_ROTATION_ENABLED",
}
if not manual:
    key = _JOB_ENABLED_KEYS.get(task_name)
    if key and not get_effective_bool(key):
        logger.info("%s skipped: %s is disabled", task_name, key)
        return False
```
- Each of the 4 task functions (`premarket_daily_brief`, `auto_trade_setups`, `earnings_playbooks`, `weekly_sector_rotation`) gets `manual: bool = False, user_email: str | None = None` params, passes `manual` into its `_ai_ready(name, manual=manual)` call, and constructs its `ClaudeAnalyst()` call as `ClaudeAnalyst(user_email=user_email if manual else None, source="manual_run" if manual else "celery_beat")` instead of the bare `ClaudeAnalyst()`.

### `backend/app/tasks/journal_tasks.py`
- `weekly_performance_digest` gets the same `manual: bool = False, user_email: str | None = None` treatment: skip the new `AI_JOB_WEEKLY_DIGEST_ENABLED` check when `manual=True`, and construct `ClaudeAnalyst(user_email=user_email if manual else None, source="manual_run" if manual else "celery_beat")` instead of the bare `ClaudeAnalyst()` at line 52.

`backend/app/worker.py`'s beat schedule entries call these tasks with no args, so `manual` defaults `False` and scheduled runs are unaffected.

### `frontend/src/pages/Settings.tsx`
Add a new `AiJobsPanel` component, rendered alongside `<SystemSettingsPanel t={t} />` inside the existing `{profile?.is_admin && ...}` block (~line 680), following `SystemSettingsPanel`'s exact existing patterns (same `load()`/`api.get<SettingStatus[]>("/settings/system")` shape, same `busyKey`/`rowFeedback` state, same `toggleAutoExecuteDefault`-style `api.put` call for toggling).

Static row data (label / cadence hardcoded — no schedule-introspection API needed):

| key | label | cadence | job_name |
|---|---|---|---|
| `AI_JOB_DAILY_BRIEF_ENABLED` | Daily Brief | Daily · Mon–Fri 6:45 AM ET | `daily_brief` |
| `AI_JOB_AUTO_TRADE_SETUPS_ENABLED` | Auto Trade Setups | Daily · Mon–Fri 9:30 PM ET | `auto_trade_setups` |
| `AI_JOB_EARNINGS_PLAYBOOKS_ENABLED` | Earnings Playbooks | Daily · Mon–Fri 7:30 AM ET | `earnings_playbooks` |
| `AI_JOB_SECTOR_ROTATION_ENABLED` | Sector Rotation | Weekly · Sunday 6:00 PM ET | `sector_rotation` |
| `AI_JOB_WEEKLY_DIGEST_ENABLED` | Weekly Performance Digest | Weekly · Sunday 5:00 PM ET | `weekly_digest` |

Per row: an on/off toggle button (`api.put("/settings/system/{key}", {value: String(!on)})`) and a "Generate Now" button (`api.post("/settings/system/ai-jobs/{job_name}/run")`), each with its own busy/feedback state matching the existing row pattern.

**Risk note surfaced in the UI** under the `auto_trade_setups` row (static hint text, same style as existing hint lines on this page): disabling it stops `ai:trade_setups` from refreshing, and the auto-execution engine (`execution_tasks.py`'s `execute_ai_setups`/`execute_noob_mode_setups`, which read that same Redis key) will find a stale/empty cache and execute nothing — not enforced in code, just surfaced so it isn't a silent surprise.

Add matching i18n keys to `frontend/src/i18n/en.ts`, `zh-TW.ts`, and `types.ts` under a new `settingsPage.aiJobs` namespace (title, per-row labels, cadence strings, "Generate Now" button text, the auto-trade-setups warning).

---

## Verification

1. **Backend unit/integration tests**: run `cd backend && pytest tests/test_ai_api.py tests/test_ai_tasks.py tests/test_ai_client.py tests/test_analytics_api.py tests/test_system_settings_api.py -q` — extend/add cases for: cache-miss on non-refresh GET returns `{"cached": False, "<field>": None}` with **no** Anthropic call made (mock `ClaudeAnalyst` and assert not called); `refresh=True` still generates; each `ClaudeAnalyst` method writes exactly one `ai_call_logs` row with correct `method`/`model`/`source`/`user_email`; a disabled `AI_JOB_*_ENABLED` flag makes the corresponding task return early without calling Claude; `manual=True` bypasses that but still respects `ANTHROPIC_API_KEY` being configured; the new `/settings/system/ai-jobs/{job}/run` route requires admin and calls `.delay()`.
2. **Migration**: `cd backend && alembic upgrade head` against the dev DB, confirm `ai_call_logs` table + indexes exist (`\d ai_call_logs` in psql), then `alembic downgrade -1` to confirm clean rollback.
3. **Manual smoke test** (dev server + `run` skill if available): open Overview and Journal pages with the Redis cache flushed for `ai:daily_brief`/`ai:sector_rotation`/`ai:weekly_digest` — confirm no Anthropic call fires (check logs/billing) and the UI shows the "no brief yet" empty state, not a blank box. Click each "Refresh"/"Generate" button and confirm generation still works and a new `ai_call_logs` row appears. As an admin, open Settings, toggle an AI job off, confirm the corresponding beat task (or a `celery -A app.worker call` invocation) skips; click "Generate Now" and confirm it still runs despite being toggled off, and logs `source="manual_run"` with the admin's email.
4. Frontend: `cd frontend && npm run build` (or `tsc --noEmit`) to confirm the `DailyBrief`/`SectorRotationResponse` type widening to `| null` doesn't break other consumers of those types.
