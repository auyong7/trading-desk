#!/usr/bin/env bash
# Boots the built frontend image and asserts nginx sends the CSP and security
# headers (audit 2026-07-17 M4, 2026-12-03 L5) on the SPA, a client route, a
# static asset and a proxied API path whose upstream is down (`always`).
#
#   frontend/scripts/check-security-headers.sh [image]   # default: builds one
set -euo pipefail

cd "$(dirname "$0")/.."
image="${1:-}"
if [ -z "$image" ]; then
  image=tradingplatform-frontend:header-check
  docker build -q -t "$image" . >/dev/null
fi

name="tp-header-check-$$"
# proxy_pass names `backend`; nginx won't start unless it resolves. Point it at
# the container's own loopback, where nothing listens -> proxied paths 502.
docker run -d --rm --name "$name" --add-host backend:127.0.0.1 -p 127.0.0.1::80 "$image" >/dev/null
trap 'docker stop "$name" >/dev/null 2>&1 || true' EXIT
port="$(docker port "$name" 80/tcp | head -1 | sed 's/.*://')"
base="http://127.0.0.1:$port"

for _ in $(seq 1 30); do
  curl -fsS -o /dev/null "$base/" 2>/dev/null && break
  sleep 0.5
done

host="dash.example.test"
expected=(
  "x-frame-options: DENY"
  "x-content-type-options: nosniff"
  "referrer-policy: same-origin"
  "strict-transport-security: max-age=31536000; includeSubDomains"
  "content-security-policy: default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self' wss://$host ws://$host; object-src 'none'; frame-ancestors 'none'"
)

asset="$(docker exec "$name" sh -c 'cd /usr/share/nginx/html && ls assets/*.js | head -1')"
fail=0
for path in / /settings "/$asset" /health /auth/login /ws/quotes; do
  headers="$(curl -sS -o /dev/null -D - -H "Host: $host" "$base$path" | tr -d '\r' | tr 'A-Z' 'a-z')"
  status="$(printf '%s\n' "$headers" | head -1)"
  for h in "${expected[@]}"; do
    lc="$(printf '%s' "$h" | tr 'A-Z' 'a-z')"
    if ! printf '%s\n' "$headers" | grep -qxF "$lc"; then
      echo "FAIL $path ($status): missing or wrong '$h'"
      fail=1
    fi
  done
  csp_count="$(printf '%s\n' "$headers" | grep -c '^content-security-policy:' || true)"
  if [ "$csp_count" != 1 ]; then
    echo "FAIL $path: expected exactly one CSP header, got $csp_count"
    fail=1
  fi
done

[ "$fail" = 0 ] && echo "security headers OK on $image"
exit "$fail"
