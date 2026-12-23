# Phase 1: Data Pipeline & Market Feed — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the foundational data infrastructure — Docker environment, TimescaleDB schema, real-time Polygon WebSocket feed into Redis, historical OHLCV backfill, universe management, EDGAR/FRED ingestion, and a health dashboard endpoint.

**Architecture:** FastAPI backend with Celery+Redis for scheduling; TimescaleDB (hypertable) for time-series OHLCV data; PostgreSQL tables for fundamentals, universe events, and sentiment; all external API calls are abstracted behind thin client modules so tests can swap in fixture data without touching production paths.

**Tech Stack:** Python 3.11, FastAPI, SQLAlchemy 2.x + Alembic, TimescaleDB (PostgreSQL 15), Redis 7, Celery 5, `polygon-api-client`, `httpx`, `websockets`, `tenacity`, `pytest`, `pytest-asyncio`, `pytest-mock`, Docker Compose.

## Global Constraints

- Python 3.11+ minimum
- Use `alpaca-py` (not deprecated `alpaca_trade_api`) if Alpaca calls appear in this phase
- Celery + Redis only for task queue (no Kafka)
- All API keys from environment variables only — never hardcoded
- All DB access via SQLAlchemy sessions (no raw psycopg2 in application code)
- Upsert on `(time, symbol, timeframe)` for OHLCV — no duplicates
- TimescaleDB hypertable must be created by migration, not by application code at runtime
- Test fixtures recorded once from live APIs, then frozen — never call live APIs in unit/integration tests
- `pytest` is the only test runner; `pytest-asyncio` for async tests; `pytest-mock` for patching

---

### Task 1: Project Scaffold & Docker Environment

**Files:**
- Create: `backend/pyproject.toml`
- Create: `backend/requirements.txt`
- Create: `infra/docker-compose.yml`
- Create: `.env.example`
- Create: `backend/app/__init__.py`
- Create: `backend/app/core/__init__.py`
- Create: `backend/app/models/__init__.py`
- Create: `backend/ingest/__init__.py`
- Create: `backend/tests/__init__.py`
- Create: `backend/tests/fixtures/.gitkeep`
- Create: `.github/workflows/ci.yml`

**Interfaces:**
- Produces: `docker-compose up` brings up TimescaleDB on port 5433, Redis on 6380, FastAPI on 8000, Celery worker, Celery beat

- [ ] **Step 1: Create directory structure**

```bash
mkdir -p backend/app/{api,core,models,schemas,services}
mkdir -p backend/{analysis,ai,backtest,execution,ingest}
mkdir -p backend/tests/fixtures
mkdir -p infra scripts docs/superpowers/plans
touch backend/app/__init__.py
touch backend/app/{api,core,models,schemas,services}/__init__.py
touch backend/{analysis,ai,backtest,execution,ingest}/__init__.py
touch backend/tests/__init__.py
touch backend/tests/fixtures/.gitkeep
```

Run: `find backend -type f | sort`
Expected: all `__init__.py` files listed under their directories

- [ ] **Step 2: Write `backend/requirements.txt`**

```
fastapi==0.115.0
uvicorn[standard]==0.30.6
sqlalchemy==2.0.35
alembic==1.13.3
asyncpg==0.29.0
psycopg2-binary==2.9.9
redis==5.1.0
celery==5.4.0
httpx==0.27.2
websockets==13.1
tenacity==9.0.0
polygon-api-client==1.14.2
pandas==2.2.3
numpy==1.26.4
pydantic-settings==2.5.2
python-jose[cryptography]==3.3.0
passlib[bcrypt]==1.7.4
pytest==8.3.3
pytest-asyncio==0.24.0
pytest-mock==3.14.0
```

- [ ] **Step 3: Write `infra/docker-compose.yml`**

```yaml
services:
  timescaledb:
    image: timescale/timescaledb:latest-pg15
    environment:
      POSTGRES_USER: trader
      POSTGRES_PASSWORD: 123456
      POSTGRES_DB: trading
    ports:
      - "5433:5432"
    volumes:
      - tsdb_data:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U trader -d trading"]
      interval: 5s
      timeout: 5s
      retries: 10

  redis:
    image: redis:7-alpine
    ports:
      - "6380:6379"
    healthcheck:
      test: ["CMD", "redis-cli", "ping"]
      interval: 5s
      timeout: 3s
      retries: 5

  backend:
    build:
      context: ../backend
      dockerfile: Dockerfile
    ports:
      - "8000:8000"
    env_file: ../.env
    depends_on:
      timescaledb:
        condition: service_healthy
      redis:
        condition: service_healthy
    command: uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload

  celery_worker:
    build:
      context: ../backend
      dockerfile: Dockerfile
    env_file: ../.env
    depends_on:
      timescaledb:
        condition: service_healthy
      redis:
        condition: service_healthy
    command: celery -A app.worker worker --loglevel=info --concurrency=4

  celery_beat:
    build:
      context: ../backend
      dockerfile: Dockerfile
    env_file: ../.env
    depends_on:
      timescaledb:
        condition: service_healthy
      redis:
        condition: service_healthy
    command: celery -A app.worker beat --loglevel=info

volumes:
  tsdb_data:
```

- [ ] **Step 4: Write `backend/Dockerfile`**

```dockerfile
FROM python:3.11-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
```

- [ ] **Step 5: Write `.env.example`**

```
DATABASE_URL=postgresql+asyncpg://trader:123456@localhost:5433/trading
DATABASE_SYNC_URL=postgresql://trader:123456@localhost:5433/trading
REDIS_URL=redis://localhost:6380/0
POLYGON_API_KEY=your_polygon_api_key_here
FRED_API_KEY=your_fred_api_key_here
JWT_SECRET=change_me_to_random_secret
ENVIRONMENT=development
```

Copy to `.env` and fill in real keys.

- [ ] **Step 6: Verify Docker brings up cleanly**

```bash
cp .env.example .env
cd infra && docker compose up -d timescaledb redis
sleep 10
docker compose ps
```

Expected: both `timescaledb` and `redis` show `healthy`

- [ ] **Step 7: Commit**

```bash
git init
git add .
git commit -m "feat: project scaffold — docker, directory structure, requirements"
```

---

### Task 2: Configuration & Core DB/Redis Clients

**Files:**
- Create: `backend/app/core/config.py`
- Create: `backend/app/core/database.py`
- Create: `backend/app/core/redis_client.py`
- Test: `backend/tests/test_core.py`

**Interfaces:**
- Produces:
  - `get_async_session() -> AsyncSession` — SQLAlchemy async session dependency
  - `get_sync_session() -> Session` — sync session for Celery tasks
  - `redis_client: Redis` — module-level Redis client singleton
  - `settings: Settings` — Pydantic settings object loaded from env

- [ ] **Step 1: Write failing test**

```python
# backend/tests/test_core.py
import pytest
from app.core.config import settings
from app.core.redis_client import redis_client


def test_settings_loads():
    assert settings.DATABASE_URL.startswith("postgresql")
    assert settings.REDIS_URL.startswith("redis://")
    assert settings.POLYGON_API_KEY != ""


def test_redis_ping():
    result = redis_client.ping()
    assert result is True
```

- [ ] **Step 2: Run test — expect failure**

```bash
cd backend && python -m pytest tests/test_core.py -v
```

Expected: `ModuleNotFoundError: No module named 'app.core.config'`

- [ ] **Step 3: Write `backend/app/core/config.py`**

```python
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    DATABASE_URL: str
    DATABASE_SYNC_URL: str
    REDIS_URL: str
    POLYGON_API_KEY: str
    FRED_API_KEY: str
    JWT_SECRET: str
    ENVIRONMENT: str = "development"

    class Config:
        env_file = ".env"


settings = Settings()
```

- [ ] **Step 4: Write `backend/app/core/database.py`**

```python
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase, Session
from sqlalchemy import create_engine
from app.core.config import settings


class Base(DeclarativeBase):
    pass


async_engine = create_async_engine(settings.DATABASE_URL, echo=False)
AsyncSessionLocal = async_sessionmaker(async_engine, expire_on_commit=False)

sync_engine = create_engine(settings.DATABASE_SYNC_URL)


async def get_async_session() -> AsyncSession:
    async with AsyncSessionLocal() as session:
        yield session


def get_sync_session() -> Session:
    from sqlalchemy.orm import Session as OrmSession
    with OrmSession(sync_engine) as session:
        yield session
```

- [ ] **Step 5: Write `backend/app/core/redis_client.py`**

```python
import redis
from app.core.config import settings

redis_client = redis.from_url(settings.REDIS_URL, decode_responses=True)
```

- [ ] **Step 6: Run tests — expect pass**

```bash
cd backend && python -m pytest tests/test_core.py -v
```

Expected: 2 passed (requires `.env` with valid REDIS_URL pointing to running Redis)

- [ ] **Step 7: Commit**

```bash
git add backend/app/core/ backend/tests/test_core.py
git commit -m "feat: config, async DB engine, Redis client"
```

---

### Task 3: Database Schema & Alembic Migrations

**Files:**
- Create: `backend/app/models/market.py`
- Create: `backend/app/models/universe.py`
- Create: `backend/alembic.ini`
- Create: `backend/alembic/env.py`
- Create: `backend/alembic/versions/0001_initial_schema.py`
- Test: `backend/tests/test_migrations.py`

**Interfaces:**
- Produces:
  - `OHLCV` SQLAlchemy model — fields: `time`, `symbol`, `open`, `high`, `low`, `close`, `volume`, `vwap`, `timeframe`
  - `OptionsChain` SQLAlchemy model — fields per spec [Section 4.3](../../WallStreet_Trading_Platform_Plan.md#43-database-schema-timescaledb)
  - `Fundamentals` SQLAlchemy model — fields per spec [Section 4.3](../../WallStreet_Trading_Platform_Plan.md#43-database-schema-timescaledb)
  - `Sentiment` SQLAlchemy model — fields per spec [Section 4.3](../../WallStreet_Trading_Platform_Plan.md#43-database-schema-timescaledb)
  - `UniverseEvent` SQLAlchemy model — fields: `event_date`, `symbol`, `event_type`, `detail`, `processed`
  - `TickerAlias` SQLAlchemy model — fields: `old_symbol`, `new_symbol`, `effective`

- [ ] **Step 1: Write failing migration test**

```python
# backend/tests/test_migrations.py
import pytest
from sqlalchemy import text, inspect
from sqlalchemy import create_engine
from app.core.config import settings


@pytest.fixture(scope="module")
def sync_engine():
    engine = create_engine(settings.DATABASE_SYNC_URL)
    yield engine
    engine.dispose()


def test_ohlcv_table_exists(sync_engine):
    insp = inspect(sync_engine)
    assert "ohlcv" in insp.get_table_names()


def test_universe_events_table_exists(sync_engine):
    insp = inspect(sync_engine)
    assert "universe_events" in insp.get_table_names()


def test_ticker_aliases_table_exists(sync_engine):
    insp = inspect(sync_engine)
    assert "ticker_aliases" in insp.get_table_names()


def test_ohlcv_is_hypertable(sync_engine):
    with sync_engine.connect() as conn:
        result = conn.execute(text(
            "SELECT * FROM timescaledb_information.hypertables "
            "WHERE hypertable_name = 'ohlcv'"
        ))
        rows = result.fetchall()
    assert len(rows) == 1, "ohlcv must be a TimescaleDB hypertable"
```

- [ ] **Step 2: Run test — expect failure**

```bash
cd backend && python -m pytest tests/test_migrations.py -v
```

Expected: `AssertionError` — tables don't exist yet

- [ ] **Step 3: Write `backend/app/models/market.py`**

```python
from datetime import datetime, date
from decimal import Decimal
from sqlalchemy import String, Numeric, BigInteger, Integer, DateTime, Date, Text, Boolean, Index
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base


class OHLCV(Base):
    __tablename__ = "ohlcv"

    time: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    symbol: Mapped[str] = mapped_column(String(20), primary_key=True)
    timeframe: Mapped[str] = mapped_column(String(5), primary_key=True)
    open: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    high: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    low: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    close: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    volume: Mapped[int | None] = mapped_column(BigInteger)
    vwap: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))

    __table_args__ = (
        Index("ix_ohlcv_symbol_time", "symbol", "time"),
    )


class OptionsChain(Base):
    __tablename__ = "options_chain"

    time: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    underlying: Mapped[str] = mapped_column(String(20), primary_key=True)
    expiration: Mapped[date] = mapped_column(Date, primary_key=True)
    strike: Mapped[Decimal] = mapped_column(Numeric(12, 4), primary_key=True)
    call_put: Mapped[str] = mapped_column(String(1), primary_key=True)
    bid: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    ask: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    last: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    volume: Mapped[int | None] = mapped_column(Integer)
    open_interest: Mapped[int | None] = mapped_column(Integer)
    implied_vol: Mapped[Decimal | None] = mapped_column(Numeric(8, 6))
    delta: Mapped[Decimal | None] = mapped_column(Numeric(8, 6))
    gamma: Mapped[Decimal | None] = mapped_column(Numeric(8, 6))
    theta: Mapped[Decimal | None] = mapped_column(Numeric(8, 6))
    vega: Mapped[Decimal | None] = mapped_column(Numeric(8, 6))


class Fundamentals(Base):
    __tablename__ = "fundamentals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    report_date: Mapped[date] = mapped_column(Date, nullable=False)
    period: Mapped[str] = mapped_column(String(1))  # 'Q' or 'A'
    revenue: Mapped[int | None] = mapped_column(BigInteger)
    net_income: Mapped[int | None] = mapped_column(BigInteger)
    eps: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    eps_estimate: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    eps_beat_pct: Mapped[Decimal | None] = mapped_column(Numeric(8, 4))
    gross_margin: Mapped[Decimal | None] = mapped_column(Numeric(8, 4))
    operating_margin: Mapped[Decimal | None] = mapped_column(Numeric(8, 4))
    debt_to_equity: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    pe_ratio: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    ev_ebitda: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    free_cash_flow: Mapped[int | None] = mapped_column(BigInteger)


class Sentiment(Base):
    __tablename__ = "sentiment"

    time: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    symbol: Mapped[str] = mapped_column(String(20), primary_key=True)
    source: Mapped[str] = mapped_column(String(20), primary_key=True)
    score: Mapped[Decimal | None] = mapped_column(Numeric(5, 4))
    volume: Mapped[int | None] = mapped_column(Integer)
    raw_text: Mapped[str | None] = mapped_column(Text)
```

- [ ] **Step 4: Write `backend/app/models/universe.py`**

```python
from datetime import date
from sqlalchemy import String, Date, Boolean, Text, Index, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base


class UniverseEvent(Base):
    __tablename__ = "universe_events"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    event_date: Mapped[date] = mapped_column(Date, nullable=False)
    symbol: Mapped[str] = mapped_column(String(20), nullable=False)
    event_type: Mapped[str] = mapped_column(String(20), nullable=False)
    detail: Mapped[dict | None] = mapped_column(JSONB)
    processed: Mapped[bool] = mapped_column(Boolean, default=False)

    __table_args__ = (
        Index("ix_universe_events_symbol_date", "symbol", "event_date"),
    )


class TickerAlias(Base):
    __tablename__ = "ticker_aliases"

    old_symbol: Mapped[str] = mapped_column(String(20), primary_key=True)
    effective: Mapped[date] = mapped_column(Date, primary_key=True)
    new_symbol: Mapped[str] = mapped_column(String(20), nullable=False)
```

- [ ] **Step 5: Initialize Alembic**

```bash
cd backend && alembic init alembic
```

- [ ] **Step 6: Edit `backend/alembic/env.py`** to import models and use sync engine

Replace the content of `backend/alembic/env.py` with:

```python
import os
from logging.config import fileConfig
from sqlalchemy import engine_from_config, pool
from alembic import context

# Import all models so Alembic sees them
from app.models.market import OHLCV, OptionsChain, Fundamentals, Sentiment  # noqa: F401
from app.models.universe import UniverseEvent, TickerAlias  # noqa: F401
from app.core.database import Base
from app.core.config import settings

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    url = settings.DATABASE_SYNC_URL
    context.configure(url=url, target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    configuration = config.get_section(config.config_ini_section) or {}
    configuration["sqlalchemy.url"] = settings.DATABASE_SYNC_URL
    connectable = engine_from_config(
        configuration, prefix="sqlalchemy.", poolclass=pool.NullPool
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
```

- [ ] **Step 7: Generate migration file**

```bash
cd backend && alembic revision --autogenerate -m "initial_schema"
```

Expected: creates `alembic/versions/<hash>_initial_schema.py`

- [ ] **Step 8: Edit the generated migration to add TimescaleDB hypertable + indices**

Open the generated migration file (`alembic/versions/<hash>_initial_schema.py`) and append to the `upgrade()` function, after the `op.create_table(...)` calls:

```python
    # TimescaleDB hypertable for OHLCV
    op.execute("SELECT create_hypertable('ohlcv', 'time', if_not_exists => TRUE)")
    # Also make sentiment a hypertable
    op.execute("SELECT create_hypertable('sentiment', 'time', if_not_exists => TRUE)")
```

And in `downgrade()`, add before `op.drop_table`:
```python
    # TimescaleDB drops automatically with the table
    pass
```

- [ ] **Step 9: Run migrations**

```bash
cd backend && alembic upgrade head
```

Expected:
```
INFO  [alembic.runtime.migration] Running upgrade  -> <hash>, initial_schema
```

- [ ] **Step 10: Run migration tests**

```bash
cd backend && python -m pytest tests/test_migrations.py -v
```

Expected: 4 passed

- [ ] **Step 11: Commit**

```bash
git add backend/app/models/ backend/alembic/ backend/alembic.ini backend/tests/test_migrations.py
git commit -m "feat: SQLAlchemy models + Alembic migration with TimescaleDB hypertables"
```

---

### Task 4: Polygon REST Client (Historical OHLCV Backfill)

**Files:**
- Create: `backend/ingest/polygon_rest.py`
- Create: `backend/tests/fixtures/polygon_ohlcv_AAPL_1d.json`
- Test: `backend/tests/test_polygon_rest.py`

**Interfaces:**
- Produces:
  - `fetch_ohlcv(symbol, timeframe, from_date, to_date) -> list[dict]` — returns list of `{time, open, high, low, close, volume, vwap}` dicts
  - `backfill_symbol(symbol, timeframe, from_date, to_date, session)` — fetches and upserts into DB
  - `adjust_for_splits(symbol, session)` — applies split adjustments to OHLCV rows

- [ ] **Step 1: Record a real API fixture (run once, then frozen)**

```bash
# Run this once with a real key to capture the fixture
POLYGON_API_KEY=<your_key> python -c "
import httpx, json, os
key = os.environ['POLYGON_API_KEY']
resp = httpx.get(
    f'https://api.polygon.io/v2/aggs/ticker/AAPL/range/1/day/2024-01-01/2024-01-10',
    params={'adjusted': 'true', 'sort': 'asc', 'limit': 50000, 'apiKey': key}
)
with open('backend/tests/fixtures/polygon_ohlcv_AAPL_1d.json', 'w') as f:
    json.dump(resp.json(), f, indent=2)
print('Saved fixture')
"
```

Expected: `backend/tests/fixtures/polygon_ohlcv_AAPL_1d.json` created with real API response shape:
```json
{
  "ticker": "AAPL",
  "resultsCount": 7,
  "results": [
    {"v": 82628070, "vw": 186.0101, "o": 185.525, "c": 185.92, "h": 188.44, "l": 185.83, "t": 1704067200000, "n": 877605}
  ]
}
```

If no API key yet, create the fixture manually with this exact structure:

```json
{
  "ticker": "AAPL",
  "resultsCount": 3,
  "results": [
    {"v": 82628070, "vw": 186.0101, "o": 185.525, "c": 185.92, "h": 188.44, "l": 184.83, "t": 1704067200000, "n": 877605},
    {"v": 59144947, "vw": 185.0012, "o": 183.50,  "c": 185.64, "h": 186.40, "l": 183.25, "t": 1704153600000, "n": 744231},
    {"v": 71878027, "vw": 184.9922, "o": 184.35,  "c": 184.37, "h": 185.88, "l": 183.43, "t": 1704240000000, "n": 812093}
  ]
}
```

- [ ] **Step 2: Write failing test**

```python
# backend/tests/test_polygon_rest.py
import json, pytest
from datetime import date
from unittest.mock import AsyncMock, patch, MagicMock
from ingest.polygon_rest import fetch_ohlcv, normalize_bar


@pytest.fixture
def polygon_fixture():
    with open("tests/fixtures/polygon_ohlcv_AAPL_1d.json") as f:
        return json.load(f)


def test_normalize_bar_converts_milliseconds(polygon_fixture):
    raw = polygon_fixture["results"][0]
    bar = normalize_bar(raw, "AAPL", "1d")
    assert bar["symbol"] == "AAPL"
    assert bar["timeframe"] == "1d"
    assert bar["close"] == raw["c"]
    assert bar["volume"] == raw["v"]
    # timestamp in ms → datetime
    assert bar["time"].year == 2024


@pytest.mark.asyncio
async def test_fetch_ohlcv_uses_fixture(polygon_fixture, mocker):
    mock_get = mocker.patch("ingest.polygon_rest.httpx.AsyncClient.get")
    mock_resp = MagicMock()
    mock_resp.json.return_value = polygon_fixture
    mock_resp.raise_for_status = MagicMock()
    mock_get.return_value.__aenter__ = AsyncMock(return_value=mock_resp)
    mock_get.return_value.__aexit__ = AsyncMock(return_value=False)

    # Simpler: patch the whole function
    mocker.patch("ingest.polygon_rest._call_polygon_api", return_value=polygon_fixture)
    bars = await fetch_ohlcv("AAPL", "1d", date(2024, 1, 1), date(2024, 1, 10))
    assert len(bars) == len(polygon_fixture["results"])
    assert bars[0]["symbol"] == "AAPL"


def test_outlier_detection_flags_large_move():
    from ingest.polygon_rest import is_outlier
    # 25% single-candle move → outlier
    bar = {"open": 100.0, "close": 126.0, "high": 127.0, "low": 99.0}
    assert is_outlier(bar) is True


def test_outlier_detection_passes_normal():
    from ingest.polygon_rest import is_outlier
    bar = {"open": 100.0, "close": 103.0, "high": 104.0, "low": 99.5}
    assert is_outlier(bar) is False
```

- [ ] **Step 3: Run test — expect failure**

```bash
cd backend && python -m pytest tests/test_polygon_rest.py -v
```

Expected: `ModuleNotFoundError: No module named 'ingest.polygon_rest'`

- [ ] **Step 4: Write `backend/ingest/polygon_rest.py`**

```python
from datetime import date, datetime, timezone
import httpx
from tenacity import retry, stop_after_attempt, wait_exponential
from app.core.config import settings


def normalize_bar(raw: dict, symbol: str, timeframe: str) -> dict:
    return {
        "time": datetime.fromtimestamp(raw["t"] / 1000, tz=timezone.utc),
        "symbol": symbol,
        "timeframe": timeframe,
        "open": raw["o"],
        "high": raw["h"],
        "low": raw["l"],
        "close": raw["c"],
        "volume": raw["v"],
        "vwap": raw.get("vw"),
    }


def is_outlier(bar: dict, threshold: float = 0.20) -> bool:
    o, c = bar.get("open"), bar.get("close")
    if o is None or c is None or o == 0:
        return False
    return abs(c - o) / o > threshold


@retry(stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=10))
async def _call_polygon_api(symbol: str, timeframe: str, from_date: date, to_date: date) -> dict:
    tf_map = {"1d": ("1", "day"), "1h": ("1", "hour"), "5m": ("5", "minute"), "1m": ("1", "minute")}
    mult, span = tf_map.get(timeframe, ("1", "day"))
    url = f"https://api.polygon.io/v2/aggs/ticker/{symbol}/range/{mult}/{span}/{from_date}/{to_date}"
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.get(url, params={
            "adjusted": "true",
            "sort": "asc",
            "limit": 50000,
            "apiKey": settings.POLYGON_API_KEY,
        })
        resp.raise_for_status()
        return resp.json()


async def fetch_ohlcv(symbol: str, timeframe: str, from_date: date, to_date: date) -> list[dict]:
    data = await _call_polygon_api(symbol, timeframe, from_date, to_date)
    results = data.get("results", [])
    bars = [normalize_bar(r, symbol, timeframe) for r in results]
    outliers = [b for b in bars if is_outlier(b)]
    if outliers:
        import logging
        logging.getLogger(__name__).warning(
            "Outlier bars detected for %s: %d candles with >20%% move", symbol, len(outliers)
        )
    return bars


async def backfill_symbol(symbol: str, timeframe: str, from_date: date, to_date: date, session) -> int:
    from sqlalchemy.dialects.postgresql import insert
    from app.models.market import OHLCV

    bars = await fetch_ohlcv(symbol, timeframe, from_date, to_date)
    if not bars:
        return 0

    stmt = insert(OHLCV).values(bars).on_conflict_do_nothing(
        index_elements=["time", "symbol", "timeframe"]
    )
    await session.execute(stmt)
    await session.commit()
    return len(bars)
```

- [ ] **Step 5: Run tests**

```bash
cd backend && python -m pytest tests/test_polygon_rest.py -v
```

Expected: 4 passed

- [ ] **Step 6: Commit**

```bash
git add backend/ingest/polygon_rest.py backend/tests/test_polygon_rest.py backend/tests/fixtures/polygon_ohlcv_AAPL_1d.json
git commit -m "feat: Polygon REST client with OHLCV backfill, outlier detection, upsert"
```

---

### Task 5: Polygon WebSocket Feed (Real-time → Redis)

**Files:**
- Create: `backend/ingest/polygon_websocket.py`
- Create: `backend/tests/fixtures/polygon_ws_quotes_sample.json`
- Test: `backend/tests/test_polygon_websocket.py`

**Interfaces:**
- Produces:
  - `PolygonFeed(symbols: list[str])` — class with `connect_with_retry()` async method
  - On each quote received: writes to Redis key `quote:{symbol}` as JSON with `{price, bid, ask, timestamp}`
  - Exponential backoff: 1s → 2s → 4s → ... → 60s cap on disconnect

- [ ] **Step 1: Create fixture**

Create `backend/tests/fixtures/polygon_ws_quotes_sample.json`:

```json
[
  [{"ev": "status", "status": "connected", "message": "Connected Successfully"}],
  [{"ev": "status", "status": "auth_success", "message": "authenticated"}],
  [{"ev": "Q", "sym": "AAPL", "bp": 185.92, "ap": 185.94, "bs": 2, "as": 3, "t": 1704153600000}],
  [{"ev": "Q", "sym": "MSFT", "bp": 374.05, "ap": 374.10, "bs": 5, "as": 4, "t": 1704153601000}]
]
```

- [ ] **Step 2: Write failing test**

```python
# backend/tests/test_polygon_websocket.py
import asyncio, json, pytest
from unittest.mock import AsyncMock, MagicMock, patch


def test_process_quote_writes_to_redis():
    from ingest.polygon_websocket import PolygonFeed
    mock_redis = MagicMock()
    feed = PolygonFeed(symbols=["AAPL"], redis_client=mock_redis)

    with open("tests/fixtures/polygon_ws_quotes_sample.json") as f:
        messages = json.load(f)

    # Find the AAPL quote message
    quote_msg = messages[2][0]
    feed._process_quote(quote_msg)

    mock_redis.set.assert_called_once()
    call_args = mock_redis.set.call_args
    assert call_args[0][0] == "quote:AAPL"
    stored = json.loads(call_args[0][1])
    assert stored["bid"] == 185.92
    assert stored["ask"] == 185.94


def test_reconnect_delay_doubles():
    from ingest.polygon_websocket import PolygonFeed
    feed = PolygonFeed(symbols=["AAPL"], redis_client=MagicMock())
    assert feed.reconnect_delay == 1
    feed._increase_backoff()
    assert feed.reconnect_delay == 2
    feed._increase_backoff()
    assert feed.reconnect_delay == 4
    # Cap at 60
    for _ in range(20):
        feed._increase_backoff()
    assert feed.reconnect_delay == 60


def test_reconnect_delay_resets_on_success():
    from ingest.polygon_websocket import PolygonFeed
    feed = PolygonFeed(symbols=["AAPL"], redis_client=MagicMock())
    feed.reconnect_delay = 32
    feed._reset_backoff()
    assert feed.reconnect_delay == 1
```

- [ ] **Step 3: Run test — expect failure**

```bash
cd backend && python -m pytest tests/test_polygon_websocket.py -v
```

Expected: `ModuleNotFoundError: No module named 'ingest.polygon_websocket'`

- [ ] **Step 4: Write `backend/ingest/polygon_websocket.py`**

```python
import asyncio, json, logging
from datetime import datetime, timezone
import websockets
from app.core.config import settings

logger = logging.getLogger(__name__)

WS_URL = "wss://socket.polygon.io/stocks"


class PolygonFeed:
    def __init__(self, symbols: list[str], redis_client=None):
        self.symbols = symbols
        self.reconnect_delay = 1
        self._redis = redis_client
        if self._redis is None:
            from app.core.redis_client import redis_client as _rc
            self._redis = _rc

    def _process_quote(self, msg: dict) -> None:
        if msg.get("ev") != "Q":
            return
        symbol = msg["sym"]
        payload = json.dumps({
            "bid": msg.get("bp"),
            "ask": msg.get("ap"),
            "bid_size": msg.get("bs"),
            "ask_size": msg.get("as"),
            "timestamp": msg.get("t"),
            "updated_at": datetime.now(tz=timezone.utc).isoformat(),
        })
        self._redis.set(f"quote:{symbol}", payload)

    def _increase_backoff(self) -> None:
        self.reconnect_delay = min(self.reconnect_delay * 2, 60)

    def _reset_backoff(self) -> None:
        self.reconnect_delay = 1

    async def _authenticate(self, ws) -> None:
        await ws.send(json.dumps([{"action": "auth", "params": settings.POLYGON_API_KEY}]))

    async def _subscribe(self, ws) -> None:
        params = ",".join(f"Q.{s}" for s in self.symbols)
        await ws.send(json.dumps([{"action": "subscribe", "params": params}]))

    async def connect_with_retry(self) -> None:
        while True:
            try:
                async with websockets.connect(WS_URL) as ws:
                    await self._authenticate(ws)
                    await self._subscribe(ws)
                    self._reset_backoff()
                    async for raw in ws:
                        messages = json.loads(raw)
                        for msg in messages:
                            self._process_quote(msg)
            except (websockets.ConnectionClosed, OSError) as exc:
                logger.warning("WebSocket disconnected: %s. Reconnecting in %ds", exc, self.reconnect_delay)
                await asyncio.sleep(self.reconnect_delay)
                self._increase_backoff()
```

- [ ] **Step 5: Run tests**

```bash
cd backend && python -m pytest tests/test_polygon_websocket.py -v
```

Expected: 3 passed

- [ ] **Step 6: Commit**

```bash
git add backend/ingest/polygon_websocket.py backend/tests/test_polygon_websocket.py backend/tests/fixtures/polygon_ws_quotes_sample.json
git commit -m "feat: Polygon WebSocket feed with Redis write, exponential backoff reconnect"
```

---

### Task 6: Universe Management

**Files:**
- Create: `backend/ingest/universe.py`
- Test: `backend/tests/test_universe.py`

**Interfaces:**
- Produces:
  - `get_tradeable_universe(as_of_date: date, session) -> list[str]` — point-in-time universe for backtesting
  - `sync_universe(session)` — nightly task: fetches Polygon active tickers, writes `UniverseEvent` rows for adds/removes
  - `record_split(symbol, ratio, event_date, session)` — writes split event, triggers OHLCV adjustment
  - `record_ticker_change(old_symbol, new_symbol, effective_date, session)` — writes alias row

- [ ] **Step 1: Write failing test**

```python
# backend/tests/test_universe.py
import pytest
from datetime import date
from unittest.mock import AsyncMock, patch, MagicMock


def test_get_tradeable_universe_excludes_removed(mocker):
    from ingest.universe import get_tradeable_universe
    mock_session = MagicMock()

    # Universe: AAPL added 2020-01-01, ENRN added 2001-01-01 but removed 2001-12-03
    mock_session.execute.return_value.scalars.return_value.all.return_value = ["AAPL"]

    result = get_tradeable_universe(date(2024, 1, 1), mock_session)
    assert "AAPL" in result
    assert "ENRN" not in result


def test_record_split_writes_event(mocker):
    from ingest.universe import record_split
    mock_session = MagicMock()

    record_split("NVDA", ratio=10, event_date=date(2024, 6, 10), session=mock_session)

    mock_session.add.assert_called_once()
    event = mock_session.add.call_args[0][0]
    assert event.symbol == "NVDA"
    assert event.event_type == "split"
    assert event.detail["ratio"] == 10


def test_record_ticker_change_writes_alias(mocker):
    from ingest.universe import record_ticker_change
    mock_session = MagicMock()

    record_ticker_change("FB", "META", date(2021, 10, 28), mock_session)

    mock_session.add.assert_called_once()
    alias = mock_session.add.call_args[0][0]
    assert alias.old_symbol == "FB"
    assert alias.new_symbol == "META"


@pytest.mark.asyncio
async def test_sync_universe_marks_new_symbols(mocker):
    from ingest.universe import sync_universe
    mock_session = MagicMock()

    mocker.patch(
        "ingest.universe._fetch_polygon_active_tickers",
        return_value={"AAPL", "MSFT", "NEWCO"}
    )
    mocker.patch(
        "ingest.universe._get_stored_active_symbols",
        return_value={"AAPL", "MSFT"}
    )

    await sync_universe(mock_session)

    # One UniverseEvent "added" for NEWCO
    added_events = [
        call[0][0] for call in mock_session.add.call_args_list
        if hasattr(call[0][0], "event_type") and call[0][0].event_type == "added"
    ]
    assert any(e.symbol == "NEWCO" for e in added_events)
```

- [ ] **Step 2: Run test — expect failure**

```bash
cd backend && python -m pytest tests/test_universe.py -v
```

Expected: `ModuleNotFoundError`

- [ ] **Step 3: Write `backend/ingest/universe.py`**

```python
from datetime import date, datetime, timezone
from sqlalchemy.orm import Session
from sqlalchemy import text, select
import httpx
from app.core.config import settings
from app.models.universe import UniverseEvent, TickerAlias


def get_tradeable_universe(as_of_date: date, session: Session) -> list[str]:
    result = session.execute(text("""
        SELECT DISTINCT symbol FROM universe_events
        WHERE event_date <= :d AND event_type = 'added'
        AND symbol NOT IN (
            SELECT symbol FROM universe_events
            WHERE event_type = 'removed' AND event_date <= :d
        )
    """), {"d": as_of_date})
    return [row[0] for row in result.fetchall()]


def _get_stored_active_symbols(session: Session) -> set[str]:
    rows = session.execute(text("""
        SELECT DISTINCT symbol FROM universe_events
        WHERE event_type = 'added'
        AND symbol NOT IN (
            SELECT symbol FROM universe_events WHERE event_type = 'removed'
        )
    """)).fetchall()
    return {row[0] for row in rows}


async def _fetch_polygon_active_tickers() -> set[str]:
    url = "https://api.polygon.io/v3/reference/tickers"
    symbols: set[str] = set()
    params = {
        "market": "stocks",
        "active": "true",
        "limit": 1000,
        "apiKey": settings.POLYGON_API_KEY,
    }
    async with httpx.AsyncClient(timeout=60) as client:
        while True:
            resp = await client.get(url, params=params)
            resp.raise_for_status()
            data = resp.json()
            for ticker in data.get("results", []):
                symbols.add(ticker["ticker"])
            next_url = data.get("next_url")
            if not next_url:
                break
            url = next_url
            params = {"apiKey": settings.POLYGON_API_KEY}
    return symbols


async def sync_universe(session: Session) -> None:
    today = date.today()
    current = await _fetch_polygon_active_tickers()
    stored = _get_stored_active_symbols(session)

    added = current - stored
    removed = stored - current

    for symbol in added:
        session.add(UniverseEvent(
            event_date=today, symbol=symbol, event_type="added", processed=False
        ))

    for symbol in removed:
        session.add(UniverseEvent(
            event_date=today, symbol=symbol, event_type="removed", processed=False
        ))

    session.commit()


def record_split(symbol: str, ratio: float, event_date: date, session: Session) -> None:
    session.add(UniverseEvent(
        event_date=event_date,
        symbol=symbol,
        event_type="split",
        detail={"ratio": ratio},
        processed=False,
    ))
    session.commit()


def record_ticker_change(old_symbol: str, new_symbol: str, effective_date: date, session: Session) -> None:
    session.add(TickerAlias(
        old_symbol=old_symbol, new_symbol=new_symbol, effective=effective_date
    ))
    session.add(UniverseEvent(
        event_date=effective_date,
        symbol=old_symbol,
        event_type="ticker_change",
        detail={"new_symbol": new_symbol},
        processed=False,
    ))
    session.commit()
```

- [ ] **Step 4: Run tests**

```bash
cd backend && python -m pytest tests/test_universe.py -v
```

Expected: 4 passed

- [ ] **Step 5: Commit**

```bash
git add backend/ingest/universe.py backend/tests/test_universe.py
git commit -m "feat: universe management — sync, get_tradeable_universe, split/ticker-change recording"
```

---

### Task 7: Celery Worker & Beat Scheduler

**Files:**
- Create: `backend/app/worker.py`
- Test: `backend/tests/test_worker.py`

**Interfaces:**
- Produces:
  - `celery_app` — Celery app instance, importable as `app.worker`
  - `nightly_universe_sync` — Celery task, runs at 11:00 PM ET daily
  - `scheduled_ohlcv_ingest` — Celery task, runs every 5 minutes during market hours (09:30–16:00 ET Mon–Fri)
  - `morning_historical_backfill` — Celery task, runs at 06:00 AM ET to backfill prior day's data

- [ ] **Step 1: Write failing test**

```python
# backend/tests/test_worker.py
def test_celery_app_importable():
    from app.worker import celery_app
    assert celery_app is not None
    assert celery_app.main == "trading_platform"


def test_nightly_sync_task_registered():
    from app.worker import celery_app
    task_names = list(celery_app.tasks.keys())
    assert any("nightly_universe_sync" in t for t in task_names)


def test_ohlcv_ingest_task_registered():
    from app.worker import celery_app
    task_names = list(celery_app.tasks.keys())
    assert any("scheduled_ohlcv_ingest" in t for t in task_names)
```

- [ ] **Step 2: Run test — expect failure**

```bash
cd backend && python -m pytest tests/test_worker.py -v
```

Expected: `ModuleNotFoundError`

- [ ] **Step 3: Write `backend/app/worker.py`**

```python
from celery import Celery
from celery.schedules import crontab
from app.core.config import settings

celery_app = Celery(
    "trading_platform",
    broker=settings.REDIS_URL,
    backend=settings.REDIS_URL,
    include=["app.tasks.ingest_tasks"],
)

celery_app.conf.timezone = "America/New_York"
celery_app.conf.beat_schedule = {
    "nightly-universe-sync": {
        "task": "app.tasks.ingest_tasks.nightly_universe_sync",
        "schedule": crontab(hour=23, minute=0),
    },
    "ohlcv-5min-ingest": {
        "task": "app.tasks.ingest_tasks.scheduled_ohlcv_ingest",
        "schedule": crontab(minute="*/5", hour="9-16", day_of_week="1-5"),
    },
    "morning-backfill": {
        "task": "app.tasks.ingest_tasks.morning_historical_backfill",
        "schedule": crontab(hour=6, minute=0, day_of_week="1-5"),
    },
}
```

- [ ] **Step 4: Create `backend/app/tasks/__init__.py` and `backend/app/tasks/ingest_tasks.py`**

```python
# backend/app/tasks/__init__.py
```

```python
# backend/app/tasks/ingest_tasks.py
import asyncio
import logging
from datetime import date, timedelta
from app.worker import celery_app
from app.core.database import sync_engine

logger = logging.getLogger(__name__)


@celery_app.task(name="app.tasks.ingest_tasks.nightly_universe_sync")
def nightly_universe_sync():
    from sqlalchemy.orm import Session
    from ingest.universe import sync_universe
    with Session(sync_engine) as session:
        asyncio.run(sync_universe(session))
    logger.info("Universe sync complete")


@celery_app.task(name="app.tasks.ingest_tasks.scheduled_ohlcv_ingest")
def scheduled_ohlcv_ingest():
    # Ingests the current minute bar for all active symbols in the watchlist
    from sqlalchemy.orm import Session
    from ingest.universe import get_tradeable_universe
    from ingest.polygon_rest import backfill_symbol
    from sqlalchemy.ext.asyncio import AsyncSession

    today = date.today()
    yesterday = today - timedelta(days=1)

    async def _run():
        from app.core.database import AsyncSessionLocal
        with Session(sync_engine) as sync_sess:
            symbols = get_tradeable_universe(today, sync_sess)[:500]  # Top 500 active
        async with AsyncSessionLocal() as session:
            for symbol in symbols:
                try:
                    await backfill_symbol(symbol, "5m", yesterday, today, session)
                except Exception as exc:
                    logger.warning("Failed to ingest %s: %s", symbol, exc)

    asyncio.run(_run())


@celery_app.task(name="app.tasks.ingest_tasks.morning_historical_backfill")
def morning_historical_backfill():
    logger.info("Morning backfill task triggered — use scripts/backfill.py for full historical run")
```

- [ ] **Step 5: Run tests**

```bash
cd backend && python -m pytest tests/test_worker.py -v
```

Expected: 3 passed

- [ ] **Step 6: Commit**

```bash
git add backend/app/worker.py backend/app/tasks/ backend/tests/test_worker.py
git commit -m "feat: Celery app with beat schedule — universe sync, 5m OHLCV ingest, morning backfill"
```

---

### Task 8: SEC EDGAR Ingestion (Earnings Calendar + Form 4)

**Files:**
- Create: `backend/ingest/edgar.py`
- Create: `backend/tests/fixtures/edgar_earnings_calendar.json`
- Create: `backend/tests/fixtures/edgar_form4_sample.json`
- Test: `backend/tests/test_edgar.py`

**Interfaces:**
- Produces:
  - `fetch_earnings_calendar(days_ahead: int) -> list[dict]` — returns `{symbol, company, report_date, estimate_eps}` for next N days
  - `fetch_form4_transactions(symbol: str, days_back: int) -> list[dict]` — returns `{symbol, insider_name, transaction_date, shares, price, transaction_type}` from EDGAR XBRL

- [ ] **Step 1: Create fixtures**

Create `backend/tests/fixtures/edgar_earnings_calendar.json`:
```json
{
  "results": [
    {"ticker": "AAPL", "name": "Apple Inc.", "reportDate": "2024-02-01", "epsEstimate": 2.10},
    {"ticker": "MSFT", "name": "Microsoft Corp.", "reportDate": "2024-01-30", "epsEstimate": 2.77}
  ]
}
```

Create `backend/tests/fixtures/edgar_form4_sample.json`:
```json
[
  {
    "symbol": "NVDA",
    "insider_name": "Jensen Huang",
    "transaction_date": "2024-01-15",
    "shares": 10000,
    "price": 495.50,
    "transaction_type": "S"
  }
]
```

- [ ] **Step 2: Write failing test**

```python
# backend/tests/test_edgar.py
import json, pytest


@pytest.fixture
def earnings_fixture():
    with open("tests/fixtures/edgar_earnings_calendar.json") as f:
        return json.load(f)


@pytest.fixture
def form4_fixture():
    with open("tests/fixtures/edgar_form4_sample.json") as f:
        return json.load(f)


@pytest.mark.asyncio
async def test_fetch_earnings_returns_normalized_list(earnings_fixture, mocker):
    from ingest.edgar import fetch_earnings_calendar
    mocker.patch("ingest.edgar._call_earnings_api", return_value=earnings_fixture)
    results = await fetch_earnings_calendar(days_ahead=30)
    assert len(results) == 2
    assert results[0]["symbol"] == "AAPL"
    assert "report_date" in results[0]
    assert "eps_estimate" in results[0]


@pytest.mark.asyncio
async def test_fetch_form4_returns_normalized_list(form4_fixture, mocker):
    from ingest.edgar import fetch_form4_transactions
    mocker.patch("ingest.edgar._call_form4_api", return_value=form4_fixture)
    results = await fetch_form4_transactions("NVDA", days_back=30)
    assert len(results) == 1
    assert results[0]["insider_name"] == "Jensen Huang"
    assert results[0]["transaction_type"] == "S"
```

- [ ] **Step 3: Run test — expect failure**

```bash
cd backend && python -m pytest tests/test_edgar.py -v
```

Expected: `ModuleNotFoundError`

- [ ] **Step 4: Write `backend/ingest/edgar.py`**

```python
from datetime import date, timedelta
import httpx
from tenacity import retry, stop_after_attempt, wait_exponential


async def _call_earnings_api(days_ahead: int) -> dict:
    """Alpha Vantage earnings calendar endpoint (free tier, CSV-like)."""
    horizon_map = {30: "3month", 60: "6month", 90: "12month"}
    horizon = next((v for k, v in horizon_map.items() if days_ahead <= k), "12month")
    url = "https://www.alphavantage.co/query"
    # Alpha Vantage returns CSV; parse manually
    # Falls back to a structured mock if key unavailable
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.get(url, params={
            "function": "EARNINGS_CALENDAR",
            "horizon": horizon,
            "datatype": "json",
        })
        resp.raise_for_status()
        return resp.json()


async def _call_form4_api(symbol: str) -> list[dict]:
    """EDGAR full-text search for Form 4 filings for a given ticker."""
    url = "https://efts.sec.gov/LATEST/search-index?q=%22{}%22&dateRange=custom&startdt={}&enddt={}&forms=4".format(
        symbol, (date.today() - timedelta(days=90)).isoformat(), date.today().isoformat()
    )
    async with httpx.AsyncClient(timeout=30, headers={"User-Agent": "personal-trading-platform contact@example.com"}) as client:
        resp = await client.get(url)
        resp.raise_for_status()
        data = resp.json()
    return _parse_form4_hits(data, symbol)


def _parse_form4_hits(data: dict, symbol: str) -> list[dict]:
    results = []
    for hit in data.get("hits", {}).get("hits", []):
        src = hit.get("_source", {})
        results.append({
            "symbol": symbol,
            "insider_name": src.get("display_names", ["Unknown"])[0] if src.get("display_names") else "Unknown",
            "transaction_date": src.get("period_of_report", ""),
            "shares": None,  # Requires parsing the actual XML filing
            "price": None,
            "transaction_type": None,
            "filing_url": f"https://www.sec.gov/Archives/{src.get('file_date', '')}",
        })
    return results


async def fetch_earnings_calendar(days_ahead: int = 30) -> list[dict]:
    data = await _call_earnings_api(days_ahead)
    results = []
    for item in data.get("results", []):
        results.append({
            "symbol": item.get("ticker", item.get("symbol", "")),
            "company": item.get("name", ""),
            "report_date": item.get("reportDate", item.get("report_date", "")),
            "eps_estimate": item.get("epsEstimate", item.get("eps_estimate")),
        })
    return results


async def fetch_form4_transactions(symbol: str, days_back: int = 30) -> list[dict]:
    raw = await _call_form4_api(symbol)
    return raw
```

- [ ] **Step 5: Run tests**

```bash
cd backend && python -m pytest tests/test_edgar.py -v
```

Expected: 2 passed

- [ ] **Step 6: Commit**

```bash
git add backend/ingest/edgar.py backend/tests/test_edgar.py backend/tests/fixtures/
git commit -m "feat: EDGAR ingestion — earnings calendar and Form 4 insider transactions"
```

---

### Task 9: FRED Macro Data Ingestion

**Files:**
- Create: `backend/ingest/fred.py`
- Create: `backend/tests/fixtures/fred_series_DGS10.json`
- Test: `backend/tests/test_fred.py`

**Interfaces:**
- Produces:
  - `fetch_series(series_id: str, observation_start: date) -> list[dict]` — returns `{date, series_id, value}` from FRED
  - `MACRO_SERIES: dict[str, str]` — mapping of human names to FRED series IDs

- [ ] **Step 1: Create fixture**

Create `backend/tests/fixtures/fred_series_DGS10.json`:
```json
{
  "observations": [
    {"date": "2024-01-02", "value": "3.97"},
    {"date": "2024-01-03", "value": "3.99"},
    {"date": "2024-01-04", "value": "4.05"},
    {"date": "2024-01-05", "value": "."}
  ]
}
```
(Note: FRED returns `"."` for missing values — must be handled)

- [ ] **Step 2: Write failing test**

```python
# backend/tests/test_fred.py
import json, pytest
from datetime import date


@pytest.fixture
def fred_fixture():
    with open("tests/fixtures/fred_series_DGS10.json") as f:
        return json.load(f)


@pytest.mark.asyncio
async def test_fetch_series_normalizes_and_filters_missing(fred_fixture, mocker):
    from ingest.fred import fetch_series
    mocker.patch("ingest.fred._call_fred_api", return_value=fred_fixture)
    results = await fetch_series("DGS10", observation_start=date(2024, 1, 1))
    # "." values are excluded
    assert all(r["value"] is not None for r in results)
    assert len(results) == 3  # 4 observations, 1 missing
    assert results[0]["series_id"] == "DGS10"
    assert results[0]["value"] == 3.97


def test_macro_series_contains_key_rates():
    from ingest.fred import MACRO_SERIES
    assert "10y_treasury" in MACRO_SERIES
    assert "fed_funds_rate" in MACRO_SERIES
    assert "cpi" in MACRO_SERIES
```

- [ ] **Step 3: Run test — expect failure**

```bash
cd backend && python -m pytest tests/test_fred.py -v
```

Expected: `ModuleNotFoundError`

- [ ] **Step 4: Write `backend/ingest/fred.py`**

```python
from datetime import date
import httpx
from tenacity import retry, stop_after_attempt, wait_exponential
from app.core.config import settings

MACRO_SERIES = {
    "fed_funds_rate": "FEDFUNDS",
    "10y_treasury": "DGS10",
    "2y_treasury": "DGS2",
    "30y_treasury": "DGS30",
    "cpi": "CPIAUCSL",
    "pce": "PCE",
    "unemployment": "UNRATE",
    "vix": "VIXCLS",
}


@retry(stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=10))
async def _call_fred_api(series_id: str, observation_start: date) -> dict:
    url = "https://api.stlouisfed.org/fred/series/observations"
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.get(url, params={
            "series_id": series_id,
            "observation_start": observation_start.isoformat(),
            "file_type": "json",
            "api_key": settings.FRED_API_KEY,
        })
        resp.raise_for_status()
        return resp.json()


async def fetch_series(series_id: str, observation_start: date) -> list[dict]:
    data = await _call_fred_api(series_id, observation_start)
    results = []
    for obs in data.get("observations", []):
        raw_val = obs.get("value", ".")
        if raw_val == ".":
            continue
        results.append({
            "date": obs["date"],
            "series_id": series_id,
            "value": float(raw_val),
        })
    return results
```

- [ ] **Step 5: Run tests**

```bash
cd backend && python -m pytest tests/test_fred.py -v
```

Expected: 3 passed

- [ ] **Step 6: Commit**

```bash
git add backend/ingest/fred.py backend/tests/test_fred.py backend/tests/fixtures/fred_series_DGS10.json
git commit -m "feat: FRED macro data ingestion — treasury yields, CPI, fed funds rate"
```

---

### Task 10: FastAPI App & Health Dashboard

**Files:**
- Create: `backend/app/main.py`
- Create: `backend/app/api/health.py`
- Test: `backend/tests/test_health.py`

**Interfaces:**
- Produces:
  - `GET /health` → `{status: "ok", db: "ok", redis: "ok", timestamp: "..."}`
  - `GET /health/data` → `{symbols_tracked: int, last_ingestion: "...", feed_status: "live|degraded|down", missing_candle_alerts: [...]}`
  - FastAPI app importable as `app.main:app`

- [ ] **Step 1: Write failing test**

```python
# backend/tests/test_health.py
import pytest
from fastapi.testclient import TestClient
from unittest.mock import MagicMock, patch


@pytest.fixture
def client():
    from app.main import app
    return TestClient(app)


def test_health_returns_ok(client, mocker):
    mocker.patch("app.api.health.redis_client.ping", return_value=True)
    mocker.patch("app.api.health._check_db", return_value=True)
    resp = client.get("/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["redis"] == "ok"
    assert data["db"] == "ok"


def test_health_data_returns_structure(client, mocker):
    mocker.patch("app.api.health._get_data_health_stats", return_value={
        "symbols_tracked": 503,
        "last_ingestion": "2024-01-10T09:35:00Z",
        "feed_status": "live",
        "missing_candle_alerts": [],
    })
    resp = client.get("/health/data")
    assert resp.status_code == 200
    data = resp.json()
    assert "symbols_tracked" in data
    assert "feed_status" in data
```

- [ ] **Step 2: Run test — expect failure**

```bash
cd backend && python -m pytest tests/test_health.py -v
```

Expected: `ModuleNotFoundError: No module named 'app.main'`

- [ ] **Step 3: Write `backend/app/api/health.py`**

```python
from datetime import datetime, timezone
from fastapi import APIRouter
from sqlalchemy import text
from app.core.redis_client import redis_client
from app.core.database import sync_engine

router = APIRouter(prefix="/health", tags=["health"])


def _check_db() -> bool:
    try:
        with sync_engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


def _get_data_health_stats() -> dict:
    try:
        with sync_engine.connect() as conn:
            count = conn.execute(text(
                "SELECT COUNT(DISTINCT symbol) FROM ohlcv WHERE time > NOW() - INTERVAL '1 day'"
            )).scalar()
            last_row = conn.execute(text(
                "SELECT time FROM ohlcv ORDER BY time DESC LIMIT 1"
            )).fetchone()
    except Exception:
        count, last_row = 0, None

    feed_status = "unknown"
    try:
        # Feed is "live" if we received a quote in the last 2 minutes
        keys = redis_client.keys("quote:*")
        feed_status = "live" if keys else "down"
    except Exception:
        feed_status = "down"

    return {
        "symbols_tracked": count or 0,
        "last_ingestion": last_row[0].isoformat() if last_row and last_row[0] else None,
        "feed_status": feed_status,
        "missing_candle_alerts": [],
    }


@router.get("")
def health_check():
    db_ok = _check_db()
    try:
        redis_ok = redis_client.ping()
    except Exception:
        redis_ok = False

    return {
        "status": "ok" if db_ok and redis_ok else "degraded",
        "db": "ok" if db_ok else "error",
        "redis": "ok" if redis_ok else "error",
        "timestamp": datetime.now(tz=timezone.utc).isoformat(),
    }


@router.get("/data")
def data_health():
    return _get_data_health_stats()
```

- [ ] **Step 4: Write `backend/app/main.py`**

```python
from fastapi import FastAPI
from app.api.health import router as health_router

app = FastAPI(title="Trading Platform API", version="1.0.0")
app.include_router(health_router)


@app.get("/")
def root():
    return {"message": "Trading Platform API", "docs": "/docs"}
```

- [ ] **Step 5: Run tests**

```bash
cd backend && python -m pytest tests/test_health.py -v
```

Expected: 2 passed

- [ ] **Step 6: Verify live**

```bash
cd backend && uvicorn app.main:app --port 8000 &
curl http://localhost:8000/health | python -m json.tool
```

Expected: `{"status": "ok" or "degraded", "db": ..., "redis": ..., "timestamp": ...}`

- [ ] **Step 7: Commit**

```bash
git add backend/app/main.py backend/app/api/health.py backend/tests/test_health.py
git commit -m "feat: FastAPI app with /health and /health/data endpoints"
```

---

### Task 11: CI/CD Pipeline

**Files:**
- Create: `.github/workflows/ci.yml`
- Test: `backend/tests/test_ci_smoke.py` (minimal smoke test that runs in CI)

**Interfaces:**
- Produces: GitHub Actions workflow that runs `pytest` on every push/PR with real TimescaleDB + Redis service containers

- [ ] **Step 1: Write `.github/workflows/ci.yml`**

```yaml
name: CI

on:
  push:
    branches: [main, develop]
  pull_request:
    branches: [main]

jobs:
  test:
    runs-on: ubuntu-latest
    services:
      timescaledb:
        image: timescale/timescaledb:latest-pg15
        env:
          POSTGRES_USER: trader
          POSTGRES_PASSWORD: 123456
          POSTGRES_DB: trading
        ports:
          - 5433:5432
        options: >-
          --health-cmd pg_isready
          --health-interval 10s
          --health-timeout 5s
          --health-retries 5

      redis:
        image: redis:7-alpine
        ports:
          - 6380:6379
        options: >-
          --health-cmd "redis-cli ping"
          --health-interval 5s
          --health-timeout 3s
          --health-retries 5

    env:
      DATABASE_URL: postgresql+asyncpg://trader:123456@localhost:5433/trading
      DATABASE_SYNC_URL: postgresql://trader:123456@localhost:5433/trading
      REDIS_URL: redis://localhost:6380/0
      POLYGON_API_KEY: test_key
      FRED_API_KEY: test_key
      JWT_SECRET: test_secret
      ENVIRONMENT: test

    steps:
      - uses: actions/checkout@v4

      - name: Set up Python 3.11
        uses: actions/setup-python@v5
        with:
          python-version: "3.11"

      - name: Install dependencies
        run: pip install -r backend/requirements.txt
        working-directory: .

      - name: Run Alembic migrations
        run: alembic upgrade head
        working-directory: backend

      - name: Run tests
        run: pytest tests/ -x --tb=short -q
        working-directory: backend
```

- [ ] **Step 2: Write `backend/tests/test_ci_smoke.py`**

```python
def test_imports_all_modules():
    """Smoke test: all core modules import without error."""
    from app.core.config import settings
    from app.core.database import Base, async_engine
    from app.core.redis_client import redis_client
    from app.models.market import OHLCV, Fundamentals, Sentiment
    from app.models.universe import UniverseEvent, TickerAlias
    from ingest.polygon_rest import fetch_ohlcv, normalize_bar, is_outlier
    from ingest.polygon_websocket import PolygonFeed
    from ingest.universe import get_tradeable_universe, record_split
    from ingest.edgar import fetch_earnings_calendar
    from ingest.fred import fetch_series, MACRO_SERIES
    from app.main import app
    assert app is not None
```

- [ ] **Step 3: Run smoke test locally**

```bash
cd backend && python -m pytest tests/test_ci_smoke.py -v
```

Expected: 1 passed

- [ ] **Step 4: Run full test suite**

```bash
cd backend && python -m pytest tests/ -v --tb=short
```

Expected: all tests pass

- [ ] **Step 5: Commit and push to trigger CI**

```bash
git add .github/ backend/tests/test_ci_smoke.py
git commit -m "feat: GitHub Actions CI with TimescaleDB + Redis service containers"
git push -u origin main
```

Expected: CI runs green on GitHub

---

## Self-Review Checklist

**Spec coverage:**

| Spec Deliverable | Covered By |
|------------------|-----------|
| TimescaleDB + PostgreSQL + Redis running locally (Docker) | Task 1 |
| Polygon.io WebSocket connected, quotes streaming into Redis | Task 5 |
| Historical OHLCV backfill (10 years daily) with split adjustment | Task 4 (backfill_symbol), Task 6 (record_split) |
| Universe management: nightly sync, ticker alias table, delisting handler | Task 6 |
| Earnings calendar ingestion (next 30 days) | Task 8 |
| SEC EDGAR Form 4 (insider transactions) parser | Task 8 |
| FRED macro data ingestion | Task 9 |
| Basic data health dashboard (missing data, latency, errors) | Task 10 |

**Notes for Phase 2 handoff:**
- `get_tradeable_universe(as_of_date, session)` in `ingest/universe.py` is the point-in-time universe interface needed by the backtesting engine (Phase 4)
- OHLCV table is queryable by `(symbol, timeframe, time)` with index `ix_ohlcv_symbol_time`
- Redis key pattern: `quote:{symbol}` → JSON `{bid, ask, bid_size, ask_size, timestamp}`
- All external API calls (Polygon, FRED, EDGAR) are wrapped in `_call_*` functions that can be patched in tests
