# Broker order reconciliation

Documents
the guarantee and the recovery steps for the durable order state machine
built during the Critical-severity remediation (§1.3's "broker/database
split-brain risk", §3.2's "dangerous consistency smell").

## The guarantee

The broker and Postgres can never share a transaction — a process can crash,
lose network, or time out at any point between "the broker accepted the
order" and "the local `orders` row reflects that." The platform's guarantee
is not that this gap can't happen; it's that **no order the broker accepted
is ever silently lost, and no order is ever submitted to the broker twice
for the same client intent.** Three mechanisms provide that together:

1. **Durable intent before the broker call** — `execution/executor.py`
   (`_persist_submission_intent`) commits an `orders` row with
   `submission_state='pending_submission'` and a stable `client_order_id`
   (`"exec-" + sha256(idempotency_key)[:32]`) *before* calling the broker.
   If the process dies right after that commit, the intent — and the
   `client_order_id` the broker will have recorded against it — already
   exists in Postgres.
2. **Idempotency-key replay** — every submission carries an
   `idempotency_key` (caller-supplied or generated). A retry with the same
   key hits `_replay_if_known` and returns the original order's outcome
   instead of submitting again. A `UNIQUE` constraint on `idempotency_key`
   makes the race between two concurrent requests with the same key resolve
   to one winner; the loser replays the winner's row
   (`_replay_after_key_race`).
3. **Reconciliation by `client_order_id`** — the broker is always the
   source of truth for whether an order actually exists. Three passes read
   it back:
   - **At submission time** (`_submit_durably`): a broker call that fails
     with anything other than a definite 4xx rejection (timeout, 5xx,
     connection loss) is *ambiguous* — the broker may or may not hold the
     order. The row is marked `submission_state='reconciliation_required'`
     and a `CRITICAL` alert fires. A definite rejection closes the row as
     `rejected` and only warns.
   - **On every process startup** (`execution/reconcile.py`,
     `reconcile_open_orders`, called from `app/main.py`'s lifespan when a
     broker is configured): diffs `broker.list_open_orders()` against the
     local table. Any broker-open order with a known `client_order_id`
     that's missing a `broker_order_id` locally gets attached to its
     intent row. Anything still unmatched is inserted fresh
     (`strategy='reconciled_on_startup'`) and raises a `CRITICAL` alert —
     an order the broker considers open that the local audit trail didn't
     know about is always worth a human look, even after this closes the
     gap automatically.
   - **Every 2 minutes during market hours** (`sync-order-status` Celery
     beat entry, `app/worker.py`, weekdays 9:00–16:00 ET): pending intents
     older than `PENDING_SUBMISSION_STALE_MINUTES` (2) or already flagged
     `reconciliation_required` are looked up by `client_order_id`. A 404
     after `UNSUBMITTED_GIVE_UP_MINUTES` (15) closes the row as
     `not_submitted` — old enough that no in-flight request could still
     land. Anything found at the broker gets attached the same way startup
     reconciliation does. The same task then polls every non-final known
     order for status/fill changes and alerts on fills and partial fills
     the local row didn't already reflect.

## Order `submission_state` values

| State | Meaning | Who sets it | Who clears it |
|---|---|---|---|
| `pending_submission` | Intent committed, broker call not yet confirmed | `_persist_submission_intent` | `_complete_submission` (→ `submitted`), or reconciliation |
| `submitted` | Broker confirmed; `broker_order_id` is authoritative | `_complete_submission` / reconciliation | terminal for the state machine; `status` continues tracking fills |
| `rejected` | A definite 4xx from the broker | `_submit_durably` | terminal |
| `not_submitted` | Confirmed absent at the broker after `UNSUBMITTED_GIVE_UP_MINUTES` | `sync_order_status`'s stale-intent pass | terminal |
| `reconciliation_required` | Ambiguous outcome — broker call failed non-definitely, or the local write after a confirmed broker accept failed | `_submit_durably` (both branches) | the next `sync_order_status` run, or startup reconciliation |

## Operational recovery steps

Every ambiguous outcome fires a `send_alert(..., level="critical")` (see
`app/core/alerting.py` for configured channels). When one lands:

1. **"CRITICAL: broker submission for `{symbol}` is ambiguous...
   Reconciliation is required"** — the broker call itself failed
   non-definitely (timeout/5xx/connection loss). No action needed within
   market hours: `sync_order_status` retries by `client_order_id` within 2
   minutes and either attaches the real order or, after 15 minutes total,
   closes it as `not_submitted`. Outside market hours (the beat schedule is
   weekdays 9–16 ET only), reconciliation resumes at the next session open,
   or run `reconcile_open_orders(AlpacaBroker())` by hand (see below) if it
   can't wait.
2. **"CRITICAL: `{symbol}` order `{broker_order_id}` was accepted by the
   broker but the local record failed to save"** — the broker *did* accept
   the order; only the local write failed (DB down, etc.). The row is
   `reconciliation_required` with `broker_order_id` still unset locally.
   The next `sync_order_status` pass or a restart's startup reconciliation
   attaches it via `client_order_id`.
3. **"CRITICAL: reconciled N order(s) found open at the broker but missing
   from the local audit trail on startup"** — startup reconciliation
   already backfilled the row(s) (`strategy='reconciled_on_startup'`), so
   nothing is unprotected. Investigate *why* the gap existed (a prior
   deploy's process died mid-submission, a manual order placed directly
   through the broker's own UI, etc.) — the platform recovered automatically,
   but the cause is still worth knowing.

**To force reconciliation on demand** (don't wait for the 2-minute beat
tick or a restart), from a shell with the app's environment:

```python
from execution.broker import AlpacaBroker
from execution.reconcile import reconcile_open_orders
reconcile_open_orders(AlpacaBroker())
```

**To find every order currently needing attention:**

```sql
SELECT id, symbol, client_order_id, submission_state, submitted_at
FROM orders
WHERE submission_state IN ('pending_submission', 'reconciliation_required')
ORDER BY submitted_at ASC;
```

A `pending_submission` row older than a few minutes outside the
`PENDING_SUBMISSION_STALE_MINUTES`/`UNSUBMITTED_GIVE_UP_MINUTES` window that
*isn't* clearing on its own (beat not running, broker unreachable) is the
signal something needs a human — everything younger than that is expected
to self-heal.

## What this doesn't cover

- **Manual broker-side changes** (an order cancelled or modified directly
  through Alpaca's own dashboard) are picked up by the next
  `sync_order_status` poll like any other status change, but there's no
  push notification — up to 2 minutes of staleness during market hours,
  unbounded outside it until the next restart or session open.
- **A broker outage spanning the full 15-minute give-up window** for a
  `pending_submission` row will close it as `not_submitted` even if the
  order eventually does land once the broker recovers — this trades a
  (rare) false "not submitted" against never polling forever. If the
  broker was down platform-wide, cross-check `broker.list_open_orders()`
  by hand before trusting `not_submitted` rows from that window.
