"""ingest/splits.py: Polygon split events upserted for traded symbols."""
from datetime import date
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from ingest import splits


async def test_refresh_traded_splits_upserts_polygon_events(mocker):
    mocker.patch("ingest.splits.acquire_polygon_key", AsyncMock(return_value="k"))
    requested = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(request.url.params["ticker"])
        results = ([{"execution_date": "2026-11-20", "split_from": 1, "split_to": 8}]
                   if request.url.params["ticker"] == "SNDK" else [])
        return httpx.Response(200, json={"results": results})

    real_client = httpx.AsyncClient
    mocker.patch("ingest.splits.httpx.AsyncClient",
                 lambda **kw: real_client(transport=httpx.MockTransport(handler)))

    read_conn, write_conn = MagicMock(), MagicMock()
    read_conn.execute.return_value.fetchall.return_value = [("SNDK",), ("AAPL",)]
    engine = MagicMock()
    engine.connect.return_value.__enter__.return_value = read_conn
    engine.begin.return_value.__enter__.return_value = write_conn

    assert await splits.refresh_traded_splits(engine) == 1
    assert requested == ["AAPL", "SNDK"]
    rows = write_conn.execute.call_args.args[1]
    assert rows == [{"symbol": "SNDK", "execution_date": date(2026, 11, 20),
                     "split_from": 1, "split_to": 8}]


async def test_refresh_traded_splits_writes_nothing_without_events(mocker):
    mocker.patch("ingest.splits.acquire_polygon_key", AsyncMock(return_value="k"))
    real_client = httpx.AsyncClient
    mocker.patch("ingest.splits.httpx.AsyncClient", lambda **kw: real_client(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"results": []}))))
    read_conn = MagicMock()
    read_conn.execute.return_value.fetchall.return_value = [("AAPL",)]
    engine = MagicMock()
    engine.connect.return_value.__enter__.return_value = read_conn

    assert await splits.refresh_traded_splits(engine) == 0
    engine.begin.assert_not_called()


async def test_refresh_traded_splits_includes_extra_held_symbols(mocker):
    mocker.patch("ingest.splits.acquire_polygon_key", AsyncMock(return_value="k"))
    requested = []

    def handler(request):
        requested.append(request.url.params["ticker"])
        return httpx.Response(200, json={"results": []})

    real_client = httpx.AsyncClient
    mocker.patch("ingest.splits.httpx.AsyncClient",
                 lambda **kw: real_client(transport=httpx.MockTransport(handler)))
    read_conn = MagicMock()
    read_conn.execute.return_value.fetchall.return_value = [("SNDK",)]
    engine = MagicMock()
    engine.connect.return_value.__enter__.return_value = read_conn

    await splits.refresh_traded_splits(engine, extra_symbols=["CALX", "SNDK"])
    assert requested == ["CALX", "SNDK"]  # union, deduped


def test_pre_open_split_refresh_covers_held_positions(mocker):
    from app.tasks import execution_tasks
    mocker.patch("execution.broker.broker_enabled", return_value=True)
    broker = MagicMock()
    broker.get_positions.return_value = [{"symbol": "CALX"}, {"symbol": "IT"}]
    mocker.patch("execution.broker.AlpacaBroker", return_value=broker)
    refresh = mocker.patch("ingest.splits.refresh_traded_splits", AsyncMock(return_value=3))
    cancel = mocker.patch.object(execution_tasks, "_cancel_exits_before_split")
    assert execution_tasks.pre_open_split_refresh.run() == 3
    assert refresh.call_args.kwargs["extra_symbols"] == ["CALX", "IT"]
    cancel.assert_called_once_with(broker, ["CALX", "IT"])


def test_pre_open_split_refresh_alerts_when_positions_are_unreadable(mocker):
    """The pre-split stops stay active then, and would trigger at the open."""
    from app.tasks import execution_tasks
    mocker.patch("execution.broker.broker_enabled", return_value=True)
    mocker.patch("execution.broker.AlpacaBroker").return_value.get_positions.side_effect = (
        RuntimeError("alpaca down"))
    mocker.patch("ingest.splits.refresh_traded_splits", AsyncMock(return_value=0))
    alert = mocker.patch("app.core.alerting.send_alert")
    execution_tasks.pre_open_split_refresh.run()
    assert alert.call_args.kwargs["level"] == "critical"


def test_known_split_cancels_exits_even_when_the_refresh_fails(mocker):
    from app.tasks import execution_tasks
    mocker.patch("execution.broker.broker_enabled", return_value=True)
    broker = mocker.patch("execution.broker.AlpacaBroker").return_value
    broker.get_positions.return_value = [{"symbol": "CALX"}]
    mocker.patch("ingest.splits.refresh_traded_splits",
                 AsyncMock(side_effect=RuntimeError("polygon down")))
    mocker.patch.object(execution_tasks, "_on_failure")
    cancel = mocker.patch.object(execution_tasks, "_cancel_exits_before_split")
    with pytest.raises(RuntimeError):
        execution_tasks.pre_open_split_refresh.run()
    cancel.assert_called_once_with(broker, ["CALX"])


def test_pre_open_split_refresh_is_scheduled_before_the_open():
    from app.worker import celery_app
    entry = celery_app.conf.beat_schedule["pre-open-split-refresh"]
    assert entry["task"] == "app.tasks.execution_tasks.pre_open_split_refresh"
    assert entry["schedule"].hour == {8} and entry["schedule"].minute == {30}


def test_nightly_journal_sync_backfills_broker_fills_then_journals(mocker):
    from app.tasks import journal_tasks
    calls = []
    mocker.patch("execution.broker.broker_enabled", return_value=True)
    mocker.patch("execution.broker.AlpacaBroker")
    mocker.patch("execution.reconcile.backfill_filled_orders",
                 side_effect=lambda *a, **k: calls.append("backfill") or [])
    mocker.patch("ingest.splits.refresh_traded_splits",
                 AsyncMock(side_effect=lambda *a, **k: calls.append("splits") or 0))
    mocker.patch("journal.builder.sync_trades",
                 side_effect=lambda conn: calls.append("journal") or 0)
    mocker.patch("app.core.database.sync_engine.begin")
    journal_tasks.nightly_journal_sync.run()
    assert calls == ["backfill", "splits", "journal"]


def test_nightly_journal_sync_still_journals_when_backfill_fails(mocker):
    from app.tasks import journal_tasks
    mocker.patch("execution.broker.broker_enabled", return_value=True)
    mocker.patch("execution.broker.AlpacaBroker")
    mocker.patch("execution.reconcile.backfill_filled_orders", side_effect=RuntimeError("alpaca down"))
    mocker.patch("ingest.splits.refresh_traded_splits", AsyncMock(return_value=0))
    sync = mocker.patch("journal.builder.sync_trades", return_value=0)
    mocker.patch("app.core.database.sync_engine.begin")
    alert = mocker.patch("app.core.alerting.send_alert")
    journal_tasks.nightly_journal_sync.run()
    sync.assert_called_once()
    assert "alpaca down" in alert.call_args.args[0]
