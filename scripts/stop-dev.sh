#!/usr/bin/env bash
# Stops everything start-dev.sh starts: start-dev itself, celery worker/beat, quote feed,
# backend (uvicorn), frontend (vite), and the infra containers. The backend/
# frontend Windows Terminal windows drop to a shell — close them yourself.
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

echo "==> Stopping app processes..."
pkill -f "$ROOT_DIR/scripts/start-dev.sh"
pkill -f "$ROOT_DIR/backend/.venv/.*celery -A app.worker"
pkill -f "$ROOT_DIR/backend/.venv/.*uvicorn app.main:app"
pkill -f "$ROOT_DIR/backend/.venv/.*ingest.feed_service"
pkill -f "$ROOT_DIR/frontend/node_modules"

echo "==> Stopping infra (Postgres/Redis)..."
(cd "$ROOT_DIR/infra" && docker compose stop timescaledb redis)
