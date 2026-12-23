# Deploying to a DigitalOcean Droplet

Step-by-step guide to run the full stack (TimescaleDB, Redis, FastAPI, Celery worker + beat, dashboard) on a single DigitalOcean droplet with TLS and a locked-down firewall.

> This repository is deployment-ready, not deployed by this guide: creating the droplet, configuring provider credentials, verifying GitHub Actions, and completing the ≥60-day paper-trading validation are operator-owned steps.

> The backend image sets `PYTHONPATH` (C1), `/ws/quotes` requires a token (H1), registration validates input and can be disabled via `REGISTRATION_ENABLED=false` (H2), and `infra/docker-compose.prod.yml` + the `.dockerignore` files are checked in (H3, M1). This guide uses those fixes directly.

---

## 0. What you'll end up with

```
Internet ──443/80──> nginx (frontend container: static SPA + reverse proxy, IP-allowlisted, TLS)
                        │
                        ├──> backend  (FastAPI, internal :8000 — NOT published)
                        │       ├──> timescaledb (internal :5432 — NOT published)
                        │       └──> redis       (internal :6379 — NOT published)
                        ├── celery_worker ──┘ (same internals)
                        └── celery_beat   ──┘
```

Estimated cost: **$24–48/mo** (see [Section 1](#1-create-the-droplet)) + $1–2/mo for backup Spaces.

## 1. Create the droplet

1. DigitalOcean → **Create → Droplet**.
2. **Image:** Ubuntu 24.04 LTS x64.
3. **Size:** minimum **Basic / Regular, 4 GB RAM / 2 vCPU ($24/mo)**. The stack runs 6 containers and the worker imports pandas/numpy per process; 2 GB will OOM during builds and backtests. 8 GB ($48/mo) if you plan multi-symbol walk-forward runs.
4. **Region:** near you (or NYC to be near market-data providers — latency is irrelevant for 5-min bars).
5. **Authentication: SSH key** (never password). Add your public key.
6. Enable **droplet Backups** (weekly snapshots, +20% cost) — cheap insurance.
7. Create, note the public IP (referred to as `DROPLET_IP` below).

Optional but recommended: reserve a **Reserved IP** and point your domain's DNS `A` record (e.g. `trading.example.com`) at it now, so certbot works in [Section 7](#7-nginx-tls--ip-allowlist).

## 2. First login & base hardening

```bash
ssh root@DROPLET_IP

# non-root user with sudo + docker access
adduser trader            # pick a strong password (only used for sudo)
usermod -aG sudo trader
rsync -a ~/.ssh /home/trader/ && chown -R trader:trader /home/trader/.ssh

# SSH hardening
sed -i 's/^#\?PermitRootLogin.*/PermitRootLogin no/;
        s/^#\?PasswordAuthentication.*/PasswordAuthentication no/' /etc/ssh/sshd_config
systemctl restart ssh

apt update && apt -y upgrade
apt -y install fail2ban   # bans repeated SSH bruteforce
```

Reconnect as `trader` from now on: `ssh trader@DROPLET_IP`.

## 3. Firewall — use the DigitalOcean Cloud Firewall, not just UFW

> **Important:** Docker bypasses UFW by writing its own iptables rules — a `ports:` mapping in compose is reachable from the internet even with UFW "deny". Two layers of defense: (a) the DO **Cloud Firewall** filters *before* traffic reaches the droplet, (b) the production compose in [Section 5](#5-production-compose-file) publishes **only 80/443** anyway.

DigitalOcean → **Networking → Firewalls → Create**:

| Type | Protocol | Port | Sources |
|------|----------|------|---------|
| Inbound | TCP | 22 | **your home/VPN IPs only** |
| Inbound | TCP | 80 | All IPv4/IPv6 (needed for certbot renewal) |
| Inbound | TCP | 443 | All IPv4/IPv6 (nginx IP-allowlist restricts further, [Section 7](#7-nginx-tls--ip-allowlist)) |
| Outbound | all | all | all |

Apply it to the droplet. Belt-and-braces on the box itself:

```bash
sudo ufw default deny incoming
sudo ufw allow 22,80,443/tcp
sudo ufw enable
```

## 4. Install Docker & clone the repo

```bash
# Docker Engine + compose plugin (official repo)
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker trader && newgrp docker

git clone https://github.com/auyong7/trading-desk.git ~/trading-desk
cd ~/trading-desk
```

## 5. Production compose file

`infra/docker-compose.yml` is a **dev** file (DB/Redis published on loopback, `--reload`, no restarts, no migrations). The repo ships **`infra/docker-compose.prod.yml`** — use it exclusively on the droplet. What it does differently:

| Change | Why |
|---|---|
| No `ports:` on `timescaledb`/`redis` | internal compose network only — nothing to firewall |
| `POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:?...}` | credential comes from `.env`, refuses to boot without it |
| One-shot `migrate` service | `alembic upgrade head` runs before backend/worker start |
| `restart: unless-stopped` everywhere | survives reboots and OOM kills |
| `uvicorn --workers 2` (no `--reload`) | production server settings |
| `quote_feed` service | sole owner of the Alpaca quote WebSocket; API workers record subscription interest in Redis. Local `uvicorn` runs need `python -m ingest.feed_service` for live quotes |
| Redis `--appendonly yes` + volume | circuit-breaker state, scores, and job state survive restarts |
| Only `frontend` publishes ports (80/443) | API reachable exclusively through nginx (TLS + IP allowlist) |
| `certbot` sidecar + cert volumes | automatic Let's Encrypt renewal ([Section 7](#7-nginx-tls--ip-allowlist)) |

The backend image itself (also fixed) sets `PYTHONPATH=/app` (UAT C1 — without it every Celery task dies with `ModuleNotFoundError`), runs as a non-root user, and ships `.dockerignore` files so a local `backend/.env` can never be baked into an image (UAT M1).

## 6. Configure `.env`

Compose reads the **repo-root** `.env`. Two gotchas from the UAT: hostnames must be the **compose service names**, not `localhost` (H4), and the root `.env.example` is missing half the keys (M3) — so write it explicitly:

```bash
cat > ~/trading-desk/.env <<'EOF'
# --- infrastructure (service names, NOT localhost) ---
POSTGRES_PASSWORD=REPLACE_ME_STRONG            # openssl rand -hex 24
DATABASE_URL=postgresql+asyncpg://trader:REPLACE_ME_STRONG@timescaledb:5432/trading
DATABASE_SYNC_URL=postgresql://trader:REPLACE_ME_STRONG@timescaledb:5432/trading
REDIS_URL=redis://redis:6379/0

# --- secrets ---
JWT_SECRET=REPLACE_ME                          # openssl rand -hex 32
SETTINGS_ENCRYPTION_KEY=REPLACE_ME             # python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
                                                # required — the migrate service raises and the stack refuses to start without it

# --- data providers ---
POLYGON_API_KEY=...
FRED_API_KEY=...
ALPHA_VANTAGE_API_KEY=...
POLYGON_RATE_LIMIT_PER_MINUTE=5                # 5 on the free tier, 100 paid

# --- AI layer (optional/fallback-only — see note below) ---
ANTHROPIC_API_KEY=...
AI_RATE_LIMIT_PER_MINUTE=20

# --- broker: START IN PAPER MODE (optional/fallback-only — see note below) ---
ALPACA_API_KEY=...
ALPACA_SECRET_KEY=...
ALPACA_PAPER=true
AUTO_EXECUTE_AI_SETUPS=false

# --- auth ---
REGISTRATION_ENABLED=false                     # single-administrator appliance: keep public registration closed
ADMIN_EMAIL=                                   # required: your login email, provisioned once at backend startup
ADMIN_PASSWORD=                                # required: a strong unique password, 12+ characters

# --- alerting (optional) ---
ALERT_WEBHOOK_URL=
SMTP_HOST=
SMTP_PORT=587
SMTP_USER=
SMTP_PASSWORD=
ALERT_EMAIL_FROM=
ALERT_EMAIL_TO=
TWILIO_ACCOUNT_SID=
TWILIO_AUTH_TOKEN=
TWILIO_FROM_NUMBER=
ALERT_SMS_TO=

ENVIRONMENT=production
EOF
chmod 600 ~/trading-desk/.env
```

Generate the secrets: `openssl rand -hex 24` (DB password — put the same value in all three lines), `openssl rand -hex 32` (JWT), and `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` (settings encryption).

> **Broker safety:** keep `ALPACA_PAPER=true` and `AUTO_EXECUTE_AI_SETUPS=false` until you've completed the paper-validation checklist (`POST /execution/paper-validation`, master plan [Section 8.7](../WallStreet_Trading_Platform_Plan.md#87-paper-trading-protocol)). The platform is deliberately paper-first.

> **These six keys are now DB-backed:** `ANTHROPIC_API_KEY`, `AI_RATE_LIMIT_PER_MINUTE`, `ALPACA_API_KEY`, `ALPACA_SECRET_KEY`, `ALPACA_PAPER`, and `AUTO_EXECUTE_AI_SETUPS` are configured primarily through the app's Settings → System Settings page once you've logged in. The `.env` values above are only a fallback used before the first login (or if a row is later cleared) — after configuring them in Settings, you can remove them from `.env` entirely and the app keeps working from the database.

## 7. nginx: TLS + IP allowlist

`frontend/nginx.conf` ships with the IP allowlist commented out and HTTP only. Replace it with a TLS config **before building** (edit on the droplet; the Docker build copies it in):

```nginx
# frontend/nginx.conf  (production)
server {
    listen 80;
    server_name trading.example.com;
    location /.well-known/acme-challenge/ { root /var/www/certbot; }
    location / { return 301 https://$host$request_uri; }
}

server {
    listen 443 ssl;
    server_name trading.example.com;

    ssl_certificate     /etc/letsencrypt/live/trading.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/trading.example.com/privkey.pem;

    # ── IP allowlist: this dashboard can reach broker money — keep it locked ──
    allow YOUR.HOME.IP.HERE;
    allow YOUR.VPN.IP.HERE;
    deny  all;

    gzip on;
    gzip_types text/css application/javascript application/json;

    root /usr/share/nginx/html;
    index index.html;
    location / { try_files $uri /index.html; }

    location ~ ^/(auth|data|ai|backtest|execution|risk|analytics|health)(/|$) {
        proxy_pass http://backend:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_read_timeout 300s;
    }

    location /ws/ {
        proxy_pass http://backend:8000;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_read_timeout 3600s;
    }
}
```

The frontend Dockerfile needs the cert mount ports — the prod compose in [Section 5](#5-production-compose-file) already publishes 443 and mounts the certbot volumes.

**First certificate (chicken-and-egg):** issue it once before the TLS server block can load. Easiest path:

```bash
cd ~/trading-desk/infra
# 1. temporarily comment out the `server { listen 443 ... }` block in frontend/nginx.conf
docker compose -f docker-compose.prod.yml up -d --build frontend certbot
docker compose -f docker-compose.prod.yml run --rm certbot \
  certonly --webroot -w /var/www/certbot \
  -d trading.example.com --email you@example.com --agree-tos --no-eff-email
# 2. restore the 443 block, then rebuild the frontend image (nginx.conf is baked in)
docker compose -f docker-compose.prod.yml up -d --build frontend
```

Renewal is automatic (certbot sidecar loops every 12 h); nginx picks up renewed certs on `docker compose restart frontend` — add a monthly cron for that: `0 4 1 * * cd ~/trading-desk/infra && docker compose -f docker-compose.prod.yml restart frontend`.

## 8. Launch everything

```bash
cd ~/trading-desk/infra
docker compose -f docker-compose.prod.yml up -d --build
docker compose -f docker-compose.prod.yml ps        # everything Up, migrate Exited (0)
docker compose -f docker-compose.prod.yml logs -f backend celery_worker   # watch first boot
```

Verify from your allowlisted machine:

```bash
curl https://trading.example.com/health
# {"status":"ok","db":"ok","redis":"ok",...}
```

**Verify the worker actually executes tasks** (this is what UAT C1 caught — a green `ps` is not enough):

```bash
docker compose -f docker-compose.prod.yml exec celery_worker \
  celery -A app.worker call app.tasks.ingest_tasks.hourly_regime_refresh
# then confirm no ModuleNotFoundError appears:
docker compose -f docker-compose.prod.yml logs --since 2m celery_worker
```

## 9. Provision the sole administrator

Set a unique `ADMIN_EMAIL` and a strong `ADMIN_PASSWORD` in `.env` before
starting the backend. Startup creates that administrator if the database is
empty. Keep `REGISTRATION_ENABLED=false`; no public account-creation request
is needed or permitted. Remove `ADMIN_PASSWORD` from the deployment secret
store after the account has been seeded if your operational policy requires it.

## 10. Seed initial data

The pipeline fills itself on the beat schedule (nightly universe sync at 23:00 ET, 5-min bars during market hours, nightly score refresh at 21:00 ET), so a fresh deploy shows an empty dashboard until the schedules have run. To backfill immediately:

```bash
docker compose -f docker-compose.prod.yml exec celery_worker \
  celery -A app.worker call app.tasks.ingest_tasks.nightly_universe_sync
docker compose -f docker-compose.prod.yml exec celery_worker \
  celery -A app.worker call app.tasks.ingest_tasks.morning_historical_backfill
docker compose -f docker-compose.prod.yml exec celery_worker \
  celery -A app.worker call app.tasks.ingest_tasks.nightly_macro_refresh
docker compose -f docker-compose.prod.yml exec celery_worker \
  celery -A app.worker call app.tasks.ingest_tasks.nightly_score_refresh
```

Watch progress in the worker logs; Polygon free tier (5 req/min) makes the first backfill slow — that's the rate limiter working, not a hang.

## 11. Backups

Droplet snapshots (enabled in [Section 1](#1-create-the-droplet)) cover disaster recovery. Add a nightly logical DB backup so you can restore *data* without restoring the whole box:

```bash
mkdir -p ~/backups
crontab -e   # add:
# nightly pg_dump at 03:30, keep 14 days
30 3 * * * docker compose -f /home/trader/trading-desk/infra/docker-compose.prod.yml exec -T timescaledb pg_dump -U trader trading | gzip > /home/trader/backups/trading-$(date +\%F).sql.gz && find /home/trader/backups -name 'trading-*.sql.gz' -mtime +14 -delete
```

Optional: sync `~/backups` to DO Spaces with `s3cmd`/`rclone` for off-droplet copies.

Restore: `gunzip -c trading-YYYY-MM-DD.sql.gz | docker compose -f docker-compose.prod.yml exec -T timescaledb psql -U trader trading`.

## 12. Cash movements and the drawdown breaker

After **every deposit or withdrawal** in the connected Alpaca account, reset
the platform's tracked equity peak before the next risk-monitor cycle. Without
this step, a withdrawal can look like a portfolio drawdown and trigger the
15% breaker; a deposit can mask a real drawdown until the peak is reset.

1. Make the cash movement in Alpaca.
2. Sign in as the administrator (with 2FA in production/live mode).
3. Call `POST /execution/reset-peak` from the dashboard/API.
4. Confirm the response is `{"peak_reset": true}` and check the next
   `/execution/risk` snapshot before re-enabling automation.

The endpoint only resets the local high-water mark; it does not move funds or
clear a circuit-breaker halt. If a halt is already active, review its reason
before deciding whether to clear it.

## 13. Monitoring

- **DigitalOcean Monitoring** (free): droplet graphs + alert policies. Create alerts for CPU > 80% (10 min) and memory > 90%.
- **Uptime check on `/health`:** DigitalOcean → Monitoring → **Uptime** → HTTPS check against `https://trading.example.com/health`, alert to email. This catches DB/Redis outages, not just the box being down. (Note: the uptime checker's IPs must be allowed through the nginx allowlist — either allow DO's checker ranges for `location = /health` only, or use an external checker from your VPN.)
- **Logs:** `docker compose -f docker-compose.prod.yml logs -f --tail=100 <service>`. Failed Celery tasks also land in the Redis dead-letter list: `docker compose -f docker-compose.prod.yml exec redis redis-cli lrange celery:dlq 0 10`.
- **Alerts:** `send_alert` fans out on a best-effort basis to a Slack/Discord-compatible webhook (`ALERT_WEBHOOK_URL`) and SMTP email (`SMTP_*`, `ALERT_EMAIL_*`) for all levels. Twilio SMS (`TWILIO_*`, `ALERT_SMS_TO`) is sent for `critical` and `error` levels only. Configure at least one channel and test it after deployment; unset channels are skipped.

## 14. Updating the platform

```bash
cd ~/trading-desk
git pull
cd infra
docker compose -f docker-compose.prod.yml up -d --build   # rebuilds changed images,
                                                          # re-runs migrate, restarts services
docker system prune -f                                    # reclaim old image layers
```

Migrations run automatically via the `migrate` service before the backend starts. For zero-surprise upgrades, snapshot the droplet (or take a manual `pg_dump`) first.

## 15. Go-live checklist

- [ ] Worker task execution verified ([Section 8](#8-launch-everything)) — not just `ps` green
- [ ] DO Cloud Firewall active: only 22 (your IPs), 80, 443 inbound
- [ ] `docker compose ps` shows **no** published 5432/6379/8000
- [ ] Strong `POSTGRES_PASSWORD` + `JWT_SECRET` in `.env` (`chmod 600`), never committed
- [ ] TLS certificate valid, HTTP → HTTPS redirect works
- [ ] nginx IP allowlist restricted to your home/VPN IPs
- [ ] Your user registered; `REGISTRATION_ENABLED=false` set and backend restarted
- [ ] `ALPACA_PAPER=true` and `AUTO_EXECUTE_AI_SETUPS=false` until [Section 8.7](../WallStreet_Trading_Platform_Plan.md#87-paper-trading-protocol) paper validation passes
- [ ] Nightly `pg_dump` cron + droplet backups enabled
- [ ] Uptime alert on `/health`
- [ ] At least one alert channel configured and test-delivered (webhook, SMTP email, or Twilio SMS)
- [ ] GitHub Actions workflow green on `master`
- [ ] ≥60 paper-trading days complete and `/execution/paper-validation` passes before enabling live trading
- [ ] Operating procedure established: reset the equity peak with `POST /execution/reset-peak` after every Alpaca deposit or withdrawal
