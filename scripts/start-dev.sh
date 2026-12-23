#!/usr/bin/env bash
# Starts the full local dev stack: infra (Postgres/Redis), backend API,
# Celery worker + beat, and frontend. See docs/deployment/DEPLOY_LOCALHOST.md
# (Path A) for what each of these commands does individually.
#
# Backend and frontend each open in their own Windows Terminal window (via
# wt.exe/wsl.exe interop) so their logs are visible separately; worker/beat
# stay backgrounded in this terminal. A browser tab opens to the frontend.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

# Platform is pinned to America/New_York throughout (market-hours logic +
# daily log rotation in logs/ both key off it) — export so worker/beat's
# stdlib log rotation lines up with ET, not this machine's local timezone.
export TZ=America/New_York

if [ ! -f .env ]; then
  echo "Missing .env — run: cp .env.example .env (then fill in API keys)" >&2
  exit 1
fi
if [ ! -f backend/.venv/bin/activate ]; then
  echo "Missing backend/.venv — run: cd backend && python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt" >&2
  exit 1
fi
if [ ! -d frontend/node_modules ]; then
  echo "Missing frontend/node_modules — run: cd frontend && npm ci" >&2
  exit 1
fi
if ! command -v wt.exe >/dev/null 2>&1 || [ -z "${WSL_DISTRO_NAME:-}" ]; then
  echo "This script opens backend/frontend via Windows Terminal (wt.exe) — requires WSL with Windows Terminal installed and on PATH." >&2
  exit 1
fi

echo "==> Starting infra (Postgres/Redis)..."
(cd infra && docker compose up -d --wait timescaledb redis)

echo "==> Applying migrations..."
(cd backend && source .venv/bin/activate && alembic upgrade head)

pids=()
cleanup() {
  echo "==> Stopping celery worker/beat (backend/frontend windows keep running — close them manually)..."
  kill "${pids[@]}" 2>/dev/null || true
  wait 2>/dev/null || true
}
trap cleanup EXIT INT TERM

echo "==> Starting celery worker/beat..."
(
  exec > >(sed -u "s/^/[worker] /") 2>&1
  # Concurrency defaults to the CPU count (16 here), which floods the shared
  # Polygon free-tier budget (5 calls/min, see POLYGON_RATE_LIMIT_PER_MINUTE
  # in .env) with far more parallel ingest tasks than the budget can serve —
  # most lose the race and time out, and on-demand backfills triggered by
  # viewing a symbol page get starved out too. Capping concurrency well
  # below the rate limit still lets the shared Redis limiter (see
  # app/core/rate_limiter.py) enforce the actual 5/min ceiling, just with
  # far less contention over it.
  #
  # Only the default queue: every task that loops many symbols through the
  # shared Polygon rate limit is routed to the separate "bulk" queue below
  # (see app/worker.py's task_routes) so those tens-of-minutes-plus runs
  # can't occupy every slot here and starve risk_monitor,
  # hourly_overview_priority_refresh, and everything else on a 1-3 minute
  # cadence.
  cd backend && source .venv/bin/activate && export PYTHONPATH="$PWD" && exec celery -A app.worker worker --loglevel=info --concurrency=3 --queues=celery
) &
pids+=($!)
(
  exec > >(sed -u "s/^/[bulk-worker] /") 2>&1
  # Dedicated worker for every slow, rate-limited symbol-loop task (see
  # app/worker.py's task_routes for the full list and how to spot one).
  # Concurrency=1: the shared Polygon rate limit is the actual bottleneck,
  # not worker slots, so a second concurrent bulk task would just contend
  # for the same budget instead of going faster.
  cd backend && source .venv/bin/activate && export PYTHONPATH="$PWD" && exec celery -A app.worker worker --loglevel=info --concurrency=1 --queues=bulk --prefetch-multiplier=1 --hostname=bulk@%h
) &
pids+=($!)
(
  exec > >(sed -u "s/^/[backfill-worker] /") 2>&1
  # Own worker for the daily 1d-bar backfill (morning_historical_backfill) so
  # the multi-hour 5m ingests on the bulk worker can never starve it.
  cd backend && source .venv/bin/activate && export PYTHONPATH="$PWD" && exec celery -A app.worker worker --loglevel=info --concurrency=1 --queues=backfill --prefetch-multiplier=1 --hostname=backfill@%h
) &
pids+=($!)
(
  exec > >(sed -u "s/^/[ondemand-worker] /") 2>&1
  # Dedicated worker for frontend-triggered on-demand backfills (see
  # app/worker.py's task_routes), so a page view never queues behind
  # scheduled work or other symbols' bulk ingest. Also runs backtests.
  cd backend && source .venv/bin/activate && export PYTHONPATH="$PWD" && exec celery -A app.worker worker --loglevel=info --concurrency=2 --queues=ondemand,backtest --hostname=ondemand@%h
) &
pids+=($!)
(
  exec > >(sed -u "s/^/[trading-worker] /") 2>&1
  # Order execution, exits, order sync, circuit reset and risk monitor (see
  # app/worker.py's task_routes) — never queued behind ingest work.
  cd backend && source .venv/bin/activate && export PYTHONPATH="$PWD" && exec celery -A app.worker worker --loglevel=info --concurrency=2 --queues=trading --hostname=trading@%h
) &
pids+=($!)
(
  exec > >(sed -u "s/^/[quote-feed] /") 2>&1
  # Sole owner of the Alpaca quote WebSocket: fills the quote:{symbol} Redis
  # keys that /ws/quotes pushes to the UI. Without it, live prices (Easy Mode,
  # Overview, stock pages) never update.
  cd backend && source .venv/bin/activate && export PYTHONPATH="$PWD" && exec python -m ingest.feed_service
) &
pids+=($!)
(
  exec > >(sed -u "s/^/[beat] /") 2>&1
  # The shelve file only caches last-run times; an unclean stop can corrupt it
  # ("_dbm.error: cannot add item to database") and beat then dies on start,
  # silently halting every scheduled job. Crontabs recompute without it.
  cd backend && rm -f celerybeat-schedule* && source .venv/bin/activate && export PYTHONPATH="$PWD" && exec celery -A app.worker beat --loglevel=info
) &
pids+=($!)

echo "==> Opening backend and frontend in their own Windows Terminal windows..."
# Each runs a script file on disk rather than an inline compound command —
# wt.exe treats a bare ';' as its own action separator even inside a quoted
# argument, so passing a multi-statement one-liner through it is unreliable.
wt.exe --title "Backend" wsl.exe -d "$WSL_DISTRO_NAME" -- "$ROOT_DIR/scripts/dev-backend.sh" \
  >/dev/null 2>&1 &
disown
wt.exe --title "Frontend" wsl.exe -d "$WSL_DISTRO_NAME" -- "$ROOT_DIR/scripts/dev-frontend.sh" \
  >/dev/null 2>&1 &
disown

echo "==> Waiting for backend and frontend to come up, then opening browser..."
# Both windows launch together and frontend (Vite) typically boots faster
# than backend (module imports + DB connection) — waiting on frontend alone
# used to open the browser while backend was still starting, so its first
# proxied API calls hit ECONNREFUSED until backend caught up a few seconds
# later. Wait for both before opening.
for _ in $(seq 1 60); do
  backend_ready=false
  frontend_ready=false
  curl -sf http://localhost:8000/docs >/dev/null 2>&1 && backend_ready=true
  curl -sf http://localhost:5173 >/dev/null 2>&1 && frontend_ready=true
  [ "$backend_ready" = true ] && [ "$frontend_ready" = true ] && break
  sleep 1
done
cmd.exe /c start "" "http://localhost:5173" >/dev/null 2>&1 || true

echo "==> All processes started. Backend: http://localhost:8000  Frontend: http://localhost:5173"
echo "==> Press Ctrl-C here to stop celery worker/beat (infra keeps running; close the backend/frontend windows yourself)."
wait
