"""Startup reconciliation: backfill any order open at the broker but missing
from the local audit trail (trading-audit 2026-09-05)."""
from unittest.mock import MagicMock


def _conn_mock(fetchall_result=()):
    conn = MagicMock()
    conn.__enter__ = MagicMock(return_value=conn)
    conn.__exit__ = MagicMock(return_value=False)
    conn.execute.return_value.fetchall.return_value = fetchall_result
    return conn


def _open_order(**overrides):
    base = dict(broker_order_id="ord-1", client_order_id="exec-abc", symbol="AAPL",
               side="buy", qty=10.0, filled_qty=0.0, remaining_qty=10.0,
               partial_fill=False, order_type="market", order_class="bracket",
               limit_price=None, stop_price=None, filled_avg_price=None, status="new")
    base.update(overrides)
    return base


def test_reconcile_returns_zero_when_broker_has_no_open_orders():
    from execution.reconcile import reconcile_open_orders
    broker = MagicMock()
    broker.list_open_orders.return_value = []
    assert reconcile_open_orders(broker) == 0


def test_reconcile_returns_zero_when_all_orders_already_known(mocker):
    from execution.reconcile import reconcile_open_orders
    broker = MagicMock()
    broker.list_open_orders.return_value = [_open_order()]
    conn = _conn_mock(fetchall_result=[("ord-1",)])
    mocker.patch("execution.reconcile.sync_engine.connect", return_value=conn)
    assert reconcile_open_orders(broker) == 0


def test_reconcile_backfills_and_alerts_on_orphaned_orders(mocker):
    from execution.reconcile import reconcile_open_orders
    broker = MagicMock()
    broker.paper = True
    broker.list_open_orders.return_value = [_open_order()]
    conn = _conn_mock(fetchall_result=[])  # nothing known locally
    mocker.patch("execution.reconcile.sync_engine.connect", return_value=conn)
    begin_conn = _conn_mock()
    mocker.patch("execution.reconcile.sync_engine.begin", return_value=begin_conn)
    alert = mocker.patch("execution.reconcile.send_alert")
    count = reconcile_open_orders(broker)
    assert count == 1
    assert begin_conn.execute.call_count == 2  # intent-link attempt, then the orphan insert
    alert.assert_called_once()
    assert "AAPL" in alert.call_args.args[0]


def test_reconcile_attaches_open_broker_order_to_ambiguous_intent(mocker):
    """An intent whose submit response was lost is linked by client_order_id
    rather than backfilled as a second, orphan row."""
    from execution.reconcile import reconcile_open_orders
    broker = MagicMock()
    broker.paper = True
    broker.list_open_orders.return_value = [_open_order()]
    mocker.patch("execution.reconcile.sync_engine.connect",
                 return_value=_conn_mock(fetchall_result=[("ord-1",)]))  # known after the link
    begin_conn = _conn_mock()
    mocker.patch("execution.reconcile.sync_engine.begin", return_value=begin_conn)
    alert = mocker.patch("execution.reconcile.send_alert")

    assert reconcile_open_orders(broker) == 0

    begin_conn.execute.assert_called_once()
    params = begin_conn.execute.call_args.args[1]
    assert params["client_order_id"] == "exec-abc" and params["order_class"] == "bracket"
    alert.assert_not_called()


# ─── backfill_filled_orders: broker fills missing locally ───────────────────

def _filled(**overrides):
    from datetime import datetime, timezone
    ts = datetime(2026, 9, 11, 19, 2, tzinfo=timezone.utc)
    return _open_order(**{"broker_order_id": "ord-out", "client_order_id": "dash-1",
                          "symbol": "SNDK", "qty": 1.0, "filled_qty": 1.0,
                          "remaining_qty": 0.0, "order_type": "market", "order_class": "",
                          "filled_avg_price": 1629.87, "status": "filled",
                          "submitted_at": ts, "filled_at": ts, **overrides})


def test_backfill_inserts_fill_placed_outside_the_platform(mocker):
    from execution import reconcile
    broker = MagicMock(paper=True)
    broker.list_filled_orders.return_value = [
        _filled(), _filled(broker_order_id="ord-known", client_order_id="exec-1", symbol="AAPL")]
    mocker.patch("execution.reconcile.sync_engine.connect",
                 return_value=_conn_mock(fetchall_result=[("ord-known", "exec-1")]))
    write_conn = _conn_mock()
    mocker.patch("execution.reconcile.sync_engine.begin", return_value=write_conn)
    alert = mocker.patch("execution.reconcile.send_alert")

    assert reconcile.backfill_filled_orders(broker, after=None) == ["SNDK"]
    assert write_conn.execute.call_count == 1
    params = write_conn.execute.call_args.args[1]
    assert params["broker_order_id"] == "ord-out"
    assert params["filled_at"] == _filled()["filled_at"]
    assert "'broker_backfill'" in str(write_conn.execute.call_args.args[0])
    alert.assert_called_once()


def test_backfill_skips_rows_matched_by_client_order_id(mocker):
    """A durable intent whose broker id was never recorded is still the same order."""
    from execution import reconcile
    broker = MagicMock(paper=True)
    broker.list_filled_orders.return_value = [_filled(client_order_id="exec-intent")]
    mocker.patch("execution.reconcile.sync_engine.connect",
                 return_value=_conn_mock(fetchall_result=[(None, "exec-intent")]))
    begin = mocker.patch("execution.reconcile.sync_engine.begin")
    assert reconcile.backfill_filled_orders(broker, after=None) == []
    begin.assert_not_called()


def test_backfill_noop_without_broker_fills(mocker):
    from execution import reconcile
    broker = MagicMock(paper=True)
    broker.list_filled_orders.return_value = []
    connect = mocker.patch("execution.reconcile.sync_engine.connect")
    assert reconcile.backfill_filled_orders(broker, after=None) == []
    connect.assert_not_called()
