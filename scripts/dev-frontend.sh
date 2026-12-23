#!/usr/bin/env bash
# Runs the frontend in its own terminal window (spawned by start-dev.sh via
# wt.exe). nvm is normally loaded by ~/.bashrc, but ~/.bashrc no-ops for
# non-interactive shells — so a freshly spawned WSL session here has no npm
# on PATH unless we load nvm directly. Falls through to an interactive shell
# on exit/crash so the window stays open and shows the error.
[ -s "$HOME/.nvm/nvm.sh" ] && . "$HOME/.nvm/nvm.sh"
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
mkdir -p "$ROOT_DIR/logs"
cd "$ROOT_DIR/frontend" && npm run dev 2>&1 | tee -a "$ROOT_DIR/logs/frontend.log"
exec bash
