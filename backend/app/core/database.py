from typing import AsyncGenerator, Generator

from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Session
from sqlalchemy.pool import NullPool

from app.core.config import settings


class Base(DeclarativeBase):
    pass


# NullPool: Celery tasks each wrap their work in their own asyncio.run(),
# so a pooled connection checked out under one event loop would get handed
# out again after that loop closes, raising "attached to a different loop"
# on the next task invocation. Every ingest_tasks.py entry point, plus the
# handful of FastAPI routes that fire their own asyncio.run() for an
# on-demand backfill (see app/api/data/'s asyncio.run(_run()) call
# sites), must keep using this engine.
async_engine = create_async_engine(
    settings.DATABASE_URL, echo=False, poolclass=NullPool,
    connect_args={"timeout": 5},
)
AsyncSessionLocal = async_sessionmaker(async_engine, expire_on_commit=False)

# Pooled counterpart for code that's `await`ed directly on FastAPI's own
# long-lived event loop rather than a fresh one — that loop never closes
# mid-process, so a checked-out connection can safely be returned to the
# pool and handed to the next request (audit 2026-09-25 §4.7). Sizing:
# 2 uvicorn workers (infra/docker-compose.prod.yml) × (10 + 5) stays well
# under Postgres's default max_connections=100 alongside the sync engine,
# Celery worker/beat, and Alembic's short-lived migration connection.
fastapi_async_engine = create_async_engine(
    # No poolclass: create_async_engine's default (AsyncAdaptedQueuePool) is
    # the async-safe pooled implementation — plain QueuePool only works with
    # sync engines.
    settings.DATABASE_URL, echo=False,
    pool_size=10, max_overflow=5, pool_recycle=1800, pool_pre_ping=True,
    connect_args={"timeout": 5},
)
FastAPISessionLocal = async_sessionmaker(fastapi_async_engine, expire_on_commit=False)

sync_engine = create_engine(settings.DATABASE_SYNC_URL, connect_args={"connect_timeout": 5})


async def get_async_session() -> AsyncGenerator[AsyncSession, None]:
    async with FastAPISessionLocal() as session:
        yield session


def get_sync_session() -> Generator[Session, None, None]:
    from sqlalchemy.orm import Session as OrmSession
    with OrmSession(sync_engine) as session:
        yield session
