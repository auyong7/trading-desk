# Local Development Deploy Guide

Step-by-step setup for running the full platform on your own machine. For production, see [`DEPLOY_DIGITALOCEAN.md`](DEPLOY_DIGITALOCEAN.md) instead — do not use the instructions below on a public host.

Two supported paths:
- **[Path A — Host-run](#path-a--host-run-recommended-for-development)**: DB/Redis in Docker, backend/frontend run directly on your machine. Best for active development (hot reload, debugger access, fast iteration).
- **[Path B — Full Docker](#path-b--full-docker-stack)**: everything in containers. Best for a quick end-to-end check without touching your local Python/Node setup.

## Prerequisites

- Docker + Docker Compose (only needed for Path B, or if you choose the Docker option in Path A step 1 — a Docker-free alternative is documented there)
- Python 3.11+
- Node 20+
- API keys for **Polygon** and **FRED** at minimum — everything else (Anthropic, Alpaca, Alpha Vantage, alert webhooks) degrades cleanly to disabled when unset, so you can run without them
- `git`

## 0. Clone and configure

```bash
git clone https://github.com/auyong7/trading-desk.git
cd trading-desk
cp .env.example .env
```

Edit `.env`:
- Fill in `POLYGON_API_KEY` and `FRED_API_KEY` at minimum
- Set `JWT_SECRET` to a random value: `openssl rand -hex 32`
- Leave `ANTHROPIC_API_KEY`, `ALPACA_API_KEY`/`ALPACA_SECRET_KEY` blank if you don't need AI or execution yet — those routes return `503` instead of erroring
- **Important — `DATABASE_URL` / `REDIS_URL` hosts depend on which path you use below:**
  - Path A (host-run backend): `localhost` — this is the `.env.example` default
  - Path B (backend in Docker): the compose service names — `timescaledb` and `redis` — because containers can't reach your host via `localhost`

## Path A — Host-run (recommended for development)

### 1. Start infrastructure only

**Option 1 — Docker:**
```bash
cd infra
docker compose up -d timescaledb redis
```

Ports are bound to `127.0.0.1` only (5433, 6380) — this is intentional, don't change it to `0.0.0.0`.

Verify both are healthy:
```bash
docker compose ps
```

> If images fail to pull in a restricted network, retry with `mirror.gcr.io` as the registry — a known workaround in some dev sandboxes.

**Option 2 — Native (no Docker):** install PostgreSQL and Redis directly on your machine instead:

```bash
sudo apt-get install postgresql postgresql-contrib redis-server
```

Then create the DB/user matching the app's expected credentials:
```bash
sudo -u postgres psql -c "CREATE USER trader WITH PASSWORD '123456';"
sudo -u postgres createdb -O trader trading
```

Verify:
```bash
psql -h localhost -U trader -d trading -c "SELECT 1;"   # prompts for the password above
redis-cli ping                                          # expect PONG
```

The initial migration ([`ec1851ab291b_initial_schema.py`](../../backend/alembic/versions/ec1851ab291b_initial_schema.py)) degrades gracefully without the TimescaleDB extension — hypertables are skipped rather than erroring — so plain PostgreSQL is enough for local dev. Install the [TimescaleDB extension](https://docs.timescale.com/self-hosted/latest/install/installation-linux/) too if you want real hypertable behavior.

With this option, skip `docker compose up`/`docker compose ps`/`docker compose stop` below — just manage `postgresql`/`redis-server` via your OS service manager (e.g. `sudo systemctl start postgresql redis-server`).

### 2. Backend

```bash
cd ../backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
alembic upgrade head
uvicorn app.main:app --reload
```

Use a venv rather than installing globally — `pip install -r requirements.txt` without one can downgrade packages shared with unrelated global tools (e.g. it pins `uvicorn==0.30.6`, which can conflict with other tools' version requirements).

Check `http://localhost:8000/health` — expect `{"status":"ok","db":"ok","redis":"ok",...}`. API docs are at `http://localhost:8000/docs`.

### 3. Celery worker + beat

Run each in its own terminal, from `backend/` (activate the venv first: `source .venv/bin/activate`):

```bash
PYTHONPATH=$PWD celery -A app.worker worker --loglevel=info
PYTHONPATH=$PWD celery -A app.worker beat --loglevel=info
```

`PYTHONPATH=$PWD` is required — the celery CLI drops the current working directory from `sys.path` after loading the app, so task-time imports fail without it. (The Docker image sets this automatically, which is why it's only needed here.)

On startup, confirm the worker log shows 5 task modules loaded and no `ModuleNotFoundError`.

### 4. Frontend

```bash
cd ../frontend
npm ci
npm run dev
```

Dashboard: `http://localhost:5173` (proxies API calls to `:8000`).

### 5. Create your account

Register via the login page, or:
```bash
curl -X POST http://localhost:8000/auth/register \
  -H "Content-Type: application/json" \
  -d '{"email":"you@example.com","password":"yourpassword"}'
```

Then set `REGISTRATION_ENABLED=false` in `.env` and restart the backend — this is a single-user platform; leaving registration open is a needless attack surface.

### Restarting after a reboot

The `timescaledb`/`redis` containers (and the Path B `backend`/`celery_worker`/`celery_beat`/`frontend` containers) have no `restart` policy, so they stay stopped after a machine reboot even if they were running before shutdown — this is why `psql`/`/health` will error until you bring them back up. `.env` setup, `pip install`, `npm ci`, and `alembic upgrade head` are one-time/idempotent and don't need to be redone; only the services need restarting:

**Docker (Option 1):**
```bash
cd infra
docker compose up -d timescaledb redis
docker compose ps          # confirm both show "healthy"
```

**Native (Option 2):**
```bash
sudo systemctl start postgresql redis-server
pg_lsclusters               # confirm your cluster shows "online", not "down"
redis-cli ping               # expect PONG
```

If `pg_lsclusters` shows the cluster as `down` after this, or `psql` fails with `no pg_hba.conf entry for host...`, see [Troubleshooting](#troubleshooting).

Then continue from [step 2 — Backend](#2-backend) onward as usual.

### Stopping things

- Frontend/celery: `Ctrl-C` in their terminal
- Backend: `kill $(pgrep -f 'uvicorn app.main' | head -1)` — avoid `pkill -f uvicorn`, which can kill the parent shell if you launched it inline
- Infra: `cd infra && docker compose stop timescaledb redis` (data persists in the `tsdb_data` volume; use `down -v` only if you want to wipe it)

## Path B — Full Docker stack

Runs backend, worker, beat, and frontend as containers alongside TimescaleDB/Redis. No local Python/Node install needed.

```bash
cd infra
docker compose up -d
```

This builds `backend/Dockerfile` and `frontend/Dockerfile` on first run (a few minutes). Once up:

- Dashboard: `http://localhost:8080`
- API: `http://localhost:8000`

Run migrations inside the backend container if they haven't applied automatically:
```bash
docker compose exec backend alembic upgrade head
```

View logs:
```bash
docker compose logs -f backend celery_worker celery_beat
```

Tear down:
```bash
docker compose down          # keep data
docker compose down -v       # also wipe the tsdb_data volume
```

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| `/health` shows `"db":"error"` | TimescaleDB container isn't healthy yet — `docker compose ps`, wait for the healthcheck |
| Celery worker `ModuleNotFoundError` on task run | Missing `PYTHONPATH=$PWD` (Path A only) |
| Frontend loads but API calls 404 | Vite dev proxy only matches specific path prefixes (`/auth`, `/data`, `/ai`, `/backtest`, `/execution`, `/risk`, `/analytics`, `/health`) — a new API prefix must be added to `vite.config.ts`'s proxy regex |
| AI / broker endpoints return 503 | Expected without `ANTHROPIC_API_KEY` / `ALPACA_API_KEY` — not a bug |
| `alembic upgrade head` fails on a fresh DB | Confirm `DATABASE_SYNC_URL` (not just `DATABASE_URL`) is set correctly — Alembic uses the sync URL |
| `psql: no pg_hba.conf entry for host "127.0.0.1"...` (Option 2, native Postgres only) | `sudo systemctl start postgresql` logged `Cluster is already running` but `pg_lsclusters` still shows it `down` — the running process is orphaned (stale/mismatched PID file) and was started with a temporary `hba_file` that's missing the auth rule for your app's connection. Fix: `sudo pg_ctlcluster <version> main stop --force && sudo rm -f /var/run/postgresql/<version>-main.pid && sudo systemctl start postgresql`, then re-check `pg_lsclusters` shows `online` before retrying |

## Next steps

Once running, see [`TESTING_STEPS.md`](TESTING_STEPS.md) to verify your setup end-to-end, or [`DEPLOY_DIGITALOCEAN.md`](DEPLOY_DIGITALOCEAN.md) when you're ready to move off your machine.
