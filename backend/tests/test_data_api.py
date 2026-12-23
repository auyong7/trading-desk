"""
Tests for data API endpoints using FastAPI TestClient.
All routes require auth; we mock get_current_user to bypass JWT.
"""
import asyncio
from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

from app.core.auth import get_current_user
from app.main import app
from tests._data_patches import data_redis, patch_data_redis

client = TestClient(app)


@pytest.fixture(autouse=True)
def _override_get_current_user():
    app.dependency_overrides[get_current_user] = lambda: "test@example.com"
    yield
    app.dependency_overrides.pop(get_current_user, None)


@pytest.fixture(autouse=True)
def _empty_score_index(mocker):
    """Keep every test off the live score index; tests needing scores call
    _mock_score_index again to override."""
    _mock_score_index(mocker, {})


def test_last_completed_trading_day_weekday_returns_previous_day():
    from app.api.data._backfill import _last_completed_trading_day
    assert _last_completed_trading_day(date(2026, 9, 4)) == date(2026, 9, 3)  # Fri -> Thu


def test_last_completed_trading_day_monday_skips_weekend():
    from app.api.data._backfill import _last_completed_trading_day
    assert _last_completed_trading_day(date(2026, 9, 7)) == date(2026, 9, 4)  # Mon -> Fri


def test_last_completed_trading_day_sunday_skips_back_to_friday():
    from app.api.data._backfill import _last_completed_trading_day
    assert _last_completed_trading_day(date(2026, 9, 6)) == date(2026, 9, 4)  # Sun -> Fri


def test_ohlcv_missing_symbol():
    resp = client.get("/data/ohlcv")
    assert resp.status_code == 422  # missing required query param


def test_ohlcv_invalid_timeframe():
    resp = client.get("/data/ohlcv?symbol=AAPL&timeframe=INVALID")
    assert resp.status_code == 400


def test_ohlcv_valid_params_returns_shape(mocker):
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    mock_conn.execute.return_value.fetchall.return_value = []
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)
    mocker.patch("app.api.data._backfill._try_reserve_ohlcv_backfill", return_value=True)
    mock_backfill = mocker.patch("app.tasks.ingest_tasks.ondemand_ohlcv_backfill.delay")
    resp = client.get("/data/ohlcv?symbol=AAPL&timeframe=1d")
    assert resp.status_code == 200
    body = resp.json()
    assert body["symbol"] == "AAPL"
    assert body["timeframe"] == "1d"
    assert body["candles"] == []
    assert body["backfilling"] is True
    mock_backfill.assert_called_once()
    assert mock_backfill.call_args.args[:2] == ("AAPL", "1d")


def test_ohlcv_candle_includes_ingested_at_distinct_from_bar_time(mocker):
    """`time` is the bar's own trading-session identity (Polygon timestamps
    a daily bar at session-start, exchange-local) — `ingested_at` is when we
    actually pulled it from the provider, and must be surfaced separately."""
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    bar_time = datetime(2026, 9, 9, 4, 0)          # midnight ET, session start
    fetched_at = datetime(2026, 9, 9, 21, 5)       # when the nightly ingest ran
    mock_conn.execute.return_value.fetchall.return_value = [
        (bar_time, 1.0, 2.0, 0.5, 1.5, 1000, 1.2, fetched_at),
    ]
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)
    mocker.patch("app.api.data._backfill._try_reserve_ohlcv_backfill", return_value=False)
    resp = client.get("/data/ohlcv?symbol=AAPL&timeframe=1d")
    assert resp.status_code == 200
    candle = resp.json()["candles"][0]
    assert candle["time"] == bar_time.isoformat()
    assert candle["ingested_at"] == fetched_at.isoformat()


def test_ohlcv_returns_immediately_without_waiting_for_backfill(mocker):
    """The endpoint must not block on the on-demand backfill (that's the
    whole point of moving it to a BackgroundTasks job) — it returns
    whatever's in the DB right now, even if that's empty, and lets the
    client poll for the real data once backfilling finishes."""
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    mock_conn.execute.return_value.fetchall.return_value = []
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)
    mocker.patch("app.api.data._backfill._try_reserve_ohlcv_backfill", return_value=True)
    mocker.patch("app.tasks.ingest_tasks.ondemand_ohlcv_backfill.delay")
    resp = client.get("/data/ohlcv?symbol=ONDS&timeframe=1d")
    assert resp.status_code == 200
    body = resp.json()
    assert body["count"] == 0
    assert body["candles"] == []
    assert body["backfilling"] is True
    # only the one lookup query ran — no synchronous re-query after backfill
    assert mock_conn.execute.call_count == 1


def test_ohlcv_sparse_rows_trigger_on_demand_backfill(mocker):
    """A symbol with a few stray rows (below the 10-row floor) must still
    trigger the self-heal backfill, not just a symbol with zero rows."""
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    sparse_rows = [(datetime(2026, 1, 2), 1.0, 2.0, 0.5, 1.5, 1000, 1.2, datetime(2026, 1, 2))] * 2
    mock_conn.execute.return_value.fetchall.return_value = sparse_rows
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)
    mocker.patch("app.api.data._backfill._try_reserve_ohlcv_backfill", return_value=True)
    mock_backfill = mocker.patch("app.tasks.ingest_tasks.ondemand_ohlcv_backfill.delay")
    resp = client.get("/data/ohlcv?symbol=NVDA&timeframe=1d")
    assert resp.status_code == 200
    assert resp.json()["backfilling"] is True
    mock_backfill.assert_called_once()
    assert mock_backfill.call_args.args[:2] == ("NVDA", "1d")


def test_ohlcv_sufficient_rows_skip_on_demand_backfill(mocker):
    """A symbol with enough *and fresh* rows already must not re-trigger
    backfill on every page view."""
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    full_rows = [(datetime(2026, 1, 2), 1.0, 2.0, 0.5, 1.5, 1000, 1.2, datetime(2026, 1, 2))] * 9 + [
        (datetime.now(), 1.0, 2.0, 0.5, 1.5, 1000, 1.2, datetime.now())]
    mock_conn.execute.return_value.fetchall.return_value = full_rows
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)
    reserve = mocker.patch("app.api.data._backfill._try_reserve_ohlcv_backfill")
    resp = client.get("/data/ohlcv?symbol=AAPL&timeframe=1d")
    assert resp.status_code == 200
    body = resp.json()
    assert body["count"] == 10
    assert body["backfilling"] is False
    reserve.assert_not_called()


def test_ohlcv_stale_latest_bar_triggers_backfill_despite_full_row_count(mocker):
    """A symbol with plenty of historical rows but whose scheduled ingestion
    has silently stalled (e.g. it dropped out of the rate-limited top-500
    stalest-first cut) must still self-heal — row count alone used to let a
    days-old latest bar sit uncovered forever."""
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    stale_rows = [(datetime(2026, 1, 2), 1.0, 2.0, 0.5, 1.5, 1000, 1.2, datetime(2026, 1, 2))] * 10
    mock_conn.execute.return_value.fetchall.return_value = stale_rows
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)
    mocker.patch("app.api.data._backfill._try_reserve_ohlcv_backfill", return_value=True)
    mock_backfill = mocker.patch("app.tasks.ingest_tasks.ondemand_ohlcv_backfill.delay")
    resp = client.get("/data/ohlcv?symbol=QQQ&timeframe=1d")
    assert resp.status_code == 200
    body = resp.json()
    assert body["count"] == 10
    assert body["backfilling"] is True
    mock_backfill.assert_called_once()
    assert mock_backfill.call_args.args[:2] == ("QQQ", "1d")


def test_ohlcv_stale_latest_bar_check_only_applies_to_daily_timeframe(mocker):
    """The staleness re-check is scoped to timeframe=1d (trading-day logic
    doesn't translate to intraday bars) — an intraday symbol with a full row
    count must not spuriously trigger backfill just because its rows are old
    by calendar-day standards."""
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    stale_rows = [(datetime(2026, 1, 2), 1.0, 2.0, 0.5, 1.5, 1000, 1.2, datetime(2026, 1, 2))] * 10
    mock_conn.execute.return_value.fetchall.return_value = stale_rows
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)
    reserve = mocker.patch("app.api.data._backfill._try_reserve_ohlcv_backfill")
    resp = client.get("/data/ohlcv?symbol=AAPL&timeframe=5m")
    assert resp.status_code == 200
    assert resp.json()["backfilling"] is False
    reserve.assert_not_called()


def test_ohlcv_small_limit_with_full_coverage_skips_backfill(mocker):
    """A caller-requested small `limit` (e.g. the old ticker-exists check
    used limit=1) truncates the returned rows regardless of how much
    history the symbol actually has — the backfill decision must check true
    coverage (a separate, cheap capped query) instead of trusting the
    already-limited result set, or every such request would spuriously
    trigger an on-demand Polygon fetch even for well-covered symbols."""
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    one_row = [(datetime.now(), 1.0, 2.0, 0.5, 1.5, 1000, 1.2, datetime.now())]
    ten_rows = one_row * 10
    # first execute() is the limit=1 main query, second is the coverage check
    mock_conn.execute.return_value.fetchall.side_effect = [one_row, ten_rows]
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)
    reserve = mocker.patch("app.api.data._backfill._try_reserve_ohlcv_backfill")
    resp = client.get("/data/ohlcv?symbol=NVDA&timeframe=1d&limit=1")
    assert resp.status_code == 200
    body = resp.json()
    assert body["count"] == 1
    assert body["backfilling"] is False
    reserve.assert_not_called()


def test_ohlcv_small_limit_with_genuinely_sparse_data_triggers_backfill(mocker):
    """The flip side: a small `limit` request for a symbol that's actually
    under-covered (coverage check also comes up short) must still trigger
    the on-demand backfill."""
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    one_row = [(datetime(2026, 1, 2), 1.0, 2.0, 0.5, 1.5, 1000, 1.2, datetime(2026, 1, 2))]
    # main query, then the coverage check — both sparse
    mock_conn.execute.return_value.fetchall.side_effect = [one_row, one_row]
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)
    mocker.patch("app.api.data._backfill._try_reserve_ohlcv_backfill", return_value=True)
    mock_backfill = mocker.patch("app.tasks.ingest_tasks.ondemand_ohlcv_backfill.delay")
    resp = client.get("/data/ohlcv?symbol=SPARSE&timeframe=1d&limit=1")
    assert resp.status_code == 200
    assert resp.json()["backfilling"] is True
    mock_backfill.assert_called_once()
    assert mock_backfill.call_args.args[:2] == ("SPARSE", "1d")


def test_try_reserve_ohlcv_loses_race_when_set_nx_fails(mocker):
    """A concurrent request wrote the cooldown between our GET and SET."""
    from app.api.data._backfill import _try_reserve_ohlcv_backfill
    mocker.patch("app.api.data._backfill._polygon_ondemand_available", return_value=True)
    mock_redis = patch_data_redis(mocker)
    mock_redis.get.return_value = None
    mock_redis.set.return_value = None
    assert _try_reserve_ohlcv_backfill("AAPL", "1d") is False


def test_try_reserve_ohlcv_backfill_noop_without_either_api_key(mocker):
    mocker.patch("app.core.config.settings.POLYGON_API_KEY", "")
    mocker.patch("app.core.config.settings.POLYGON_API_KEY_2", "")
    mock_redis = patch_data_redis(mocker)
    from app.api.data._backfill import _try_reserve_ohlcv_backfill
    assert _try_reserve_ohlcv_backfill("AAPL", "1d") is False
    mock_redis.get.assert_not_called()


def test_try_reserve_ohlcv_backfill_falls_back_when_only_key2_configured(mocker):
    """ingest/polygon_keys.py's on-demand OHLCV lane borrows key 2's reserved
    slot when key 1 isn't configured, so the reservation gate here must not
    refuse to even try just because key 1 specifically is unset."""
    mocker.patch("app.core.config.settings.POLYGON_API_KEY", "")
    mocker.patch("app.core.config.settings.POLYGON_API_KEY_2", "fake-key-2")
    mock_redis = patch_data_redis(mocker)
    mock_redis.get.return_value = None
    from app.api.data._backfill import _try_reserve_ohlcv_backfill
    assert _try_reserve_ohlcv_backfill("AAPL", "1d") is True


def test_try_reserve_ohlcv_backfill_respects_cooldown(mocker):
    mocker.patch("app.core.config.settings.POLYGON_API_KEY", "fake-key")
    mock_redis = patch_data_redis(mocker)
    mock_redis.get.return_value = b"1"
    from app.api.data._backfill import _try_reserve_ohlcv_backfill
    assert _try_reserve_ohlcv_backfill("AAPL", "1d") is False
    mock_redis.set.assert_not_called()


def test_try_reserve_ohlcv_backfill_claims_cooldown_immediately(mocker):
    """The cooldown must be set as part of the reservation itself — before
    the slow Polygon fetch even starts — so two concurrent requests for the
    same never-before-seen symbol don't each queue their own background
    fetch."""
    mocker.patch("app.core.config.settings.POLYGON_API_KEY", "fake-key")
    mock_redis = patch_data_redis(mocker)
    mock_redis.get.return_value = None
    from app.api.data._backfill import _BACKFILL_COOLDOWN_SECONDS, _try_reserve_ohlcv_backfill
    assert _try_reserve_ohlcv_backfill("AAPL", "1d") is True
    mock_redis.set.assert_called_once_with(
        "ohlcv_backfill_tried:AAPL:1d", "1", nx=True, ex=_BACKFILL_COOLDOWN_SECONDS)


def test_ohlcv_keeps_reporting_backfilling_when_another_request_already_reserved_it(mocker):
    """Regression: a poller re-requesting the same symbol while a backfill
    it did NOT dispatch is still in flight (i.e. _try_reserve_ohlcv_backfill
    returns False because an earlier request already claimed the cooldown)
    must still see backfilling=True — otherwise the client gives up after
    exactly one retry, no matter how high MAX_POLL_ATTEMPTS is set, because
    it reads a false "nothing more is coming" from a request that simply
    didn't win the reservation."""
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    mock_conn.execute.return_value.fetchall.return_value = []
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)
    mocker.patch("app.core.config.settings.POLYGON_API_KEY", "fake-key")
    reserve = mocker.patch("app.api.data._backfill._try_reserve_ohlcv_backfill", return_value=False)
    background_task = mocker.patch("app.tasks.ingest_tasks.ondemand_ohlcv_backfill.delay")

    resp = client.get("/data/ohlcv?symbol=PMO&timeframe=1d")

    assert resp.status_code == 200
    assert resp.json()["backfilling"] is True
    reserve.assert_called_once_with("PMO", "1d")
    background_task.assert_not_called()  # this request isn't the one that dispatched it


def test_ohlcv_no_polygon_keys_never_reports_backfilling(mocker):
    """Without either Polygon key there's no path to more data ever (no
    fallback possible), so the client shouldn't be told to keep polling."""
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    mock_conn.execute.return_value.fetchall.return_value = []
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)
    mocker.patch("app.core.config.settings.POLYGON_API_KEY", "")
    mocker.patch("app.core.config.settings.POLYGON_API_KEY_2", "")
    reserve = mocker.patch("app.api.data._backfill._try_reserve_ohlcv_backfill")

    resp = client.get("/data/ohlcv?symbol=NOKEY&timeframe=1d")

    assert resp.status_code == 200
    assert resp.json()["backfilling"] is False
    reserve.assert_not_called()


def test_ohlcv_reports_backfilling_when_only_key2_configured(mocker):
    """Key 1 being unset must not disable on-demand OHLCV backfills outright
    — the reserved lane falls back to key 2, so `backfilling` should still
    turn on."""
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    mock_conn.execute.return_value.fetchall.return_value = []
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)
    mocker.patch("app.core.config.settings.POLYGON_API_KEY", "")
    mocker.patch("app.core.config.settings.POLYGON_API_KEY_2", "fake-key-2")
    mocker.patch("app.api.data._backfill._try_reserve_ohlcv_backfill", return_value=True)
    mocker.patch("app.tasks.ingest_tasks.ondemand_ohlcv_backfill.delay")

    resp = client.get("/data/ohlcv?symbol=KEY2ONLY&timeframe=1d")

    assert resp.status_code == 200
    assert resp.json()["backfilling"] is True


def test_ohlcv_backfill_failure_still_returns_empty_shape(mocker):
    """A failed on-demand backfill dispatch (e.g. the Celery broker briefly
    unreachable) must not turn into a 500 — the endpoint falls back to
    what's in the DB and the cooldown reservation just goes unused this
    cycle (see _dispatch_ondemand_backfill)."""
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    mock_conn.execute.return_value.fetchall.return_value = []
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)
    mocker.patch("app.api.data._backfill._try_reserve_ohlcv_backfill", return_value=True)
    mocker.patch("app.tasks.ingest_tasks.ondemand_ohlcv_backfill.delay", side_effect=RuntimeError("boom"))
    resp = client.get("/data/ohlcv?symbol=BADSYM&timeframe=1d")
    assert resp.status_code == 200
    assert resp.json()["candles"] == []


def test_refresh_ohlcv_invalid_timeframe():
    resp = client.post("/data/ohlcv/refresh", json={"symbol": "AAPL", "timeframe": "INVALID"})
    assert resp.status_code == 400


def test_refresh_ohlcv_without_either_api_key(mocker):
    mocker.patch("app.core.config.settings.POLYGON_API_KEY", "")
    mocker.patch("app.core.config.settings.POLYGON_API_KEY_2", "")
    resp = client.post("/data/ohlcv/refresh", json={"symbol": "AAPL", "timeframe": "1d"})
    assert resp.status_code == 503


def test_refresh_ohlcv_falls_back_when_only_key2_configured(mocker):
    """The on-demand OHLCV lane borrows key 2 when key 1 is unset (see
    ingest/polygon_keys.py), so the manual refresh endpoint must not refuse
    the request just because key 1 specifically is unconfigured."""
    mocker.patch("app.core.config.settings.POLYGON_API_KEY", "")
    mocker.patch("app.core.config.settings.POLYGON_API_KEY_2", "fake-key-2")
    mock_session = mocker.AsyncMock()
    mock_ctx = mocker.MagicMock()
    mock_ctx.__aenter__ = mocker.AsyncMock(return_value=mock_session)
    mock_ctx.__aexit__ = mocker.AsyncMock(return_value=False)
    mocker.patch("app.core.database.FastAPISessionLocal", return_value=mock_ctx)
    mocker.patch("ingest.polygon_rest.backfill_symbol", mocker.AsyncMock(return_value=7))

    resp = client.post("/data/ohlcv/refresh", json={"symbol": "AAPL", "timeframe": "1d"})

    assert resp.status_code == 200
    assert resp.json()["inserted"] == 7


def test_refresh_ohlcv_bypasses_cooldown_and_returns_inserted_count(mocker):
    """Unlike the passive on-demand path, this is user-triggered and must
    call the backfill unconditionally — no cooldown-key check at all."""
    mocker.patch("app.core.config.settings.POLYGON_API_KEY", "fake-key")
    mock_redis = patch_data_redis(mocker)
    mock_session = mocker.AsyncMock()
    mock_ctx = mocker.MagicMock()
    mock_ctx.__aenter__ = mocker.AsyncMock(return_value=mock_session)
    mock_ctx.__aexit__ = mocker.AsyncMock(return_value=False)
    mocker.patch("app.core.database.FastAPISessionLocal", return_value=mock_ctx)
    mock_backfill = mocker.patch("ingest.polygon_rest.backfill_symbol", mocker.AsyncMock(return_value=42))

    resp = client.post("/data/ohlcv/refresh", json={"symbol": "nvda", "timeframe": "1d"})

    assert resp.status_code == 200
    body = resp.json()
    assert body == {"symbol": "NVDA", "timeframe": "1d", "inserted": 42}
    mock_backfill.assert_called_once()
    assert mock_backfill.call_args[0][0] == "NVDA"
    assert mock_backfill.call_args[0][1] == "1d"
    mock_redis.get.assert_not_called()


def test_refresh_ohlcv_failure_returns_502(mocker):
    mocker.patch("app.core.config.settings.POLYGON_API_KEY", "fake-key")
    mock_session = mocker.AsyncMock()
    mock_ctx = mocker.MagicMock()
    mock_ctx.__aenter__ = mocker.AsyncMock(return_value=mock_session)
    mock_ctx.__aexit__ = mocker.AsyncMock(return_value=False)
    mocker.patch("app.core.database.FastAPISessionLocal", return_value=mock_ctx)
    mocker.patch("ingest.polygon_rest.backfill_symbol", mocker.AsyncMock(side_effect=RuntimeError("boom")))

    resp = client.post("/data/ohlcv/refresh", json={"symbol": "AAPL", "timeframe": "1d"})

    assert resp.status_code == 502


def test_universe_returns_shape(mocker):
    mocker.patch("app.api.data.screener.get_tradeable_universe", return_value=["AAPL", "MSFT", "GOOG"])
    resp = client.get("/data/universe")
    assert resp.status_code == 200
    body = resp.json()
    assert body["count"] == 3
    assert "AAPL" in body["symbols"]
    assert "as_of" in body


def test_symbol_exists_true_for_active_universe_member(mocker):
    mocker.patch("app.api.data.symbols.is_tradeable_symbol", return_value=True)
    resp = client.get("/data/symbol-exists/aapl")
    assert resp.status_code == 200
    assert resp.json() == {"symbol": "AAPL", "exists": True}


def test_symbol_exists_false_for_unknown_symbol(mocker):
    """The whole point of this endpoint: answer instantly from the
    nightly-synced universe table, with no live Polygon call and no
    dependency on OHLCV/meta having been backfilled yet."""
    mocker.patch("app.api.data.symbols.is_tradeable_symbol", return_value=False)
    resp = client.get("/data/symbol-exists/NOTREAL")
    assert resp.status_code == 200
    assert resp.json() == {"symbol": "NOTREAL", "exists": False}


def test_screener_invalid_regime():
    resp = client.get("/data/screener?regime=INVALID")
    assert resp.status_code == 400


def test_screener_returns_shape(mocker):
    mock_redis = MagicMock()
    mock_redis.get.side_effect = lambda k: b"75.5" if k == "market:regime" else b"80.0"
    mock_redis.keys.return_value = [b"score:AAPL", b"score:MSFT"]
    _mock_score_index(mocker, {"AAPL": 80.0, "MSFT": 80.0})
    with data_redis(mock_redis):
        resp = client.get("/data/screener?min_score=70")
    assert resp.status_code == 200
    body = resp.json()
    assert "results" in body
    assert "regime" in body


def test_screener_symbols_triggers_on_demand_backfill(mocker):
    mock_redis = MagicMock()
    mock_redis.get.side_effect = lambda k: b"75.5" if k == "market:regime" else None
    mock_redis.keys.return_value = []
    mock_backfill = mocker.patch("app.api.data._backfill._backfill_missing_scores")
    with data_redis(mock_redis):
        resp = client.get("/data/screener?symbols=aapl,msft")
    assert resp.status_code == 200
    mock_backfill.assert_called_once()
    args = mock_backfill.call_args[0]
    assert set(args[0]) == {"AAPL", "MSFT"}
    assert args[1] == "75.5"


def test_screener_without_symbols_skips_backfill(mocker):
    mock_redis = MagicMock()
    mock_redis.get.side_effect = lambda k: b"75.5" if k == "market:regime" else None
    mock_redis.keys.return_value = []
    mock_backfill = mocker.patch("app.api.data._backfill._backfill_missing_scores")
    with data_redis(mock_redis):
        resp = client.get("/data/screener")
    assert resp.status_code == 200
    mock_backfill.assert_not_called()


def _mock_score_index(mocker, scores: dict[str, float]):
    """load_scores() reads app.core.score_cache's own redis_client handle,
    a separate module attribute from app.api.data's — patch it too so the
    screener sees the scored symbols the test sets up."""
    mock_score_redis = MagicMock()
    mock_score_redis.zrangebyscore.side_effect = (
        lambda key, lo, hi: [s for s, v in scores.items() if lo <= v <= hi]
    )
    mock_score_redis.mget.side_effect = (
        lambda keys: [str(scores[k.removeprefix("score:")]) for k in keys]
    )
    mocker.patch("app.core.score_cache.redis_client", mock_score_redis)


def test_screener_symbols_returns_requested_even_when_below_limit_cutoff(mocker):
    """Regression: low-scored watchlist symbols were dropped because the
    descending top-`limit` cut ran over the whole cache, not the requested set."""
    mock_redis = MagicMock()
    mock_redis.get.side_effect = lambda k: b"75.5" if k == "market:regime" else None
    mock_redis.mget.return_value = []
    _mock_score_index(mocker, {"HIGH1": 90.0, "HIGH2": 80.0, "LOW": 30.0})
    mocker.patch("app.api.data._backfill._backfill_missing_scores")
    with data_redis(mock_redis):
        resp = client.get("/data/screener?limit=2&symbols=low,high2")
    assert resp.status_code == 200
    assert [r["symbol"] for r in resp.json()["results"]] == ["HIGH2", "LOW"]


def test_screener_symbols_with_limit_caps_within_requested_set(mocker):
    mock_redis = MagicMock()
    mock_redis.get.side_effect = lambda k: b"75.5" if k == "market:regime" else None
    mock_redis.mget.return_value = []
    _mock_score_index(mocker, {"HIGH1": 90.0, "A": 60.0, "B": 50.0, "C": 40.0})
    mocker.patch("app.api.data._backfill._backfill_missing_scores")
    with data_redis(mock_redis):
        resp = client.get("/data/screener?limit=2&symbols=c,a,b")
    assert resp.status_code == 200
    assert [r["symbol"] for r in resp.json()["results"]] == ["A", "B"]


def test_screener_symbols_not_in_cache_are_omitted(mocker):
    mock_redis = MagicMock()
    mock_redis.get.side_effect = lambda k: b"75.5" if k == "market:regime" else None
    mock_redis.mget.return_value = []
    _mock_score_index(mocker, {"HIGH1": 90.0, "LOW": 30.0})
    mocker.patch("app.api.data._backfill._backfill_missing_scores")
    with data_redis(mock_redis):
        resp = client.get("/data/screener?symbols=low,nope")
    assert resp.status_code == 200
    body = resp.json()
    assert [r["symbol"] for r in body["results"]] == ["LOW"]
    assert body["count"] == 1


def test_screener_symbols_all_uncached_returns_empty(mocker):
    mock_redis = MagicMock()
    mock_redis.get.side_effect = lambda k: b"75.5" if k == "market:regime" else None
    _mock_score_index(mocker, {"HIGH1": 90.0})
    mocker.patch("app.api.data._backfill._backfill_missing_scores")
    with data_redis(mock_redis):
        resp = client.get("/data/screener?symbols=nope")
    assert resp.status_code == 200
    assert resp.json()["results"] == []


def test_screener_min_rsi_filters_out_symbols_below_threshold(mocker):
    mock_redis = MagicMock()
    _mock_score_index(mocker, {"AAPL": 80.0, "MSFT": 75.0})

    def _get(key):
        key = key.decode() if isinstance(key, bytes) else key
        if key == "market:regime":
            return b"75.5"
        if key == "indicators:AAPL":
            return b'{"rsi_14": 65.0, "macd": 1.0, "macd_signal": 0.5, "macd_hist": 0.5}'
        if key == "indicators:MSFT":
            return b'{"rsi_14": 20.0, "macd": -1.0, "macd_signal": -0.5, "macd_hist": -0.5}'
        return None

    mock_redis.get.side_effect = _get
    with data_redis(mock_redis):
        resp = client.get("/data/screener?min_rsi=50")
    assert resp.status_code == 200
    body = resp.json()
    assert [r["symbol"] for r in body["results"]] == ["AAPL"]
    assert body["results"][0]["rsi_14"] == 65.0


def test_screener_macd_bullish_filters_by_histogram_sign(mocker):
    mock_redis = MagicMock()
    _mock_score_index(mocker, {"AAPL": 80.0, "MSFT": 75.0})

    def _get(key):
        key = key.decode() if isinstance(key, bytes) else key
        if key == "market:regime":
            return b"75.5"
        if key == "indicators:AAPL":
            return b'{"rsi_14": 65.0, "macd": 1.0, "macd_signal": 0.5, "macd_hist": 0.5}'
        if key == "indicators:MSFT":
            return b'{"rsi_14": 20.0, "macd": -1.0, "macd_signal": -0.5, "macd_hist": -0.5}'
        return None

    mock_redis.get.side_effect = _get
    with data_redis(mock_redis):
        resp = client.get("/data/screener?macd_signal=bearish")
    assert resp.status_code == 200
    body = resp.json()
    assert [r["symbol"] for r in body["results"]] == ["MSFT"]


def test_screener_indicator_filter_excludes_symbols_without_cached_indicators(mocker):
    mock_redis = MagicMock()

    def _get(key):
        if key == "market:regime":
            return b"75.5"
        if key == "score:AAPL":
            return b"80.0"
        return None  # no indicators:AAPL cached yet

    mock_redis.get.side_effect = _get
    mock_redis.keys.return_value = [b"score:AAPL"]
    _mock_score_index(mocker, {"AAPL": 80.0})
    with data_redis(mock_redis):
        resp = client.get("/data/screener?min_rsi=50")
    assert resp.status_code == 200
    assert resp.json()["results"] == []


def test_backfill_missing_scores_skips_already_cached(mocker):
    mock_redis = patch_data_redis(mocker)
    mock_redis.get.return_value = b"55.0"  # already cached for every symbol
    mock_asyncio_run = mocker.patch("asyncio.run")
    from app.api.data._backfill import _backfill_missing_scores
    _backfill_missing_scores(["AAPL"], "RANGE_BOUND")
    mock_asyncio_run.assert_not_called()


def test_backfill_missing_scores_respects_cooldown(mocker):
    mock_redis = patch_data_redis(mocker)
    # first get() (score:AAPL) -> None (not cached), second (cooldown key) -> set already
    mock_redis.get.side_effect = [None, b"1"]
    mock_asyncio_run = mocker.patch("asyncio.run")
    from app.api.data._backfill import _backfill_missing_scores
    _backfill_missing_scores(["AAPL"], "RANGE_BOUND")
    mock_asyncio_run.assert_not_called()


def test_backfill_missing_scores_computes_when_missing_and_no_cooldown(mocker):
    mock_redis = patch_data_redis(mocker)
    mock_redis.get.side_effect = [None, None]  # not cached, no cooldown either
    mock_asyncio_run = mocker.patch("asyncio.run")
    from app.api.data._backfill import _backfill_missing_scores
    _backfill_missing_scores(["AAPL"], "RANGE_BOUND")
    mock_asyncio_run.assert_called_once()
    mock_redis.set.assert_called_once()
    # asyncio.run is mocked so the real _run() coroutine it was handed is
    # never driven — close it explicitly so it doesn't surface as an
    # unrelated "coroutine was never awaited" warning whenever it's later
    # garbage-collected during some other test.
    mock_asyncio_run.call_args[0][0].close()


def _run_score_backfill(mocker, compute, failures=1):
    mock_redis = patch_data_redis(mocker)
    mock_redis.incr.return_value = failures
    mock_redis.get.side_effect = [None, None]
    mock_redis.set.return_value = True
    mocker.patch("analysis.score_engine.compute_and_cache_score", side_effect=compute)
    from app.api.data._backfill import _backfill_missing_scores
    _backfill_missing_scores(["AAPL"], "RANGE_BOUND")
    return mock_redis


def test_backfill_missing_scores_clears_cooldown_on_failure(mocker):
    async def boom(symbol, regime):
        raise RuntimeError("transient")
    mock_redis = _run_score_backfill(mocker, boom)
    mock_redis.delete.assert_called_once_with("score_backfill_tried:AAPL")


def test_backfill_missing_scores_keeps_cooldown_after_repeated_failures(mocker):
    async def boom(symbol, regime):
        raise RuntimeError("persistent")
    mock_redis = _run_score_backfill(mocker, boom, failures=3)
    mock_redis.incr.assert_called_once_with("score_backfill_failures:AAPL")
    mock_redis.delete.assert_not_called()


def test_backfill_missing_scores_shortens_cooldown_when_unscoreable(mocker):
    async def none(symbol, regime):
        return None
    mock_redis = _run_score_backfill(mocker, none)
    mock_redis.expire.assert_called_once_with("score_backfill_tried:AAPL", 60)
    mock_redis.delete.assert_not_called()


def test_backfill_missing_scores_keeps_cooldown_on_success(mocker):
    async def ok(symbol, regime):
        return 55.0
    mock_redis = _run_score_backfill(mocker, ok)
    mock_redis.delete.assert_not_called()
    mock_redis.expire.assert_not_called()


def test_sentiment_returns_shape(mocker):
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    mock_conn.execute.return_value.fetchall.return_value = []
    mock_conn.execute.return_value.scalar.return_value = datetime.now(timezone.utc)  # fresh: skip on-demand backfill
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)
    resp = client.get("/data/sentiment/aapl?days=14")
    assert resp.status_code == 200
    body = resp.json()
    assert body["symbol"] == "AAPL"
    assert body["days"] == 14
    assert body["points"] == []
    assert body["backfilling"] is False


def test_sentiment_no_polygon_news_row_triggers_on_demand_backfill(mocker):
    """A symbol with no polygon_news row at all (MAX(time) is NULL) must
    trigger the on-demand news backfill, mirroring OHLCV's zero-rows case."""
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    mock_conn.execute.return_value.fetchall.return_value = []
    mock_conn.execute.return_value.scalar.return_value = None
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)
    mocker.patch("app.core.config.settings.POLYGON_API_KEY_2", "fake-key-2")
    mocker.patch("app.api.data._backfill._try_reserve_news_backfill", return_value=True)
    mock_backfill = mocker.patch("app.tasks.ingest_tasks.ondemand_news_backfill.delay")

    resp = client.get("/data/sentiment/NEWSYM")

    assert resp.status_code == 200
    assert resp.json()["backfilling"] is True
    mock_backfill.assert_called_once_with("NEWSYM")


def test_sentiment_stale_polygon_news_triggers_on_demand_backfill(mocker):
    """A polygon_news row older than _NEWS_STALE_HOURS must still trigger a
    refresh attempt, not just a symbol with zero rows ever."""
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    mock_conn.execute.return_value.fetchall.return_value = []
    mock_conn.execute.return_value.scalar.return_value = datetime.now(timezone.utc) - timedelta(hours=48)
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)
    mocker.patch("app.core.config.settings.POLYGON_API_KEY_2", "fake-key-2")
    mocker.patch("app.api.data._backfill._try_reserve_news_backfill", return_value=True)
    mock_backfill = mocker.patch("app.tasks.ingest_tasks.ondemand_news_backfill.delay")

    resp = client.get("/data/sentiment/STALESYM")

    assert resp.status_code == 200
    assert resp.json()["backfilling"] is True
    mock_backfill.assert_called_once_with("STALESYM")


def test_sentiment_fresh_polygon_news_skips_on_demand_backfill(mocker):
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    mock_conn.execute.return_value.fetchall.return_value = []
    mock_conn.execute.return_value.scalar.return_value = datetime.now(timezone.utc) - timedelta(hours=1)
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)
    mocker.patch("app.core.config.settings.POLYGON_API_KEY_2", "fake-key-2")
    reserve = mocker.patch("app.api.data._backfill._try_reserve_news_backfill")

    resp = client.get("/data/sentiment/FRESHSYM")

    assert resp.status_code == 200
    assert resp.json()["backfilling"] is False
    reserve.assert_not_called()


def test_sentiment_no_polygon_keys_never_reports_backfilling(mocker):
    """Without either Polygon key there's no reserved on-demand news lane
    (no fallback possible), so the client shouldn't be told to keep
    polling."""
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    mock_conn.execute.return_value.fetchall.return_value = []
    mock_conn.execute.return_value.scalar.return_value = None
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)
    mocker.patch("app.core.config.settings.POLYGON_API_KEY", "")
    mocker.patch("app.core.config.settings.POLYGON_API_KEY_2", "")
    reserve = mocker.patch("app.api.data._backfill._try_reserve_news_backfill")

    resp = client.get("/data/sentiment/NOKEY2")

    assert resp.status_code == 200
    assert resp.json()["backfilling"] is False
    reserve.assert_not_called()


def test_sentiment_reports_backfilling_when_only_key1_configured(mocker):
    """Key 2 being unset must not disable on-demand news backfills outright
    — the reserved lane falls back to key 1, so `backfilling` should still
    turn on."""
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    mock_conn.execute.return_value.fetchall.return_value = []
    mock_conn.execute.return_value.scalar.return_value = None
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)
    mocker.patch("app.core.config.settings.POLYGON_API_KEY", "fake-key-1")
    mocker.patch("app.core.config.settings.POLYGON_API_KEY_2", "")
    mocker.patch("app.api.data._backfill._try_reserve_news_backfill", return_value=True)
    mocker.patch("app.tasks.ingest_tasks.ondemand_news_backfill.delay")

    resp = client.get("/data/sentiment/KEY1ONLY")

    assert resp.status_code == 200
    assert resp.json()["backfilling"] is True


def test_try_reserve_news_backfill_noop_without_either_api_key(mocker):
    mocker.patch("app.core.config.settings.POLYGON_API_KEY", "")
    mocker.patch("app.core.config.settings.POLYGON_API_KEY_2", "")
    mock_redis = patch_data_redis(mocker)
    from app.api.data._backfill import _try_reserve_news_backfill
    assert _try_reserve_news_backfill("AAPL") is False
    mock_redis.get.assert_not_called()


def test_try_reserve_news_backfill_falls_back_when_only_key1_configured(mocker):
    """ingest/polygon_keys.py's on-demand news lane borrows key 1's reserved
    slot when key 2 isn't configured, so the reservation gate here must not
    refuse to even try just because key 2 specifically is unset."""
    mocker.patch("app.core.config.settings.POLYGON_API_KEY", "fake-key-1")
    mocker.patch("app.core.config.settings.POLYGON_API_KEY_2", "")
    mock_redis = patch_data_redis(mocker)
    mock_redis.get.return_value = None
    from app.api.data._backfill import _try_reserve_news_backfill
    assert _try_reserve_news_backfill("AAPL") is True


def test_try_reserve_news_backfill_respects_cooldown(mocker):
    mocker.patch("app.core.config.settings.POLYGON_API_KEY_2", "fake-key-2")
    mock_redis = patch_data_redis(mocker)
    mock_redis.get.return_value = b"1"
    from app.api.data._backfill import _try_reserve_news_backfill
    assert _try_reserve_news_backfill("AAPL") is False
    mock_redis.set.assert_not_called()


def test_try_reserve_news_backfill_claims_cooldown_immediately(mocker):
    mocker.patch("app.core.config.settings.POLYGON_API_KEY_2", "fake-key-2")
    mock_redis = patch_data_redis(mocker)
    mock_redis.get.return_value = None
    from app.api.data._backfill import _BACKFILL_COOLDOWN_SECONDS, _try_reserve_news_backfill
    assert _try_reserve_news_backfill("AAPL") is True
    mock_redis.set.assert_called_once_with(
        "news_backfill_tried:AAPL", "1", nx=True, ex=_BACKFILL_COOLDOWN_SECONDS)


def test_news_backfill_failure_still_returns_empty_shape(mocker):
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    mock_conn.execute.return_value.fetchall.return_value = []
    mock_conn.execute.return_value.scalar.return_value = None
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)
    mocker.patch("app.core.config.settings.POLYGON_API_KEY_2", "fake-key-2")
    mocker.patch("app.api.data._backfill._try_reserve_news_backfill", return_value=True)
    mocker.patch("app.tasks.ingest_tasks.ondemand_news_backfill.delay", side_effect=RuntimeError("boom"))

    resp = client.get("/data/sentiment/BADSYM")

    assert resp.status_code == 200
    assert resp.json()["points"] == []


def test_macro_missing_series():
    resp = client.get("/data/macro")
    assert resp.status_code == 422


def test_macro_triggers_on_demand_backfill_when_empty(mocker):
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    mock_conn.execute.return_value.fetchall.return_value = []
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)
    mock_backfill = mocker.patch("app.api.data.macro._backfill_missing_macro_series")
    resp = client.get("/data/macro?series=vixcls")
    assert resp.status_code == 200
    assert resp.json()["observations"] == []
    mock_backfill.assert_called_once_with("VIXCLS")


def test_backfill_missing_macro_series_noop_without_fred_key(mocker):
    mocker.patch("app.core.config.settings.FRED_API_KEY", "")
    mock_redis = patch_data_redis(mocker)
    from app.api.data.macro import _backfill_missing_macro_series
    _backfill_missing_macro_series("VIXCLS")
    mock_redis.get.assert_not_called()


def test_backfill_missing_macro_series_respects_cooldown(mocker):
    mocker.patch("app.core.config.settings.FRED_API_KEY", "fake-key")
    mock_redis = patch_data_redis(mocker)
    mock_redis.get.return_value = b"1"
    mock_asyncio_run = mocker.patch("asyncio.run")
    from app.api.data.macro import _backfill_missing_macro_series
    _backfill_missing_macro_series("VIXCLS")
    mock_asyncio_run.assert_not_called()


def test_fundamentals_returns_shape(mocker):
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    mock_conn.execute.return_value.fetchall.return_value = []
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)
    mocker.patch("app.api.data._backfill._try_reserve_fundamentals_backfill", return_value=True)
    mock_backfill = mocker.patch("app.tasks.ingest_tasks.ondemand_fundamentals_backfill.delay")
    resp = client.get("/data/fundamentals/AAPL")
    assert resp.status_code == 200
    body = resp.json()
    assert body["symbol"] == "AAPL"
    assert body["records"] == []
    assert body["backfilling"] is True
    mock_backfill.assert_called_once_with("AAPL")


def test_fundamentals_sufficient_rows_skip_on_demand_backfill(mocker):
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    mock_conn.execute.return_value.fetchall.return_value = [
        (date(2026, 6, 27), "Q", None, None, 2.02, None, None, None, None, None, None, None, None),
    ]
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)
    reserve = mocker.patch("app.api.data._backfill._try_reserve_fundamentals_backfill")
    mocker.patch("app.api.data._backfill._backfill_missing_fmp_ratios")
    mocker.patch("app.api.data._backfill._fmp_ratios_today", return_value=None)
    resp = client.get("/data/fundamentals/AAPL")
    assert resp.status_code == 200
    assert resp.json()["backfilling"] is False
    reserve.assert_not_called()


def test_fundamentals_keeps_reporting_backfilling_when_another_request_already_reserved_it(mocker):
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    mock_conn.execute.return_value.fetchall.return_value = []
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)
    reserve = mocker.patch("app.api.data._backfill._try_reserve_fundamentals_backfill", return_value=False)
    background_task = mocker.patch("app.tasks.ingest_tasks.ondemand_fundamentals_backfill.delay")

    resp = client.get("/data/fundamentals/PMO")

    assert resp.status_code == 200
    assert resp.json()["backfilling"] is True
    reserve.assert_called_once_with("PMO")
    background_task.assert_not_called()


def test_fundamentals_backfill_failure_still_returns_empty_shape(mocker):
    """A failed on-demand backfill dispatch must not turn into a 500 — same
    guard as OHLCV's equivalent test (see _dispatch_ondemand_backfill)."""
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    mock_conn.execute.return_value.fetchall.return_value = []
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)
    mocker.patch("app.api.data._backfill._try_reserve_fundamentals_backfill", return_value=True)
    mocker.patch(
        "app.tasks.ingest_tasks.ondemand_fundamentals_backfill.delay", side_effect=RuntimeError("boom"))
    resp = client.get("/data/fundamentals/BADSYM")
    assert resp.status_code == 200
    assert resp.json()["records"] == []


def test_try_reserve_fundamentals_backfill_respects_cooldown(mocker):
    mock_redis = patch_data_redis(mocker)
    mock_redis.get.return_value = b"1"
    from app.api.data._backfill import _try_reserve_fundamentals_backfill
    assert _try_reserve_fundamentals_backfill("AAPL") is False
    mock_redis.set.assert_not_called()


def test_try_reserve_fundamentals_backfill_claims_cooldown_immediately(mocker):
    mock_redis = patch_data_redis(mocker)
    mock_redis.get.return_value = None
    from app.api.data._backfill import (
        _BACKFILL_COOLDOWN_SECONDS,
        _try_reserve_fundamentals_backfill,
    )
    assert _try_reserve_fundamentals_backfill("AAPL") is True
    mock_redis.set.assert_called_once_with(
        "fundamentals_backfill_tried:AAPL", "1", nx=True, ex=_BACKFILL_COOLDOWN_SECONDS)


def test_fundamentals_merges_fmp_ratios_into_latest_record_only(mocker):
    """EDGAR never populates pe_ratio/ev_ebitda/eps_beat_pct — the FMP cache
    row should fill them on the newest record (index 0) and leave older
    quarters (which the merge never touches) as EDGAR returned them."""
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    mock_conn.execute.return_value.fetchall.return_value = [
        (date(2026, 6, 27), "Q", None, None, 2.02, None, None, None, None, None, None, None, None),
        (date(2026, 3, 28), "Q", None, None, 2.01, None, None, None, None, None, None, None, None),
    ]
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)
    mocker.patch("app.api.data._backfill._backfill_missing_fmp_ratios")
    mocker.patch("app.api.data._backfill._fmp_ratios_today", return_value={
        "pe_ratio": 36.5263, "ev_ebitda": 28.1583, "eps_estimate": 1.89, "eps_beat_pct": 6.8783,
    })
    resp = client.get("/data/fundamentals/AAPL")
    assert resp.status_code == 200
    records = resp.json()["records"]
    assert records[0]["pe_ratio"] == 36.5263
    assert records[0]["ev_ebitda"] == 28.1583
    assert records[0]["eps_beat_pct"] == 6.8783
    assert records[1]["pe_ratio"] is None  # older quarter untouched


def test_fundamentals_does_not_overwrite_existing_values_with_fmp(mocker):
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    mock_conn.execute.return_value.fetchall.return_value = [
        (date(2026, 6, 27), "Q", None, None, 2.02, None, None, None, None, None, 99.0, None, None),
    ]
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)
    mocker.patch("app.api.data._backfill._backfill_missing_fmp_ratios")
    mocker.patch("app.api.data._backfill._fmp_ratios_today", return_value={
        "pe_ratio": 36.5263, "ev_ebitda": None, "eps_estimate": None, "eps_beat_pct": None,
    })
    resp = client.get("/data/fundamentals/AAPL")
    assert resp.json()["records"][0]["pe_ratio"] == 99.0  # DB value wins over FMP


def test_fundamentals_skips_fmp_lookup_when_no_records(mocker):
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    mock_conn.execute.return_value.fetchall.return_value = []
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)
    mocker.patch("app.api.data._backfill._try_reserve_fundamentals_backfill", return_value=True)
    mocker.patch("app.tasks.ingest_tasks.ondemand_fundamentals_backfill.delay")
    mock_fmp_backfill = mocker.patch("app.api.data._backfill._backfill_missing_fmp_ratios")
    resp = client.get("/data/fundamentals/BADSYM")
    assert resp.json()["records"] == []
    mock_fmp_backfill.assert_not_called()


def test_backfill_missing_fmp_ratios_noop_without_api_key(mocker):
    mocker.patch("app.core.config.settings.FMP_API_KEY", "")
    mock_redis = patch_data_redis(mocker)
    from app.api.data._backfill import _backfill_missing_fmp_ratios
    asyncio.run(_backfill_missing_fmp_ratios("AAPL"))
    mock_redis.get.assert_not_called()


def test_backfill_missing_fmp_ratios_respects_cooldown(mocker):
    mocker.patch("app.core.config.settings.FMP_API_KEY", "test-key")
    mock_redis = patch_data_redis(mocker)
    mock_redis.get.return_value = b"1"
    mock_async_session = mocker.patch("app.core.database.FastAPISessionLocal")
    from app.api.data._backfill import _backfill_missing_fmp_ratios
    asyncio.run(_backfill_missing_fmp_ratios("AAPL"))
    mock_async_session.assert_not_called()


def test_fmp_ratios_today_returns_none_when_no_cache_row(mocker):
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    mock_conn.execute.return_value.fetchone.return_value = None
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)
    from app.api.data._backfill import _fmp_ratios_today
    assert _fmp_ratios_today("AAPL") is None


def test_symbol_meta_returns_shape(mocker):
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    updated_at = datetime(2026, 9, 9, 12, 0, 0)
    mock_conn.execute.return_value.fetchone.return_value = (
        "Apple Inc.", "Technology", "7372", "Nasdaq", updated_at)
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)
    resp = client.get("/data/meta/aapl")
    assert resp.status_code == 200
    body = resp.json()
    assert body == {
        "symbol": "AAPL", "name": "Apple Inc.", "sector": "Technology",
        "sic_code": "7372", "exchange": "Nasdaq", "updated_at": updated_at.isoformat(),
        "backfilling": False,
    }


def test_symbol_meta_brackets_common_stock_suffix(mocker):
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    mock_conn.execute.return_value.fetchone.return_value = ("Tesla, Inc. Common Stock", None, None, None, None)
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)
    resp = client.get("/data/meta/tsla")
    assert resp.status_code == 200
    assert resp.json()["name"] == "Tesla, Inc. (Common Stock)"


def test_symbol_meta_brackets_class_common_stock_suffix(mocker):
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    mock_conn.execute.return_value.fetchone.return_value = (
        "Alphabet Inc. Class A Common Stock", None, None, None, None)
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)
    resp = client.get("/data/meta/googl")
    assert resp.status_code == 200
    assert resp.json()["name"] == "Alphabet Inc. (Class A Common Stock)"


def test_symbol_meta_missing_triggers_on_demand_backfill(mocker):
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    mock_conn.execute.return_value.fetchone.return_value = None
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)
    mocker.patch("app.api.data._backfill._try_reserve_symbol_meta_backfill", return_value=True)
    mock_backfill = mocker.patch("app.tasks.ingest_tasks.ondemand_symbol_meta_backfill.delay")
    resp = client.get("/data/meta/NEWSYM")
    assert resp.status_code == 200
    body = resp.json()
    assert body == {
        "symbol": "NEWSYM", "name": None, "sector": None,
        "sic_code": None, "exchange": None, "updated_at": None, "backfilling": True,
    }
    mock_backfill.assert_called_once_with(["NEWSYM"])


def test_symbol_meta_backfill_failure_still_returns_empty_shape(mocker):
    """A failed on-demand backfill dispatch must not turn into a 500 — same
    guard as OHLCV's equivalent test (see _dispatch_ondemand_backfill)."""
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    mock_conn.execute.return_value.fetchone.return_value = None
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)
    mocker.patch("app.api.data._backfill._try_reserve_symbol_meta_backfill", return_value=True)
    mocker.patch(
        "app.tasks.ingest_tasks.ondemand_symbol_meta_backfill.delay", side_effect=RuntimeError("boom"))
    resp = client.get("/data/meta/BADSYM")
    assert resp.status_code == 200
    assert resp.json() == {
        "symbol": "BADSYM", "name": None, "sector": None,
        "sic_code": None, "exchange": None, "updated_at": None, "backfilling": True,
    }


def test_symbol_meta_present_skips_on_demand_backfill(mocker):
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    mock_conn.execute.return_value.fetchone.return_value = ("Apple Inc.", "Technology", "7372", "Nasdaq", None)
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)
    reserve = mocker.patch("app.api.data._backfill._try_reserve_symbol_meta_backfill")
    resp = client.get("/data/meta/AAPL")
    assert resp.status_code == 200
    assert resp.json()["backfilling"] is False
    reserve.assert_not_called()


def test_symbol_meta_keeps_reporting_backfilling_when_another_request_already_reserved_it(mocker):
    """Same regression as get_ohlcv's equivalent test: a request that loses
    the cooldown reservation to an earlier one must still report
    backfilling=True, or a polling client gives up after one retry."""
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    mock_conn.execute.return_value.fetchone.return_value = None
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)
    mocker.patch("app.core.config.settings.POLYGON_API_KEY", "fake-key")
    reserve = mocker.patch("app.api.data._backfill._try_reserve_symbol_meta_backfill", return_value=False)
    background_task = mocker.patch("app.tasks.ingest_tasks.ondemand_symbol_meta_backfill.delay")

    resp = client.get("/data/meta/PMO")

    assert resp.status_code == 200
    assert resp.json()["backfilling"] is True
    reserve.assert_called_once_with("PMO")
    background_task.assert_not_called()


def test_symbol_meta_no_api_key_still_reports_backfilling(mocker):
    """Unlike OHLCV, symbol-meta backfill tries SEC EDGAR first (no API key
    needed) and only falls back to FMP per-symbol (never Polygon) — so this
    must still dispatch even with POLYGON_API_KEY unset."""
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    mock_conn.execute.return_value.fetchone.return_value = None
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)
    mocker.patch("app.core.config.settings.POLYGON_API_KEY", "")
    reserve = mocker.patch("app.api.data._backfill._try_reserve_symbol_meta_backfill", return_value=True)
    mock_backfill = mocker.patch("app.tasks.ingest_tasks.ondemand_symbol_meta_backfill.delay")

    resp = client.get("/data/meta/NOKEY")

    assert resp.status_code == 200
    assert resp.json()["backfilling"] is True
    reserve.assert_called_once_with("NOKEY")
    mock_backfill.assert_called_once_with(["NOKEY"])


def test_meta_batch_returns_names_for_known_symbols_only(mocker):
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    mock_conn.execute.return_value.fetchall.return_value = [
        ("AAPL", "Apple Inc."), ("NVDA", "NVIDIA Corporation"),
    ]
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)
    mocker.patch("app.api.data._backfill._try_reserve_symbol_meta_backfill", return_value=False)

    resp = client.get("/data/meta-batch", params={"symbols": "AAPL,NVDA,YOU"})

    assert resp.status_code == 200
    assert resp.json() == {"names": {"AAPL": "Apple Inc.", "NVDA": "NVIDIA Corporation"}}


def test_meta_batch_cleans_common_stock_suffix(mocker):
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    mock_conn.execute.return_value.fetchall.return_value = [
        ("TSLA", "Tesla, Inc. Common Stock"),
    ]
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)

    resp = client.get("/data/meta-batch", params={"symbols": "tsla"})

    assert resp.json() == {"names": {"TSLA": "Tesla, Inc. (Common Stock)"}}


def test_meta_batch_backfills_missing_symbols_in_one_batched_job(mocker):
    """Names already on file come back immediately; symbols with none are
    backfilled in the background as a single batched job (not one job per
    symbol) and simply omitted from this response — the next request picks
    up whatever landed. Many of ApeWisdom's ranked "tickers" are meme-slang,
    not real symbols, so those stay permanently un-backfillable and
    harmlessly absent rather than retried forever (cooldown-gated same as
    GET /data/meta/{symbol})."""
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    mock_conn.execute.return_value.fetchall.return_value = [("AAPL", "Apple Inc.")]
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)
    reserve = mocker.patch("app.api.data._backfill._try_reserve_symbol_meta_backfill",
                            side_effect=lambda sym: sym != "TP")  # TP already on cooldown
    mock_backfill = mocker.patch("app.tasks.ingest_tasks.ondemand_symbol_meta_backfill.delay")

    resp = client.get("/data/meta-batch", params={"symbols": "AAPL,YOU,TP"})

    assert resp.json() == {"names": {"AAPL": "Apple Inc."}}
    assert reserve.call_args_list == [mocker.call("YOU"), mocker.call("TP")]
    mock_backfill.assert_called_once_with(["YOU"])


def test_change_batch_computes_pct_change_from_last_two_daily_closes(mocker):
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    mock_conn.execute.return_value.fetchall.return_value = [
        ("AAPL", datetime(2026, 9, 16), 220.0),
        ("AAPL", datetime(2026, 9, 15), 200.0),
    ]
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)

    resp = client.get("/data/change-batch", params={"symbols": "AAPL"})

    assert resp.status_code == 200
    assert resp.json() == {"changes": {"AAPL": {"close": 220.0, "change_pct": 10.0}}}


def test_change_batch_omits_symbols_with_fewer_than_two_bars(mocker):
    mock_conn = mocker.MagicMock()
    mock_conn.__enter__ = mocker.MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = mocker.MagicMock(return_value=False)
    mock_conn.execute.return_value.fetchall.return_value = [
        ("NEWSYM", datetime(2026, 9, 16), 5.0),
    ]
    mocker.patch("app.core.database.sync_engine.connect", return_value=mock_conn)

    resp = client.get("/data/change-batch", params={"symbols": "NEWSYM"})

    assert resp.json() == {"changes": {}}


def test_change_batch_empty_symbols_skips_query(mocker):
    connect = mocker.patch("app.core.database.sync_engine.connect")

    resp = client.get("/data/change-batch", params={"symbols": ""})

    assert resp.json() == {"changes": {}}
    connect.assert_not_called()


def test_try_reserve_symbol_meta_backfill_works_without_api_key(mocker):
    """No POLYGON_API_KEY gate: the backfill itself tries SEC EDGAR first
    (ingest/sectors.py), which needs no key."""
    mocker.patch("app.core.config.settings.POLYGON_API_KEY", "")
    mock_redis = patch_data_redis(mocker)
    mock_redis.get.return_value = None
    from app.api.data._backfill import _try_reserve_symbol_meta_backfill
    assert _try_reserve_symbol_meta_backfill("AAPL") is True
    mock_redis.set.assert_called_once()


def test_try_reserve_symbol_meta_backfill_respects_cooldown(mocker):
    mocker.patch("app.core.config.settings.POLYGON_API_KEY", "test-key")
    mock_redis = patch_data_redis(mocker)
    mock_redis.get.return_value = b"1"
    from app.api.data._backfill import _try_reserve_symbol_meta_backfill
    assert _try_reserve_symbol_meta_backfill("AAPL") is False
    mock_redis.set.assert_not_called()


def test_try_reserve_symbol_meta_backfill_claims_cooldown_immediately(mocker):
    """The retry cooldown is claimed as part of the reservation itself, not
    only after a failed fetch — a successful fetch makes it moot anyway
    (the next request finds the row populated and never reaches this
    check), so reserving unconditionally costs nothing and prevents
    concurrent requests for the same symbol from each queuing their own
    background fetch."""
    mocker.patch("app.core.config.settings.POLYGON_API_KEY", "test-key")
    mock_redis = patch_data_redis(mocker)
    mock_redis.get.return_value = None
    from app.api.data._backfill import (
        _SYMBOL_META_RETRY_COOLDOWN_SECONDS,
        _try_reserve_symbol_meta_backfill,
    )
    assert _try_reserve_symbol_meta_backfill("NEWSYM") is True
    mock_redis.set.assert_called_once_with(
        "symbol_meta_backfill_tried:NEWSYM", "1", nx=True, ex=_SYMBOL_META_RETRY_COOLDOWN_SECONDS)




def test_social_buzz_sorts_by_mentions_desc_and_truncates_to_50(mocker):
    mock_redis = patch_data_redis(mocker)
    mock_redis.get.return_value = None
    by_ticker = {
        f"SYM{i}": {"ticker": f"SYM{i}", "mentions": i, "upvotes": i * 2}
        for i in range(150)
    }
    mocker.patch("app.api.data.sentiment.fetch_apewisdom", new=AsyncMock(return_value=by_ticker))
    resp = client.get("/data/social-buzz")
    assert resp.status_code == 200
    rows = resp.json()["rows"]
    assert len(rows) == 50
    assert rows[0]["symbol"] == "SYM149"
    assert rows[0]["rank"] == 1
    assert rows[0]["mentions"] == 149
    assert rows[-1]["mentions"] == 100  # top 50 of 0..149 by mentions
    assert resp.json()["fetched_at"]
    mock_redis.setex.assert_called_once()
    assert mock_redis.setex.call_args[0][0] == "social_buzz:top50"
    assert mock_redis.setex.call_args[0][1] == 3600


def test_social_buzz_excludes_index_etfs_from_fresh_fetch(mocker):
    mock_redis = patch_data_redis(mocker)
    mock_redis.get.return_value = None
    by_ticker = {
        "SPY": {"ticker": "SPY", "mentions": 999, "upvotes": 999},
        "VOO": {"ticker": "VOO", "mentions": 900, "upvotes": 900},
        "QQQ": {"ticker": "QQQ", "mentions": 800, "upvotes": 800},
        "GME": {"ticker": "GME", "mentions": 10, "upvotes": 50},
    }
    mocker.patch("app.api.data.sentiment.fetch_apewisdom", new=AsyncMock(return_value=by_ticker))
    resp = client.get("/data/social-buzz")
    assert resp.status_code == 200
    symbols = {r["symbol"] for r in resp.json()["rows"]}
    assert symbols == {"GME"}


def test_social_buzz_excludes_index_etfs_from_cache(mocker):
    mock_redis = patch_data_redis(mocker)
    mock_redis.get.return_value = (
        '{"rows": ['
        '{"rank": 1, "symbol": "SPY", "mentions": 999, "upvotes": 999, "score": 0.5}, '
        '{"rank": 2, "symbol": "GME", "mentions": 10, "upvotes": 50, "score": 0.5}], '
        '"fetched_at": "2026-09-09T22:00:00-04:00"}'
    )
    resp = client.get("/data/social-buzz")
    assert resp.status_code == 200
    symbols = {r["symbol"] for r in resp.json()["rows"]}
    assert symbols == {"GME"}


def test_social_buzz_includes_sentiment_score(mocker):
    mock_redis = patch_data_redis(mocker)
    mock_redis.get.return_value = None
    by_ticker = {"GME": {"ticker": "GME", "mentions": 10, "upvotes": 50}}
    mocker.patch("app.api.data.sentiment.fetch_apewisdom", new=AsyncMock(return_value=by_ticker))
    resp = client.get("/data/social-buzz")
    assert resp.status_code == 200
    row = resp.json()["rows"][0]
    assert row["symbol"] == "GME"
    assert row["score"] == 0.5


def test_social_buzz_serves_from_redis_cache_without_calling_apewisdom(mocker):
    mock_redis = patch_data_redis(mocker)
    mock_redis.get.return_value = (
        '{"rows": [{"rank": 1, "symbol": "GME", "mentions": 10, "upvotes": 50, "score": 0.5}], '
        '"fetched_at": "2026-09-09T22:00:00-04:00"}'
    )
    mock_fetch = mocker.patch("app.api.data.sentiment.fetch_apewisdom", new=AsyncMock())
    resp = client.get("/data/social-buzz")
    assert resp.status_code == 200
    assert resp.json()["rows"][0]["symbol"] == "GME"
    assert resp.json()["fetched_at"] == "2026-09-09T22:00:00-04:00"
    mock_fetch.assert_not_called()
    mock_redis.setex.assert_not_called()


def test_dispatch_failure_releases_the_cooldown_reservation(mocker):
    from app.api.data._backfill import _dispatch_ondemand_backfill
    mock_redis = patch_data_redis(mocker)
    task = mocker.MagicMock()
    task.delay.side_effect = RuntimeError("broker down")
    _dispatch_ondemand_backfill(task, "AAPL", release_keys=["news_backfill_tried:AAPL"])
    mock_redis.delete.assert_called_once_with("news_backfill_tried:AAPL")


def test_dispatch_success_keeps_the_cooldown_reservation(mocker):
    from app.api.data._backfill import _dispatch_ondemand_backfill
    mock_redis = patch_data_redis(mocker)
    _dispatch_ondemand_backfill(mocker.MagicMock(), "AAPL", release_keys=["news_backfill_tried:AAPL"])
    mock_redis.delete.assert_not_called()


def test_screener_rank_window_slices_descending_ranks(mocker):
    """Rank-window templates (Top 10% = ranks 1-10 of the top 100, ...):
    min_rank/max_rank slice the cache ranked best-first, so a top tier is
    never empty just because no score cleared a fixed cutoff, and adjacent
    windows don't overlap."""
    mock_redis = MagicMock()
    mock_redis.get.side_effect = lambda k: b"RANGE_BOUND" if k == "market:regime" else None
    mock_redis.mget.return_value = []
    scores = {f"S{i}": float(40 + i) for i in range(10)}  # S0=40 .. S9=49
    _mock_score_index(mocker, scores)
    with data_redis(mock_redis):
        top = client.get("/data/screener?min_rank=1&max_rank=2").json()
        mid = client.get("/data/screener?min_rank=3&max_rank=7").json()
        tail = client.get("/data/screener?min_rank=8&max_rank=100").json()
    assert [r["symbol"] for r in top["results"]] == ["S9", "S8"]
    assert [r["symbol"] for r in mid["results"]] == ["S7", "S6", "S5", "S4", "S3"]
    assert [r["symbol"] for r in tail["results"]] == ["S2", "S1", "S0"]  # fewer than 100 scored
    assert (top["min_score"], top["max_score"]) == (48.0, 49.0)


def test_screener_rank_window_ties_at_boundary_stay_in_one_tier(mocker):
    """A score tie straddling a tier boundary must not put a symbol in both
    tiers or shrink either: windows slice ranked symbols, not a score range."""
    mock_redis = MagicMock()
    mock_redis.get.side_effect = lambda k: b"RANGE_BOUND" if k == "market:regime" else None
    mock_redis.mget.return_value = []
    # Ranks 2-4 all score 50.0, so the 1-2 / 3-4 boundary falls inside the tie.
    _mock_score_index(mocker, {"A": 60.0, "T1": 50.0, "T2": 50.0, "T3": 50.0, "Z": 40.0})
    with data_redis(mock_redis):
        top = client.get("/data/screener?min_rank=1&max_rank=2&limit=2").json()
        nxt = client.get("/data/screener?min_rank=3&max_rank=4&limit=2").json()
    top_syms = [r["symbol"] for r in top["results"]]
    nxt_syms = [r["symbol"] for r in nxt["results"]]
    assert len(top_syms) == 2 and len(nxt_syms) == 2
    assert top_syms[0] == "A"
    assert not set(top_syms) & set(nxt_syms)
    assert set(top_syms[1:] + nxt_syms) == {"T1", "T2", "T3"}


def test_screener_rank_window_rejects_inverted_range():
    with data_redis(MagicMock()):
        resp = client.get("/data/screener?min_rank=30&max_rank=10")
    assert resp.status_code == 400
