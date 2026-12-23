"""Price history is re-fetched after a split (external audit DQ-1)."""
from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy import text

TODAY = date(2026, 11, 23)
SPLIT_DAY = date(2026, 11, 20)


@pytest.fixture
def db(db_ok, mocker):
    """Scratch-database engine with this file's symbols removed afterwards."""
    from app.core.database import sync_engine
    assert sync_engine.url.database.endswith("_test"), "refusing to touch a non-scratch DB"
    mocker.patch("ingest.splits.acquire_polygon_key", AsyncMock(return_value="k"))

    def clear():
        with sync_engine.begin() as conn:
            conn.execute(text("DELETE FROM ohlcv WHERE symbol LIKE 'ZZ%'"))
            conn.execute(text("DELETE FROM stock_splits WHERE symbol LIKE 'ZZ%'"))
    clear()
    yield sync_engine
    clear()


def _bars(engine, symbol, prices, end=SPLIT_DAY, timeframe="1d"):
    """One bar per day, the last one on `end`."""
    with engine.begin() as conn:
        for i, price in enumerate(reversed(prices)):
            conn.execute(text("""
                INSERT INTO ohlcv (time, symbol, timeframe, open, high, low, close, volume, source)
                VALUES (:t, :s, :tf, :p, :p, :p, :p, 100, 'polygon')
            """), {"t": datetime.combine(end - timedelta(days=i), datetime.min.time(), timezone.utc)
                   + timedelta(hours=5), "s": symbol, "tf": timeframe, "p": price})


def _split(engine, symbol, day=SPLIT_DAY, split_from=1, split_to=8):
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO stock_splits VALUES (:s, :d, :f, :t)"),
                     {"s": symbol, "d": day, "f": split_from, "t": split_to})


def _closes(engine, symbol, timeframe="1d"):
    with engine.connect() as conn:
        return [float(r[0]) for r in conn.execute(text(
            "SELECT close FROM ohlcv WHERE symbol = :s AND timeframe = :tf ORDER BY time"),
            {"s": symbol, "tf": timeframe})]


def _restated(engine, symbol):
    with engine.connect() as conn:
        return conn.execute(text("SELECT ohlcv_restated_at FROM stock_splits WHERE symbol = :s"),
                            {"s": symbol}).scalar() is not None


def _polygon(mocker, adjusted):
    """fetch_ohlcv answering with {symbol: [price per day up to SPLIT_DAY]}."""
    calls = []

    async def fetch(symbol, timeframe, from_date, to_date, **kw):
        calls.append((symbol, timeframe, from_date, to_date))
        prices = adjusted[symbol]
        out = []
        for i, p in enumerate(reversed(prices)):
            day = SPLIT_DAY - timedelta(days=i)
            if from_date <= day <= to_date:
                out.append({"time": datetime.combine(day, datetime.min.time(), timezone.utc)
                            + timedelta(hours=5), "symbol": symbol, "timeframe": timeframe,
                            "open": p, "high": p, "low": p, "close": p, "volume": 800, "vwap": p})
        return out
    mocker.patch("ingest.splits.fetch_ohlcv", side_effect=fetch)
    return calls


async def test_history_is_refetched_and_the_split_marked_done(db, mocker):
    from ingest.splits import restate_split_history
    alert = mocker.patch("ingest.splits.send_alert")
    _bars(db, "ZZA", [800.0, 808.0, 101.0])
    _bars(db, "ZZA", [800.0, 808.0, 101.0], timeframe="5m")
    _split(db, "ZZA")
    _polygon(mocker, {"ZZA": [100.0, 101.0, 101.0]})
    assert await restate_split_history(db, TODAY) == 1
    assert _closes(db, "ZZA") == [100.0, 101.0, 101.0]
    assert _closes(db, "ZZA", "5m") == [100.0, 101.0, 101.0]
    assert _restated(db, "ZZA")
    alert.assert_not_called()
    assert await restate_split_history(db, TODAY) == 0  # done once


async def test_split_day_itself_is_fetched_again_the_next_day(db, mocker):
    """Before a post-split bar is stored, the provider may not have adjusted yet."""
    from ingest.splits import restate_split_history
    mocker.patch("ingest.splits.send_alert")
    _bars(db, "ZZA", [800.0, 808.0], end=SPLIT_DAY - timedelta(days=1))
    _split(db, "ZZA")
    _polygon(mocker, {"ZZA": [800.0, 808.0, 101.0]})
    mocker.patch("ingest.splits.last_completed_trading_day",
                 return_value=SPLIT_DAY - timedelta(days=1))
    await restate_split_history(db, SPLIT_DAY)
    assert not _restated(db, "ZZA")


async def test_gap_left_after_the_refetch_is_alerted(db, mocker):
    from ingest.splits import restate_split_history
    alert = mocker.patch("ingest.splits.send_alert")
    _bars(db, "ZZA", [800.0, 808.0, 101.0])
    _split(db, "ZZA")
    _polygon(mocker, {"ZZA": [101.0]})  # the provider no longer serves the older bars
    await restate_split_history(db, TODAY)
    alert.assert_called_once()
    assert "ZZA" in alert.call_args.args[0] and "2026-11-20" in alert.call_args.args[0]


async def test_one_failing_symbol_does_not_stop_the_others(db, mocker):
    from ingest.splits import restate_split_history
    mocker.patch("ingest.splits.send_alert")
    for symbol in ("ZZA", "ZZB"):
        _bars(db, symbol, [800.0, 101.0])
        _split(db, symbol)
    _polygon(mocker, {"ZZB": [100.0, 101.0]})  # ZZA raises KeyError
    assert await restate_split_history(db, TODAY) == 1
    assert not _restated(db, "ZZA") and _restated(db, "ZZB")


async def test_splits_without_older_bars_are_ignored(db, mocker):
    from ingest.splits import restate_split_history
    _bars(db, "ZZA", [101.0])
    _split(db, "ZZA")
    calls = _polygon(mocker, {})
    assert await restate_split_history(db, TODAY) == 0
    assert calls == []


async def test_discovery_records_splits_of_stored_symbols_only(db, mocker):
    from ingest.splits import discover_splits
    _bars(db, "ZZA", [800.0, 101.0])
    pages = {None: {"results": [{"ticker": "ZZA", "execution_date": "2026-11-20",
                                 "split_from": 1, "split_to": 8}],
                    "next_url": "https://api.polygon.io/v3/reference/splits?cursor=p2"},
             "p2": {"results": [{"ticker": "ZZNOTSTORED", "execution_date": "2026-11-20",
                                 "split_from": 1, "split_to": 2}]}}
    real_client = httpx.AsyncClient
    mocker.patch("ingest.splits.httpx.AsyncClient", lambda **kw: real_client(
        transport=httpx.MockTransport(lambda r: httpx.Response(
            200, json=pages[r.url.params.get("cursor")]))))
    assert await discover_splits(db, TODAY) == 1
    with db.connect() as conn:
        rows = conn.execute(text(
            "SELECT symbol, split_to::int FROM stock_splits WHERE symbol LIKE 'ZZ%'")).fetchall()
    assert rows == [("ZZA", 8)]


def test_restate_task_is_scheduled_on_the_backfill_queue():
    from app.worker import celery_app
    name = "app.tasks.ingest_tasks.restate_split_history"
    assert celery_app.conf.task_routes[name] == {"queue": "backfill"}
    entry = celery_app.conf.beat_schedule["restate-split-history"]
    assert entry["task"] == name and entry["options"]["expires"]
