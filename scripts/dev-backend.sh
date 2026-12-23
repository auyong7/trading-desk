#!/usr/bin/env bash
# Runs the backend in its own terminal window (spawned by start-dev.sh via
# wt.exe). Falls through to an interactive shell on exit/crash so the window
# stays open and shows the error instead of vanishing.
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
mkdir -p "$ROOT_DIR/logs"
export TZ=America/New_York   # platform-wide — see README's Timezone section
cd "$ROOT_DIR/backend" && source .venv/bin/activate && uvicorn app.main:app --reload 2>&1 | tee -a "$ROOT_DIR/logs/backend.log"
exec bash
