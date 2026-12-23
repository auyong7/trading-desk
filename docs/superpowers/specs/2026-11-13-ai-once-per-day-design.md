# AI generations: click-only, once per day, persisted history

## Intent

OpenAI spend is driven by scheduled jobs nobody looks at (5 earnings playbooks
every weekday, daily brief, sector rotation). The user wants AI output to be
generated only when they ask for it, at most once per day per item, and to see
the last result again without paying for a new call.

## Goals

- Earnings playbook, daily brief, sector rotation: **click-only** (no schedule).
- Nightly auto trade setups: **stay scheduled** (they feed `execute_ai_setups`
  / noob-mode auto-trading at 09:35 ET).
- Limit: **one generation per day** for each of
  - trade setup, per ticker
  - earnings playbook, per ticker
  - daily brief
  - sector rotation
- If today's result exists, Generate returns it instead of calling the provider.
- On page load, show the most recent stored result (any date, labelled with
  its time); page load never calls the provider.

## Non-goals

- Portfolio risk, chat, weekly journal digest: unchanged.
- No change to `ai_call_logs` (still the audit trail).
- No backfill of past results (Redis copies / encrypted audit rows).

## Approaches (user picked A)

- **A. New Postgres table `ai_generations`** — durable history, DB-enforced
  once-per-day via a unique key. Cost: one migration. **Picked.**
- B. Redis with dated keys + long TTL — droplet Redis is 32 MB / noeviction;
  piling up history risks platform-wide write errors; history still expires.
- C. Read back from `ai_call_logs` — encrypted, append-only, purged at 120
  days, would need decrypt on every read; wrong home for app data.

## Design

### Table `ai_generations`

| column | type | notes |
|---|---|---|
| id | bigserial PK | |
| kind | varchar(32) | `trade_setup` / `earnings_playbook` / `daily_brief` / `sector_rotation` |
| symbol | varchar(16) | `''` for brief/rotation (non-null so the unique key works) |
| trade_date | date | **America/New_York** calendar date at generation time |
| language | varchar(8) | from `response_language()`, same as today's cache keys |
| payload | jsonb | the response body today's endpoints put in Redis (setup / playbook / brief / report + prompt_version + context/event where present) |
| source | varchar(16) | `http` / `celery_beat` |
| user_email | varchar(254) null | |
| created_at | timestamptz default now() | |

Unique `(kind, symbol, trade_date, language)`; index `(kind, symbol, language, created_at desc)`
for "latest" lookups.

### Backend

- One small helper module (e.g. `app/core/ai_generations.py`):
  `latest(kind, symbol, language)`, `today(kind, symbol, language)`,
  `save(...)` (INSERT … ON CONFLICT DO NOTHING, then re-select so a racing
  writer's row wins), and a Redis `SET NX` lock per (kind, symbol, date,
  language) held while generating — a concurrent second click gets **409
  "already generating"** instead of a second paid call.
- `POST /ai/trade-setup`, `POST /ai/earnings-playbook`,
  `GET /ai/daily-brief?refresh=true`, `GET /ai/sector-rotation?refresh=true`
  (the existing "generate" calls): return today's row if present
  (`generated_today: true`, no provider call); otherwise generate, save, return.
  `refresh` no longer forces a new call.
- Read-only "latest" endpoints for page load:
  `GET /ai/trade-setup/{symbol}`, `GET /ai/earnings-playbook/{symbol}`; the
  existing `GET /ai/daily-brief` / `GET /ai/sector-rotation` (no refresh) read
  latest from the table. Response carries `generated_at` and `generated_today`.
- Redis caches `ai:setup:*`, `ai:earnings_playbook:*`, `ai:daily_brief:*`,
  `ai:sector_rotation:*` are no longer written or read. `ai:trade_setups`
  (execution feed) is unchanged.
- Nightly `auto_trade_setups`: for each selected ticker, reuse today's
  `trade_setup` row if one exists, else generate and save a row; still writes
  `ai:trade_setups` exactly as now.

### Removing the three schedules

- Delete beat entries `premarket-daily-brief`, `earnings-playbooks`,
  `weekly-sector-rotation` and their Celery tasks.
- Remove their "Run now" jobs and on/off toggles
  (`AI_JOB_DAILY_BRIEF_ENABLED`, `AI_JOB_EARNINGS_PLAYBOOKS_ENABLED`,
  `AI_JOB_SECTOR_ROTATION_ENABLED`) from config, settings API, settings
  resolver and `ScheduledJobsPanel`. Existing `system_settings` rows for those
  keys are left in the DB untouched (no data deletion); they become inert.

### Frontend

- `AiTradeSetupPanel`, `EarningsPlaybookPanel`: on mount, GET latest and
  render it with its timestamp (`AsOfFooter`).
- All four panels: when `generated_today`, the button is disabled and reads
  "Generated today"; otherwise "Generate". Overview brief/rotation keep their
  current mount GET (now table-backed).
- i18n strings for "Generated today" in en + zh.

## Tests

- Helper: save/today/latest, ET date boundary, conflict returns existing row.
- Each endpoint: second generate same day makes no provider call; latest
  endpoints never call the provider; 409 under held lock.
- `auto_trade_setups` reuses an existing same-day row.
- Beat schedule no longer contains the three entries.
- Frontend: panels load latest on mount; button disabled when generated today.
- Tests must use mocks / the scratch DB, never the real DB (see
  `ai_call_logs` wipe incident).

## Calls made by Claude (not discussed)

- ET calendar day as "a day".
- Language stays part of the key (switching zh/en allows one per language).
- 409 on concurrent clicks rather than waiting.
- Remove the three tasks and their toggles rather than leaving dead code.
- Deploying to the droplet is a separate step, done only when asked.
