# AI audit log retention

**Rows are kept forever** (owner decision, 2026-12-22). Nothing deletes them on a schedule.

`ai_call_logs` records every AI-provider call (payloads are Fernet-encrypted at rest). It is append-only: the database rejects ad-hoc UPDATE, DELETE and TRUNCATE. Three SQL functions are the only sanctioned ways through (migrations `7c4e91d2b8a3`, `c28d9e0f1a3b`):

| Path | What it does | Triggered by |
|---|---|---|
| `purge_ai_call_logs(days)` | Deletes rows older than `days` | Nothing; only by hand, on the owner's explicit request |
| `erase_ai_call_log_user(email)` | Nulls `request_data`, `response_data`, `user_email` for that user's rows; the metadata row (time, method, model, source) is kept | `DELETE /ai/chat/history` |
| `reencrypt_ai_call_log(id, request, response)` | Replaces a row's encrypted payloads with the same text under a new key; can't add or remove one | `python -m app.core.key_rotation` |

Clearing chat therefore also scrubs that user's prompts/responses from the audit log. Non-chat AI calls (briefs, setups, etc.) are erased the same way for a user.

The guard is a transaction-local flag (`app.ai_audit_maintenance`) set only inside those functions; under it the trigger still refuses any UPDATE touching other columns, and TRUNCATE is always refused. It protects against accidents, not an operator who sets the flag deliberately.

After deploying, run `alembic upgrade head` before the worker/API restart; the chat-clear endpoint calls the new function.
