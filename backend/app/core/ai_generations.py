"""Once-per-day store for click-only AI output (ai_generations table).

A "day" is the America/New_York calendar date. Each (kind, symbol, day,
language) is generated at most once; later requests that day get the stored
row, and page loads show the latest row of any day."""
import json
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timezone
from typing import Literal
from zoneinfo import ZoneInfo

from sqlalchemy import text

from app.core.database import sync_engine
from app.core.redis_client import redis_client

Kind = Literal["trade_setup", "earnings_playbook", "daily_brief", "sector_rotation"]

_ET = ZoneInfo("America/New_York")
# Seconds. Must outlast the slowest provider call: the Anthropic/OpenAI SDKs
# default to a 600 s timeout with up to 2 retries.
_LOCK_TTL = 1800
# Delete the lock only if it still holds our token — after an expiry another
# request may own it.
_RELEASE_LUA = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) end return 0"


class GenerationInProgress(Exception):
    """Another request is already generating this (kind, symbol, day, language)."""


def et_today(now: datetime | None = None) -> date:
    return (now or datetime.now(timezone.utc)).astimezone(_ET).date()


def _row(r, today: date) -> dict:
    """`today` is the caller's ET day — a request fixes it once at start so a
    call crossing midnight ET doesn't flip generated_today."""
    payload, created_at, trade_date = r
    return {**payload, "generated_at": created_at.isoformat(),
            "generated_today": trade_date == today}


def get_today(kind: Kind, symbol: str, language: str, day: date | None = None) -> dict | None:
    day = day or et_today()
    with sync_engine.connect() as conn:
        r = conn.execute(text("""
            SELECT payload, created_at, trade_date FROM ai_generations
            WHERE kind = :k AND symbol = :s AND language = :l AND trade_date = :d
        """), {"k": kind, "s": symbol, "l": language, "d": day}).first()
    return _row(r, day) if r else None


def get_latest(kind: Kind, symbol: str, language: str, day: date | None = None) -> dict | None:
    """Most recent row of any day; `generated_today` is judged against `day`
    (default: today ET) — pass the request's day so it agrees with get_today."""
    with sync_engine.connect() as conn:
        r = conn.execute(text("""
            SELECT payload, created_at, trade_date FROM ai_generations
            WHERE kind = :k AND symbol = :s AND language = :l
            ORDER BY created_at DESC LIMIT 1
        """), {"k": kind, "s": symbol, "l": language}).first()
    return _row(r, day or et_today()) if r else None


def save(kind: Kind, symbol: str, language: str, payload: dict,
         source: str, user_email: str | None, day: date | None = None) -> dict:
    """Insert the row for `day` (default: today ET); if one already exists
    (lost race) keep it and return that one instead."""
    day = day or et_today()
    with sync_engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO ai_generations (kind, symbol, trade_date, language, payload, source, user_email)
            VALUES (:k, :s, :d, :l, CAST(:p AS JSONB), :src, :u)
            ON CONFLICT (kind, symbol, trade_date, language) DO NOTHING
        """), {"k": kind, "s": symbol, "d": day, "l": language,
               "p": json.dumps(payload, default=str), "src": source, "u": user_email})
    row = get_today(kind, symbol, language, day=day)
    if row is None:
        raise RuntimeError(f"ai_generations row missing after insert: {kind}/{symbol}/{day}/{language}")
    return row


@contextmanager
def generation_lock(kind: Kind, symbol: str, language: str, day: date | None = None):
    key = f"ai:gen_lock:{kind}:{symbol}:{day or et_today()}:{language}"
    token = uuid.uuid4().hex
    if not redis_client.set(key, token, nx=True, ex=_LOCK_TTL):
        raise GenerationInProgress(key)
    try:
        yield
    finally:
        redis_client.eval(_RELEASE_LUA, 1, key, token)
