# Add OpenAI as an alternative AI provider + user-selectable model

## Context

The platform's AI layer (`backend/ai/claude_client.py`) is hardwired to Anthropic:
one `ClaudeAnalyst` class, two hardcoded model constants (`SONNET`/`HAIKU`)
picked by an internal complexity heuristic, and a single `ANTHROPIC_API_KEY`
system setting. The user wants to choose Anthropic **or** OpenAI as the active
provider and pick which model is used, from the existing admin Settings page.

**Confirmed product decision:** a single active model. One value, provider-
dependent, used for *every* AI call. This replaces today's automatic Sonnet/
Haiku tiering (`is_complex_query()`) — simplicity was explicitly chosen over
preserving that optimization.

This is a single-admin personal app (no per-user scoping anywhere in system
settings), so the new settings stay global, following the exact pattern
already used for `ANTHROPIC_API_KEY`/`ALPACA_*`.

Everything below was verified directly against the current source (not just
summarized) during planning: `ai/claude_client.py`, `ai/prompts.py`,
`app/core/system_settings.py`, `app/api/system_settings.py`,
`app/api/ai.py`, `frontend/src/pages/Settings.tsx`, `tests/test_ai_client.py`.

## Approach

### 1. Provider abstraction — new `backend/ai/base.py`

A `typing.Protocol` (not an ABC — the two classes share no implementation
once `_log` is factored out below, so a base class buys nothing but forces
constructor coupling) declaring the 9 method signatures both analysts
already implement. Plus the provider-agnostic pieces that move out of
`claude_client.py`:

- `get_analyst(user_email=None, source="celery_beat") -> AnalystProtocol` —
  factory reading `AI_PROVIDER` and returning `OpenAiAnalyst` or
  `ClaudeAnalyst`. **Every one of the 8 direct `ClaudeAnalyst(...)`
  construction sites switches to this.**
- `ai_enabled() -> bool` — moved from `claude_client.py`, now checks
  whichever key belongs to the *active* provider (`OPENAI_API_KEY` or
  `ANTHROPIC_API_KEY`) instead of always `ANTHROPIC_API_KEY`. Same
  try/except-degrade-to-False behavior as today.
- `ai_error_detail(exc)` — renamed from `anthropic_error_detail`; the
  existing duck-typed `exc.body["error"]["message"]` extraction already
  works unmodified for OpenAI's error shape (verified against the SDK).
- `AI_AUTH_ERRORS = (anthropic.AuthenticationError, openai.AuthenticationError)`
  and `AI_API_ERRORS = (anthropic.APIError, openai.APIError)` tuples, so
  call sites catch both providers' exceptions in one `except`.
- `log_ai_call(method, model, request_data, response_data, user_email, source)`
  — the body of today's `ClaudeAnalyst._log`, moved here verbatim so
  `OpenAiAnalyst` doesn't duplicate the JSON-safety/session/commit/swallow
  logic. Both classes keep a thin `_log` method that just delegates to it
  (keeps every existing `self._log(...)` call site in `claude_client.py`
  untouched).

### 2. `ClaudeAnalyst` (`backend/ai/claude_client.py`) — single-model refactor

- Remove `SONNET`/`HAIKU` constants, the `is_complex_query` import, and the
  "Model tier strategy" docstring paragraph.
- `__init__` reads `self._model = get_effective_setting("AI_MODEL")` once
  (alongside the existing `ANTHROPIC_API_KEY` read), and checks its own key
  directly (`if not api_key: raise RuntimeError(...)`) rather than calling
  `ai_enabled()` — `ai_enabled()` now means "the *active* provider is
  configured," which would be wrong to check from inside a specific
  provider's own constructor (e.g. constructing `ClaudeAnalyst()` directly
  while `AI_PROVIDER=openai` should fail on the Anthropic key being blank,
  not on whatever `ai_enabled()` says about OpenAI).
- Every method: `model=SONNET`/`model=HAIKU` → `model=self._model`; same
  swap in every `self._log(...)` call.
- `chat(self, messages)` — drop the `is_complex` parameter and the
  Sonnet/Haiku routing block entirely; just calls with `model=self._model`.
  Verified `app/api/ai.py`'s chat endpoint already calls `analyst.chat(messages)`
  with no `is_complex` arg, so this is safe.
- `get_trade_setup`'s `TRADE_SETUP_TOOL` now built from a schema imported
  from `prompts.py` (see next section) instead of being fully Anthropic-typed
  there.

### 3. `ai/prompts.py` — de-Anthropic-ify the trade-setup schema

- Drop `from anthropic.types import ToolParam` (this file goes back to being
  fully provider-agnostic, matching its own docstring's claim).
- Replace `TRADE_SETUP_TOOL: ToolParam = {...}` with a bare JSON-schema dict
  defined **once**: `TRADE_SETUP_TOOL_NAME = "submit_trade_setup"`,
  `TRADE_SETUP_TOOL_DESCRIPTION = "..."`, `TRADE_SETUP_SCHEMA: dict = {...}`
  (same 12 properties / 8 required fields, unchanged).
- `claude_client.py` wraps it locally as `{"name": ..., "description": ...,
  "input_schema": TRADE_SETUP_SCHEMA}` (Anthropic shape).
- `ai/openai_client.py` wraps it locally as `{"type": "function", "function":
  {"name": ..., "description": ..., "parameters": TRADE_SETUP_SCHEMA}}`
  (OpenAI function-calling shape).
- Remove `is_complex_query()` and its regex constants — dead code once
  nothing calls it (confirmed sole caller was `ClaudeAnalyst.chat`).

### 4. New `backend/ai/openai_client.py` — `OpenAiAnalyst`

Uses the Chat Completions API (`client.chat.completions.create`), not the
Responses API — it maps near 1:1 onto the existing method shapes (same
synchronous, stateless, role/content-list call pattern), whereas Responses
adds hosted-tool/stateful concepts this platform doesn't need.

- `__init__(self, user_email=None, source="celery_beat")`: reads
  `OPENAI_API_KEY` via `get_effective_setting`, raises `RuntimeError` if
  blank (mirrors `ClaudeAnalyst`); builds `openai.OpenAI(api_key=...)`;
  reads `self._model = get_effective_setting("AI_MODEL")`.
- Same 9 public methods as `ClaudeAnalyst`, each: build one user message via
  the existing `build_*_prompt` functions, prepend a plain
  `{"role": "system", "content": ANALYST_SYSTEM_PROMPT}` (no `cache_control`
  equivalent needed — OpenAI caches long shared prefixes automatically
  server-side with no client annotation; note this as an intentional
  difference, not a gap), call `chat.completions.create(model=self._model,
  max_completion_tokens=<same budget as the Anthropic method's max_tokens>,
  messages=[...])`, extract `response.choices[0].message.content or ""`,
  call `self._log(...)`.
- Use **`max_completion_tokens`**, not the deprecated `max_tokens` — matters
  because `AI_MODEL` is free-text with no allowlist, so a user could select
  a reasoning model (`o1`/`o3`-style) that rejects `max_tokens`.
- `get_trade_setup`: `tools=[TRADE_SETUP_TOOL]`,
  `tool_choice={"type": "function", "function": {"name": TRADE_SETUP_TOOL_NAME}}`;
  parse `json.loads(response.choices[0].message.tool_calls[0].function.arguments)`.
- Retry: same `tenacity` pattern as `claude_client.py`'s `_retryable`, over
  `(openai.APIConnectionError, openai.RateLimitError, openai.InternalServerError)`
  — verified these exist with matching names in the OpenAI SDK.
- `_log` delegates to `ai.base.log_ai_call` (see §1).

### 5. Settings registry — new keys

**`backend/app/core/config.py`** — add, preserving today's behavior as the
default:
```python
OPENAI_API_KEY: str = ""
AI_PROVIDER: str = "anthropic"
AI_MODEL: str = "claude-sonnet-4-6"
```

**`backend/app/core/system_settings.py`** — add `"AI_PROVIDER"`,
`"OPENAI_API_KEY"`, `"AI_MODEL"` to `SETTING_KEYS`. No migration needed —
same precedent as the `AI_JOB_*_ENABLED` keys (row absent → env fallback
already works cleanly).

**`backend/app/api/system_settings.py`**:
- `_SECRET_KEYS` += `"OPENAI_API_KEY"`.
- `SettingKey` Literal += the 3 new keys.
- New validators, called from `_validate_value`:
  - `_validate_openai_key(value)` — mirrors `_validate_anthropic_key`:
    `openai.OpenAI(api_key=value).models.list(timeout=10.0)` (note: OpenAI's
    `models.list()` takes no `limit=` kwarg, unlike Anthropic's), catching
    `AuthenticationError`/`APIError` → 422.
  - `_validate_ai_provider(value)` — must be exactly `"anthropic"` or
    `"openai"` (case-insensitive), else 422. No live call.
  - `_validate_ai_model(value)` — **no hardcoded model allowlist** (those go
    stale); instead do one cheap live call (1-token completion, not
    `models.list()`, since listing doesn't confirm the specific model string
    works against the actual endpoint/key/tier) against whichever provider +
    key is *currently effective*. If that provider's key isn't configured
    yet, skip the live check (mirrors `_validate_alpaca_credentials`'s
    "skip if the paired value is missing" behavior) — the model will just
    fail loudly on first real use instead of blocking the save.
- `clear_setting()` (DELETE) — generalize the existing
  `if key == "ANTHROPIC_API_KEY": ... disable auto-execute` special case to
  `if key in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "AI_PROVIDER"): if not
  ai_enabled(): circuit_breaker.set_auto_execute_ai_setups(False)` — clearing
  any of the three can change whether `ai_enabled()` is true.
- Swap the two `from ai.claude_client import anthropic_error_detail` /
  `ai_enabled` imports to `from ai.base import ai_error_detail` / `ai_enabled`.

### 6. Call-site migration (8 `ClaudeAnalyst(...)` constructions, across 5 files)

| File | Change |
|---|---|
| `app/api/ai.py` | `_get_analyst()` → `return get_analyst(user_email=user_email, source="http")`; `_call()`'s `except anthropic.AuthenticationError` / `except anthropic.APIError` → `except AI_AUTH_ERRORS` / `except AI_API_ERRORS as exc` (from `ai.base`); drop `import anthropic` and the `ClaudeAnalyst`/`anthropic_error_detail` imports. |
| `app/api/risk.py` | `recommend_hedges` call site: `ClaudeAnalyst(...)` → `get_analyst(...)`; same exception-tuple swap. |
| `app/api/analytics.py` | Dynamic `getattr(ClaudeAnalyst(...), method)(...)` dispatch → `getattr(get_analyst(...), method)(...)`; same exception swap. |
| `app/tasks/ai_tasks.py` | 4 Celery tasks (`premarket_daily_brief`, `auto_trade_setups`, `earnings_playbooks`, `weekly_sector_rotation`) — each `ClaudeAnalyst(...)` → `get_analyst(...)`; `_ai_ready()` imports `ai_enabled` from `ai.base`. |
| `app/tasks/journal_tasks.py` | `weekly_performance_digest` — same swap. |
| `app/api/noob_mode.py`, `app/api/execution.py` | Only read `ai_enabled()` as a flag — pure import-path update (`from ai.base import ai_enabled`), no logic change. |

### 7. Frontend — `frontend/src/pages/Settings.tsx`

Extend the existing `AiSettingsPanel` (no new `<Section>`/component — keeps
the diff small and the card size reasonable):

- `AI_GENERIC_KEYS` → `["AI_PROVIDER", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "AI_MODEL", "AI_RATE_LIMIT_PER_MINUTE"]`.
- `SettingRow`'s `selectOptions` ternary: add an `AI_PROVIDER` branch
  rendering the existing radiogroup pattern (`[{value:"anthropic",...},
  {value:"openai",...}]`), same shape as the current `ALPACA_PAPER` branch.
- `RESET_DEFAULTS` += `AI_PROVIDER: "anthropic"`.
- `AI_MODEL` gets **no** `selectOptions` entry — falls through to the
  default plain-text-input branch (no hardcoded model list in the UI
  either, consistent with the backend decision).
- `OPENAI_API_KEY` needs no special-casing — `isSecret` is already derived
  from `s.value === null`, which the backend sets correctly once
  `OPENAI_API_KEY` is in `_SECRET_KEYS`.
- `ScheduledJobsPanel`'s `aiConfigured` (currently hardcoded to check
  `ANTHROPIC_API_KEY`): switch to look up the *active* provider's key —
  ```ts
  const activeProvider = (settings?.find(s => s.key === "AI_PROVIDER")?.value ?? "anthropic").toLowerCase();
  const activeProviderKey = activeProvider === "openai" ? "OPENAI_API_KEY" : "ANTHROPIC_API_KEY";
  const aiConfigured = settings?.find(s => s.key === activeProviderKey)?.configured ?? false;
  ```
  Backward-compatible: any test/mock omitting `AI_PROVIDER` defaults to
  `"anthropic"`, identical to today.
- i18n (`en.ts` + `zh-TW.ts`): add `aiProviderAnthropicOption`/
  `aiProviderOpenAiOption` labels; reword `aiSettings.hint` to mention
  provider/model instead of just "Anthropic credentials."

### 8. `requirements.txt`

Add `openai` (pin an exact version the same way `anthropic==0.116.0` is
pinned — check current available version at implementation time).

### 9. Tests

- `backend/tests/test_ai_client.py`: update the 3 assertions comparing
  `kwargs["model"]`/logged `model` against `"claude-sonnet-4-6"` to instead
  expect the mocked `AI_MODEL` setting value; delete the 3 Sonnet/Haiku
  routing tests (`test_chat_routes_simple_queries_to_haiku`,
  `test_chat_routes_complex_queries_to_sonnet`,
  `test_chat_honors_explicit_routing`) and replace with one
  `test_chat_uses_configured_model`.
- New `backend/tests/test_openai_client.py` mirroring `test_ai_client.py`'s
  structure/mocking style for `OpenAiAnalyst` (requires-key, trade-setup
  tool-forcing, plain-text methods, retry-on-rate-limit, logging).
- New `backend/tests/test_ai_base.py` for `get_analyst()` (provider
  dispatch), `ai_enabled()` (provider-aware), `ai_error_detail()`, and
  `log_ai_call()` (the shared logging-failure-is-swallowed behavior, tested
  once here instead of duplicated per provider).
- `backend/tests/test_system_settings.py`: new cases for
  `PUT/DELETE AI_PROVIDER`, `PUT OPENAI_API_KEY` (valid/invalid, mocking
  `openai.OpenAI(...).models.list`), `PUT AI_MODEL` (skips live check when
  the active provider's key is unconfigured; 422 when the live call fails;
  saves on success). The existing `for key in SETTING_KEYS` loop test picks
  up the new keys automatically.
- `frontend/src/pages/Settings.test.tsx` (or wherever the existing suite
  lives): add cases for the `AI_PROVIDER` radiogroup rendering/saving,
  `OPENAI_API_KEY` masking, `AI_MODEL` rendering as plain text (not a
  radiogroup), and the `ScheduledJobsPanel` `aiConfigured` fix (OpenAI
  active + OpenAI key configured → enabled, regardless of Anthropic key
  state, and vice versa).

## Sequencing

Two natural commits:
1. **Backend**: `ai/base.py` → `ai/prompts.py` schema split → `ai/claude_client.py`
   refactor → `ai/openai_client.py` (new) → settings registry (3 files) →
   8 call-site updates → `requirements.txt` → backend tests. Run
   `mypy`/`ruff`/`pytest` (the repo's pre-push hook) before moving on.
2. **Frontend**: `Settings.tsx` + i18n + frontend tests. Run
   typecheck/lint/test.

## Verification

- Backend: `cd backend && .venv/bin/ruff check . && .venv/bin/mypy app ingest analysis backtest execution risk journal ai && pytest tests/test_ai_client.py tests/test_openai_client.py tests/test_ai_base.py tests/test_system_settings.py -q`
- Frontend: `cd frontend && npx tsc --noEmit && npm run lint && npm test`
- Manual: in Settings (as admin), set `OPENAI_API_KEY`, switch `AI_PROVIDER`
  to OpenAI, set `AI_MODEL` to a real OpenAI model id, confirm the save
  round-trips (live-validated) and that `/ai/chat` and `/ai/trade-setup`
  work end-to-end against OpenAI; switch back to Anthropic and confirm
  those same endpoints still work unmodified.
