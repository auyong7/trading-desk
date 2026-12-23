"""
Tests for /execution API endpoints and Phase 5 task registration.
Auth bypassed via dependency override; broker + Redis mocked.
"""
import json
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.core.auth import get_current_user
from app.core.deps import get_current_admin_user
from app.main import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def _override_get_current_user():
    app.dependency_overrides[get_current_user] = lambda: "test@example.com"
    # Execution controls are intentionally administrator-only because the
    # configured broker account is shared. Individual endpoint tests use an
    # admin override so they remain isolated from the database.
    app.dependency_overrides[get_current_admin_user] = lambda: object()
    yield
    app.dependency_overrides.pop(get_current_user, None)
    app.dependency_overrides.pop(get_current_admin_user, None)

ACCOUNT = {"equity": 100_000.0, "last_equity": 99_000.0, "cash": 60_000.0,
           "buying_power": 200_000.0, "portfolio_value": 100_000.0,
           "trading_blocked": False, "paper": True}


def test_execution_routes_require_admin(mocker):
    def _non_admin():
        raise HTTPException(status_code=403, detail="Admin privileges required")

    app.dependency_overrides[get_current_admin_user] = _non_admin
    execute = mocker.patch("app.api.execution.execute_signal")

    resp = client.post("/execution/orders", json={"symbol": "AAPL", "entry_price": 100})

    assert resp.status_code == 403
    execute.assert_not_called()


@pytest.fixture
def broker_mocks(mocker):
    mocker.patch("app.api.execution.broker_enabled", return_value=True)
    broker = MagicMock()
    broker.paper = True
    broker.get_account.return_value = ACCOUNT
    broker.get_positions.return_value = [{"symbol": "AAPL", "qty": 10.0,
                                          "market_value": 2_000.0}]
    mocker.patch("app.api.execution.AlpacaBroker", return_value=broker)
    redis = MagicMock()
    redis.get.return_value = None
    mocker.patch("execution.circuit_breaker.redis_client", redis)
    # the real sell executor runs behind several API tests; keep it off the DB
    mocker.patch("execution.executor._lock_symbol_sells")
    mocker.patch("execution.executor._outstanding_sell_qty", return_value=0.0)
    return broker, redis


def test_broker_disabled_returns_503(mocker):
    mocker.patch("app.api.execution.broker_enabled", return_value=False)
    resp = client.get("/execution/account")
    assert resp.status_code == 503
    assert "ALPACA" in resp.json()["detail"]


def test_account_snapshot(broker_mocks):
    resp = client.get("/execution/account")
    assert resp.status_code == 200
    assert resp.json()["paper"] is True


def test_clock_uses_broker_when_configured(mocker):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    mocker.patch("app.api.execution.broker_enabled", return_value=True)
    broker = MagicMock()
    broker.get_clock.return_value = {
        "is_open": True,
        "next_open": datetime(2026, 9, 11, 9, 30, tzinfo=ZoneInfo("America/New_York")),
        "next_close": datetime(2026, 9, 10, 16, 0, tzinfo=ZoneInfo("America/New_York")),
    }
    mocker.patch("app.api.execution.AlpacaBroker", return_value=broker)
    resp = client.get("/execution/clock")
    assert resp.status_code == 200
    body = resp.json()
    assert body["source"] == "broker"
    assert body["is_open"] is True
    assert body["next_open"].startswith("2026-09-11T09:30:00")


def test_clock_falls_back_to_local_calendar_without_broker(mocker):
    mocker.patch("app.api.execution.broker_enabled", return_value=False)
    resp = client.get("/execution/clock")
    assert resp.status_code == 200
    body = resp.json()
    assert body["source"] == "calendar_estimate"
    assert isinstance(body["is_open"], bool)
    assert body["next_open"]
    assert body["next_close"]


def test_clock_falls_back_when_broker_call_fails(mocker):
    mocker.patch("app.api.execution.broker_enabled", return_value=True)
    broker = MagicMock()
    broker.get_clock.side_effect = RuntimeError("boom")
    mocker.patch("app.api.execution.AlpacaBroker", return_value=broker)
    resp = client.get("/execution/clock")
    assert resp.status_code == 200
    assert resp.json()["source"] == "calendar_estimate"


def test_local_market_clock_weekday_before_open():
    from datetime import datetime
    from unittest.mock import patch as mock_patch
    from zoneinfo import ZoneInfo

    from app.api.execution import _local_market_clock

    class _FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 9, 10, 8, 0, tzinfo=ZoneInfo("America/New_York"))

    with mock_patch("app.api.execution.datetime", _FrozenDatetime):
        result = _local_market_clock()
    assert result["is_open"] is False
    assert result["next_open"].startswith("2026-09-10T09:30:00")
    assert result["next_close"].startswith("2026-09-10T16:00:00")


def test_local_market_clock_friday_after_close_skips_to_monday():
    from datetime import datetime
    from unittest.mock import patch as mock_patch
    from zoneinfo import ZoneInfo

    from app.api.execution import _local_market_clock

    class _FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 9, 11, 17, 0, tzinfo=ZoneInfo("America/New_York"))  # Friday

    with mock_patch("app.api.execution.datetime", _FrozenDatetime):
        result = _local_market_clock()
    assert result["is_open"] is False
    assert result["next_open"].startswith("2026-09-14T09:30:00")  # Monday
    assert result["next_close"].startswith("2026-09-14T16:00:00")


def test_broker_transport_error_maps_to_502(broker_mocks):
    """Keys set but endpoint unreachable (proxy/DNS/timeout) must be 502, not 500."""
    import requests
    broker, _ = broker_mocks
    broker.get_account.side_effect = requests.exceptions.ProxyError("tunnel failed")
    resp = client.get("/execution/account")
    assert resp.status_code == 502
    assert "unreachable" in resp.json()["detail"].lower()


def test_positions(broker_mocks):
    resp = client.get("/execution/positions")
    assert resp.status_code == 200
    assert resp.json()["count"] == 1


def test_submit_order_rejected_maps_to_422(broker_mocks, mocker):
    mocker.patch("app.api.execution.execute_signal", return_value={
        "status": "rejected",
        "risk": {"passed": False,
                 "checks": [{"name": "position_size", "passed": False, "detail": "x"}]}})
    resp = client.post("/execution/orders", json={
        "symbol": "AAPL", "entry_price": 100.0})
    assert resp.status_code == 422
    assert resp.json()["detail"]["status"] == "rejected"


def test_submit_order_success(broker_mocks, mocker):
    mocker.patch("app.api.execution.execute_signal", return_value={
        "status": "submitted", "order": {"broker_order_id": "ord-1", "id": 1},
        "risk": {"passed": True, "checks": []}})
    resp = client.post("/execution/orders", json={
        "symbol": "AAPL", "entry_price": 100.0, "strategy": "manual"})
    assert resp.status_code == 200
    assert resp.json()["status"] == "submitted"


def test_submit_order_validation(broker_mocks):
    resp = client.post("/execution/orders", json={"symbol": "AAPL", "entry_price": -5})
    assert resp.status_code == 422  # pydantic validation


# ─── list orders / open-orders filter ────────────────────────────────────────

def _mock_orders_query(mocker, rows=()):
    mock_conn = MagicMock()
    mock_conn.__enter__ = MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = MagicMock(return_value=False)
    mock_conn.execute.return_value.fetchall.return_value = rows
    mocker.patch("app.api.execution.sync_engine.connect", return_value=mock_conn)
    return mock_conn


def test_list_orders_no_filter(mocker):
    mock_conn = _mock_orders_query(mocker)
    resp = client.get("/execution/orders")
    assert resp.status_code == 200
    assert resp.json() == {"count": 0, "orders": []}
    sql, params = mock_conn.execute.call_args[0]
    assert "status != ALL" not in str(sql)
    assert "final_statuses" not in params


def test_list_orders_open_filter_excludes_final_statuses(mocker):
    from execution.broker import FINAL_ORDER_STATUSES
    mock_conn = _mock_orders_query(mocker)
    resp = client.get("/execution/orders?open=true")
    assert resp.status_code == 200
    sql, params = mock_conn.execute.call_args[0]
    assert "status != ALL" in str(sql)
    assert set(params["final_statuses"]) == FINAL_ORDER_STATUSES


# ─── cancel order ─────────────────────────────────────────────────────────────

def _begin_mock():
    conn = MagicMock()
    conn.__enter__ = MagicMock(return_value=conn)
    conn.__exit__ = MagicMock(return_value=False)
    return conn


def _cancel(broker_mocks, mocker, get_order):
    """DELETE one order; returns (response, values written, follow-up sync mock)."""
    broker, _ = broker_mocks
    broker.get_order.configure_mock(**get_order)
    begin_conn = _begin_mock()
    mocker.patch("app.api.execution.sync_engine.begin", return_value=begin_conn)
    follow_up = mocker.patch("app.api.execution._schedule_immediate_sync")
    resp = client.delete("/execution/orders/ord-1")
    broker.cancel_order.assert_called_once_with("ord-1")
    begin_conn.execute.assert_called_once()
    return resp, begin_conn.execute.call_args[0][1], follow_up


def test_cancel_order_success(broker_mocks, mocker):
    resp, written, follow_up = _cancel(broker_mocks, mocker, {"return_value": {
        "status": "canceled", "filled_qty": 0.0, "filled_avg_price": None}})
    assert resp.status_code == 200
    assert resp.json() == {"broker_order_id": "ord-1", "status": "canceled"}
    assert written["oid"] == "ord-1" and written["status"] == "canceled"
    follow_up.assert_not_called()


@pytest.mark.parametrize("broker_status", ["new", "pending_cancel", "partially_filled"])
def test_cancel_stays_pending_until_the_broker_confirms_it(broker_mocks, mocker, broker_status):
    """External audit EX-8: 'canceled' is final, so writing it early stopped
    the poll that would have seen a fill during the cancellation."""
    resp, written, follow_up = _cancel(broker_mocks, mocker, {"return_value": {
        "status": broker_status, "filled_qty": 3.0, "filled_avg_price": 100.0}})
    assert resp.json()["status"] == "pending_cancel"
    assert written["status"] == "pending_cancel" and written["filled_qty"] == 3.0
    follow_up.assert_called_once_with("ord-1")


def test_cancel_accepted_but_status_unreadable_is_pending(broker_mocks, mocker):
    import requests
    resp, written, follow_up = _cancel(
        broker_mocks, mocker, {"side_effect": requests.ConnectionError("down")})
    assert resp.status_code == 200
    assert resp.json()["status"] == "pending_cancel"
    assert written == {"oid": "ord-1"}  # an earlier partial fill is not overwritten
    follow_up.assert_called_once_with("ord-1")


def test_cancel_order_already_filled_reconciles_instead_of_erroring(broker_mocks, mocker):
    """A market order can fill within a second or two, but sync_order_status
    only polls every 2 minutes (worker.py beat schedule) — so the local
    audit row can still say "open" well after the broker considers the
    order done. Alpaca then refuses the cancel with code 42210000 ("order
    is already in \"filled\" state"). That must not surface as a raw
    broker error: the app treats it as "nothing to cancel", pulls the real
    status, and reconciles the local row."""
    from alpaca.common.exceptions import APIError
    broker, _ = broker_mocks
    broker.cancel_order.side_effect = APIError('{"code":42210000,"message":"order is already in \\"filled\\" state"}')
    broker.get_order.return_value = {
        "broker_order_id": "ord-1", "status": "filled", "filled_qty": 5.0,
        "filled_avg_price": 106.01,
    }
    begin_conn = _begin_mock()
    mocker.patch("app.api.execution.sync_engine.begin", return_value=begin_conn)

    resp = client.delete("/execution/orders/ord-1")

    assert resp.status_code == 200
    assert resp.json()["status"] == "filled"
    broker.get_order.assert_called_once_with("ord-1")
    begin_conn.execute.assert_called_once()
    assert begin_conn.execute.call_args[0][1]["status"] == "filled"


def test_cancel_order_other_broker_error_still_maps_to_502(broker_mocks, mocker):
    from alpaca.common.exceptions import APIError
    broker, _ = broker_mocks
    broker.cancel_order.side_effect = APIError('{"code":40410000,"message":"order not found"}')
    resp = client.delete("/execution/orders/ord-missing")
    assert resp.status_code == 502
    broker.get_order.assert_not_called()


# ─── sell-to-close orders ─────────────────────────────────────────────────────

def test_submit_sell_order_market_success(broker_mocks, mocker):
    mocker.patch("app.api.execution.execute_sell_signal", return_value={
        "status": "submitted",
        "order": {"broker_order_id": "ord-sell-1", "symbol": "AAPL", "qty": 5.0, "status": "accepted"}})
    resp = client.post("/execution/orders/sell", json={"symbol": "AAPL", "qty": 5})
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "submitted"
    assert body["order"]["symbol"] == "AAPL"


def test_submit_sell_order_limit_requires_limit_price(broker_mocks):
    resp = client.post("/execution/orders/sell", json={
        "symbol": "AAPL", "qty": 5, "order_type": "limit"})
    assert resp.status_code == 422


def test_submit_sell_order_limit_success(broker_mocks, mocker):
    execute = mocker.patch("app.api.execution.execute_sell_signal", return_value={
        "status": "submitted",
        "order": {"broker_order_id": "ord-sell-2", "symbol": "AAPL", "qty": 5.0, "status": "accepted"}})
    resp = client.post("/execution/orders/sell", json={
        "symbol": "AAPL", "qty": 5, "order_type": "limit", "limit_price": 220.0})
    assert resp.status_code == 200
    execute.assert_called_once()
    assert execute.call_args.args[0]["limit_price"] == 220.0


def test_submit_sell_order_broker_error_maps_to_502(broker_mocks, mocker):
    # broker_mocks' default position covers 10 AAPL shares, so this qty clears
    # the app's own held-qty check and actually reaches the broker call.
    # The real executor runs here, so keep it off the real DB (an `orders` row
    # per run showed up in the dev Recent Orders table) and off real alerting.
    from alpaca.common.exceptions import APIError
    mocker.patch("execution.executor._persist_submission_intent",
                 return_value=MagicMock(id=7, client_order_id="exec-test", broker_order_id=None))
    mocker.patch("execution.executor._mark_submission")
    mocker.patch("execution.executor.send_alert")
    broker, _ = broker_mocks
    broker.submit_market.side_effect = APIError("market closed")
    resp = client.post("/execution/orders/sell", json={"symbol": "AAPL", "qty": 5})
    assert resp.status_code == 502


def test_submit_sell_order_validation(broker_mocks):
    resp = client.post("/execution/orders/sell", json={"symbol": "AAPL", "qty": -5})
    assert resp.status_code == 422  # pydantic validation


def test_submit_sell_order_rejects_oversell(broker_mocks):
    """The broker won't reject an oversell on its own (Alpaca paper accounts are
    margin-enabled), so the app must refuse it before ever calling the broker."""
    resp = client.post("/execution/orders/sell", json={"symbol": "AAPL", "qty": 999})
    assert resp.status_code == 422
    assert "AAPL" in resp.json()["detail"]["reason"]


def test_submit_sell_order_rejects_symbol_not_held(broker_mocks):
    resp = client.post("/execution/orders/sell", json={"symbol": "MSFT", "qty": 1})
    assert resp.status_code == 422
    assert "MSFT" in resp.json()["detail"]["reason"]


def test_risk_snapshot_without_broker(mocker):
    mocker.patch("app.api.execution.broker_enabled", return_value=False)
    redis = MagicMock()
    redis.get.return_value = None
    mocker.patch("execution.circuit_breaker.redis_client", redis)
    resp = client.get("/execution/risk")
    assert resp.status_code == 200
    body = resp.json()
    assert body["halted"] is None
    assert body["limits"]["daily_loss_pct"] == 3.0
    assert body["account"] is None


def test_halt_and_clear_roundtrip(broker_mocks, mocker):
    store = {}
    redis = MagicMock()
    redis.set.side_effect = lambda k, v: store.__setitem__(k, v)
    redis.get.side_effect = lambda k: store.get(k)
    redis.delete.side_effect = lambda k: store.pop(k, None)
    mocker.patch("execution.circuit_breaker.redis_client", redis)
    mocker.patch("execution.circuit_breaker.send_alert")
    resp = client.post("/execution/halt")
    assert resp.status_code == 200
    assert "manual halt" in resp.json()["halted"]
    resp = client.delete("/execution/halt", params={"reason": "checked positions"})
    assert resp.json()["halted"] is None


def test_reset_peak_endpoint_clears_state(broker_mocks, mocker):
    broker, _ = broker_mocks
    broker.get_account.return_value = {"account_id": "acct-1", "equity": 1.0}
    delete_spy = mocker.patch("execution.circuit_breaker.redis_client")
    resp = client.post("/execution/reset-peak")
    assert resp.status_code == 200
    assert resp.json() == {"peak_reset": True}
    assert "acct-1" in str(delete_spy.delete.call_args_list)


def test_close_position_success(broker_mocks, mocker):
    record = mocker.patch("execution.executor.record_close_orders")
    mocker.patch("execution.executor._lock_symbol_sells")
    mocker.patch("execution.executor.live_exits", return_value=[])
    broker, _ = broker_mocks
    broker.close_position.return_value = {
        "broker_order_id": "ord-9", "symbol": "AAPL", "side": "sell",
        "qty": 10.0, "status": "accepted"}
    resp = client.delete("/execution/positions/AAPL")
    assert resp.status_code == 200
    assert resp.json()["symbol"] == "AAPL"
    broker.close_position.assert_called_once_with("AAPL")
    record.assert_called_once()  # the close order lands in the local audit trail


def test_close_position_unconfirmed_leg_cancel_maps_to_409(broker_mocks, mocker):
    from execution.protection import ExitsNotReleased
    mocker.patch("app.api.execution.execute_close_position",
                 side_effect=ExitsNotReleased("nothing was sold"))
    resp = client.delete("/execution/positions/AAPL")
    assert resp.status_code == 409


def test_close_position_broker_error_maps_to_502(broker_mocks, mocker):
    mocker.patch("execution.executor._lock_symbol_sells")
    mocker.patch("execution.executor.live_exits", return_value=[])
    from alpaca.common.exceptions import APIError
    broker, _ = broker_mocks
    broker.close_position.side_effect = APIError("no position to close")
    resp = client.delete("/execution/positions/AAPL")
    assert resp.status_code == 502


def test_close_all_requires_confirmation(broker_mocks):
    resp = client.post("/execution/close-all", json={"confirm": False})
    assert resp.status_code == 400


def test_close_all_with_confirmation(broker_mocks, mocker):
    broker, _ = broker_mocks
    broker.close_all_positions.return_value = [{"broker_order_id": f"c{i}"} for i in range(3)]
    record = mocker.patch("app.api.execution.record_close_orders")
    store = {}
    redis = MagicMock()
    redis.set.side_effect = lambda k, v: store.__setitem__(k, v)
    redis.get.side_effect = lambda k: store.get(k)
    mocker.patch("execution.circuit_breaker.redis_client", redis)
    mocker.patch("execution.circuit_breaker.send_alert")
    resp = client.post("/execution/close-all", json={"confirm": True})
    assert resp.status_code == 200
    assert resp.json()["closed_positions"] == 3
    assert len(record.call_args.args[1]) == 3
    assert resp.json()["halted"] is not None  # close-all pauses automation


def test_close_all_reports_positions_the_broker_did_not_close(broker_mocks, mocker):
    broker, _ = broker_mocks
    broker.close_all_positions.return_value = [{"broker_order_id": "c1", "symbol": "AAPL"}]
    broker.get_positions.return_value = [{"symbol": "AAPL"}, {"symbol": "MSFT"}]
    mocker.patch("app.api.execution.record_close_orders")
    mocker.patch("execution.circuit_breaker.redis_client", MagicMock())
    alert = mocker.patch("execution.circuit_breaker.send_alert")
    resp = client.post("/execution/close-all", json={"confirm": True})
    assert resp.status_code == 200 and resp.json()["not_closed"] == ["MSFT"]
    assert any("MSFT" in c.args[0] for c in alert.call_args_list)


def test_close_all_halts_before_closing(broker_mocks, mocker):
    broker, _ = broker_mocks
    calls = []
    mocker.patch("app.api.execution.circuit_breaker.halt",
                 side_effect=lambda *a, **kw: calls.append("halt"))
    mocker.patch("app.api.execution.circuit_breaker.is_halted", return_value="close-all")
    mocker.patch("app.api.execution.record_close_orders")
    broker.close_all_positions.side_effect = lambda: calls.append("close") or []
    assert client.post("/execution/close-all", json={"confirm": True}).status_code == 200
    assert calls == ["halt", "close"]


def test_failed_close_all_stays_halted(broker_mocks, mocker):
    """External audit EX-9: positions may still be open, so automation must stop."""
    import requests
    broker, _ = broker_mocks
    broker.close_all_positions.side_effect = requests.ConnectionError("down")
    store = {}
    redis = MagicMock()
    redis.set.side_effect = lambda k, v: store.__setitem__(k, v)
    redis.get.side_effect = lambda k: store.get(k)
    mocker.patch("execution.circuit_breaker.redis_client", redis)
    mocker.patch("execution.circuit_breaker.send_alert")
    from execution import circuit_breaker
    assert client.post("/execution/close-all", json={"confirm": True}).status_code == 502
    assert "close-all" in (circuit_breaker.is_halted() or "")


def test_paper_validation_endpoint(broker_mocks):
    resp = client.post("/execution/paper-validation", json={
        "paper_metrics": {"total_return_pct": 10.0, "sharpe_ratio": 1.9},
        "backtest_metrics": {"total_return_pct": 11.0, "sharpe_ratio": 2.0},
        "paper_days": 70})
    assert resp.status_code == 200
    assert resp.json()["ready_for_live"] is True


# ─── task registration ───────────────────────────────────────────────────────

def test_execution_tasks_registered():
    from app.worker import celery_app
    task_names = list(celery_app.tasks.keys())
    for task in ["sync_order_status", "refresh_earnings_calendar",
                 "daily_circuit_reset", "execute_ai_setups"]:
        assert any(task in t for t in task_names), f"{task} not registered"


def test_execution_beat_entries():
    from app.worker import celery_app
    beat = celery_app.conf.beat_schedule
    for entry in ["sync-order-status", "refresh-earnings-calendar",
                  "daily-circuit-reset", "execute-ai-setups"]:
        assert entry in beat


def test_execute_ai_setups_requires_opt_in(mocker):
    from app.core.config import settings
    from app.tasks import auto_trade_tasks
    mocker.patch.object(settings, "AUTO_EXECUTE_AI_SETUPS", False)
    spy = mocker.patch("execution.broker.broker_enabled")
    auto_trade_tasks.execute_ai_setups.run()
    spy.assert_not_called()  # exits before touching the broker


def test_execute_ai_setups_refuses_live_mode(mocker):
    from app.core.config import settings
    from app.tasks import auto_trade_tasks
    mocker.patch.object(settings, "AUTO_EXECUTE_AI_SETUPS", True)
    mocker.patch.object(settings, "ALPACA_API_KEY", "k")
    mocker.patch.object(settings, "ALPACA_SECRET_KEY", "s")
    mocker.patch.object(settings, "ALPACA_PAPER", False)
    broker_cls = mocker.patch("execution.broker.AlpacaBroker")
    auto_trade_tasks.execute_ai_setups.run()
    broker_cls.assert_not_called()


def test_execute_ai_setups_skips_already_executed_setup_id(mocker):
    from app.tasks import auto_trade_tasks
    mocker.patch("execution.circuit_breaker.auto_execute_ai_setups_enabled", return_value=True)
    mocker.patch("app.core.system_settings.get_effective_bool", return_value=True)
    mocker.patch("execution.broker.broker_enabled", return_value=True)

    broker = mocker.MagicMock()
    broker.get_positions.return_value = []
    mocker.patch("execution.broker.AlpacaBroker", return_value=broker)
    mocker.patch("app.tasks.auto_trade_tasks._last_daily_close", return_value=100.0)

    setups = {"setups": [{"symbol": "AAPL",
                          "setup": {"direction": "long", "confidence": "High",
                                    "entry_high": 100.0, "stop_loss": 95.0,
                                    "target_primary": 120.0}}]}
    redis_mock = mocker.MagicMock()
    redis_mock.get.return_value = json.dumps(setups)
    redis_mock.set.return_value = False  # SETNX reports the key already exists
    mocker.patch("app.core.redis_client.redis_client", redis_mock)

    execute_signal = mocker.patch("execution.executor.execute_signal")
    auto_trade_tasks.execute_ai_setups.run()
    execute_signal.assert_not_called()


def test_execute_ai_setups_skips_symbol_already_held(mocker):
    from app.tasks import auto_trade_tasks
    mocker.patch("execution.circuit_breaker.auto_execute_ai_setups_enabled", return_value=True)
    mocker.patch("app.core.system_settings.get_effective_bool", return_value=True)
    mocker.patch("execution.broker.broker_enabled", return_value=True)

    broker = mocker.MagicMock()
    broker.get_positions.return_value = [{"symbol": "AAPL"}]
    mocker.patch("execution.broker.AlpacaBroker", return_value=broker)
    mocker.patch("app.tasks.auto_trade_tasks._last_daily_close", return_value=100.0)

    setups = {"setups": [{"symbol": "AAPL",
                          "setup": {"direction": "long", "confidence": "High",
                                    "entry_high": 100.0, "stop_loss": 95.0,
                                    "target_primary": 120.0}}]}
    redis_mock = mocker.MagicMock()
    redis_mock.get.return_value = json.dumps(setups)
    redis_mock.set.return_value = True  # SETNX succeeds — not a dup setup_id
    mocker.patch("app.core.redis_client.redis_client", redis_mock)

    execute_signal = mocker.patch("execution.executor.execute_signal")
    auto_trade_tasks.execute_ai_setups.run()
    execute_signal.assert_not_called()


def test_daily_circuit_reset_passes_broker_for_flattening(mocker):
    from app.tasks import execution_tasks
    mocker.patch("execution.broker.broker_enabled", return_value=True)
    broker = MagicMock()
    broker.get_account.return_value = {"equity": 100_000.0}
    mocker.patch("execution.broker.AlpacaBroker", return_value=broker)
    check_drawdown = mocker.patch("execution.circuit_breaker.check_drawdown")
    execution_tasks.daily_circuit_reset.run()
    check_drawdown.assert_called_once_with({"equity": 100_000.0}, broker=broker)


def test_sync_order_status_skips_when_market_closed(mocker):
    from app.tasks import execution_tasks
    mocker.patch("execution.broker.broker_enabled", return_value=True)
    broker = mocker.MagicMock()
    broker.get_clock.return_value = {"is_open": False}
    mocker.patch("execution.broker.AlpacaBroker", return_value=broker)
    db_connect = mocker.patch("app.core.database.sync_engine.connect")
    execution_tasks.sync_order_status.run()
    db_connect.assert_not_called()


def test_final_statuses_constant_matches_sync_query_filter():
    """done_for_day must be excluded from the re-poll query, or orders in
    that terminal state get polled forever (security audit 2026-07-17 L3)."""
    import inspect

    from app.tasks import execution_tasks
    from execution.broker import FINAL_ORDER_STATUSES
    source = inspect.getsource(execution_tasks._sync_orders)
    assert "done_for_day" in FINAL_ORDER_STATUSES
    assert "FINAL_ORDER_STATUSES" in source


def test_alpaca_api_error_detail_omits_provider_response_text():
    from alpaca.common.exceptions import APIError

    from app.api.execution import _call

    def _boom():
        raise APIError('{"message": "secret url https://paper-api.alpaca.markets/v2/account acct 123"}')

    with pytest.raises(HTTPException) as info:
        _call(_boom)
    assert info.value.status_code == 502
    assert "secret" not in info.value.detail and "alpaca.markets" not in info.value.detail


def test_submit_order_rejects_limit_without_limit_price(broker_mocks):
    resp = client.post("/execution/orders", json={
        "symbol": "AAPL", "entry_price": 100.0, "order_type": "limit"})
    assert resp.status_code == 422
    broker, _ = broker_mocks
    broker.submit_bracket.assert_not_called()


def test_submit_order_rejects_market_with_limit_price(broker_mocks):
    resp = client.post("/execution/orders", json={
        "symbol": "AAPL", "entry_price": 100.0, "limit_price": 99.0})
    assert resp.status_code == 422


@pytest.mark.parametrize("setup, last_close, ok", [
    ({"stop_loss": 95.0, "target_primary": 120.0}, 100.0, True),
    ({"stop_loss": 105.0, "target_primary": 120.0}, 100.0, False),   # stop above entry
    ({"stop_loss": 95.0, "target_primary": 99.0}, 100.0, False),     # target below entry
    ({"stop_loss": None, "target_primary": 120.0}, 100.0, False),    # missing stop
    ({"stop_loss": 95.0, "target_primary": 120.0}, 90.0, False),     # entry 11% above close
    ({"stop_loss": 95.0, "target_primary": 120.0}, None, False),     # no close to check against
    ({"stop_loss": 95.0, "target_primary": 107.5}, 100.0, True),     # exactly 1.5:1
    ({"stop_loss": 95.0, "target_primary": 107.0}, 100.0, False),    # 1.4:1
    ({"stop_loss": 95.0, "target_primary": 107.0, "risk_reward": 3.0}, 100.0, False),  # claimed ratio is ignored
])
def test_ai_setup_rejection(mocker, setup, last_close, ok):
    from app.tasks import auto_trade_tasks
    mocker.patch("app.tasks.auto_trade_tasks._last_daily_close", return_value=last_close)
    assert (auto_trade_tasks._ai_setup_rejection("AAPL", setup, 100.0) is None) is ok


def test_execute_ai_setups_skips_setup_with_inverted_stop(mocker):
    from app.tasks import auto_trade_tasks
    mocker.patch("execution.circuit_breaker.auto_execute_ai_setups_enabled", return_value=True)
    mocker.patch("app.core.system_settings.get_effective_bool", return_value=True)
    mocker.patch("execution.broker.broker_enabled", return_value=True)
    broker = mocker.MagicMock()
    broker.get_positions.return_value = []
    mocker.patch("execution.broker.AlpacaBroker", return_value=broker)
    mocker.patch("app.tasks.auto_trade_tasks._last_daily_close", return_value=100.0)

    setups = {"setups": [{"symbol": "AAPL",
                          "setup": {"direction": "long", "confidence": "High",
                                    "entry_high": 100.0, "stop_loss": 101.0,
                                    "target_primary": 120.0}}]}
    redis_mock = mocker.MagicMock()
    redis_mock.get.return_value = json.dumps(setups)
    redis_mock.set.return_value = True
    mocker.patch("app.core.redis_client.redis_client", redis_mock)

    execute_signal = mocker.patch("execution.executor.execute_signal")
    auto_trade_tasks.execute_ai_setups.run()
    execute_signal.assert_not_called()


@pytest.mark.parametrize("direction, bought", [
    ("long", True), ("neutral", False), ("short", False), (None, False)])
def test_execute_ai_setups_buys_only_long_setups(mocker, direction, bought):
    from app.tasks import auto_trade_tasks
    mocker.patch("execution.circuit_breaker.auto_execute_ai_setups_enabled", return_value=True)
    mocker.patch("app.core.system_settings.get_effective_bool", return_value=True)
    mocker.patch("execution.broker.broker_enabled", return_value=True)
    broker = mocker.MagicMock()
    broker.get_positions.return_value = []
    mocker.patch("execution.broker.AlpacaBroker", return_value=broker)
    mocker.patch("app.tasks.auto_trade_tasks._last_daily_close", return_value=100.0)

    setups = {"setups": [{"symbol": "AAPL",
                          "setup": {"direction": direction, "confidence": "High",
                                    "entry_high": 100.0, "stop_loss": 95.0,
                                    "target_primary": 120.0}}]}
    redis_mock = mocker.MagicMock()
    redis_mock.get.return_value = json.dumps(setups)
    redis_mock.set.return_value = True
    mocker.patch("app.core.redis_client.redis_client", redis_mock)

    execute_signal = mocker.patch("execution.executor.execute_signal",
                                  return_value={"status": "submitted"})
    auto_trade_tasks.execute_ai_setups.run()
    assert execute_signal.called is bought
