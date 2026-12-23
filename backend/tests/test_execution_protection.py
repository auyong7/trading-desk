"""Stops must outlive the entry day and never block an exit. Runs the real
executor and tasks against SQLite and a broker fake that, like Alpaca, reserves
shares for working sell orders."""
import itertools
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from alpaca.common.exceptions import APIError
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.models.order import Order


def _rejection(message="insufficient qty available for order"):
    http_error = SimpleNamespace(response=SimpleNamespace(status_code=403), request=None)
    return APIError(f'{{"code": 40310000, "message": "{message}"}}', http_error)


class FakeBroker:
    paper = True

    def __init__(self, held):
        self.held, self.orders, self._ids = held, {}, itertools.count(1)
        self.fail_sell = self.stuck_cancel = False
        self.on_cancel = None

    def _order(self, qty, order_type, order_class="", group=None, **kw):
        oid = f"o{next(self._ids)}"
        self.orders[oid] = {
            "broker_order_id": oid, "client_order_id": None, "symbol": "AAPL", "side": "sell",
            "qty": float(qty), "filled_qty": 0.0, "remaining_qty": float(qty),
            "partial_fill": False, "order_type": order_type, "order_class": order_class,
            "limit_price": None, "stop_price": None, "filled_avg_price": None,
            "filled_at": None, "submitted_at": None, "status": "new", "group": group or oid, **kw}
        return self.orders[oid]

    def pair(self, qty, order_class="bracket", group="parent", stop=90.0, target=120.0):
        tp = self._order(qty, "limit", order_class, group, limit_price=target)
        self._order(qty, "stop", order_class, group if group else tp["group"],
                    stop_price=stop, status="held")
        return tp

    def live(self):
        return [o for o in self.orders.values() if o["status"] in ("new", "held")]

    def reserved(self):
        return sum({o["group"]: o["qty"] for o in self.live()}.values())

    def get_positions(self):
        return [{"symbol": "AAPL", "qty": self.held}] if self.held else []

    def get_order_legs(self, parent_id):
        return [dict(o) for o in self.orders.values() if o["group"] == parent_id]

    def list_open_orders(self):
        return [dict(o) for o in self.live()]

    def cancel_order(self, oid):
        if self.stuck_cancel:
            return
        if self.on_cancel:
            self.on_cancel()
        if self.orders[oid]["status"] not in ("new", "held"):
            raise _rejection("order is already canceled")
        for o in self.orders.values():
            if o["group"] == self.orders[oid]["group"]:
                o["status"] = "canceled"

    def submit_market(self, symbol, qty, side, client_order_id=None):
        if self.fail_sell or qty > self.held - self.reserved():
            raise _rejection()
        return self._order(qty, "market")

    def close_position(self, symbol):
        return self.submit_market(symbol, self.held, "sell")

    def submit_oco(self, symbol, qty, take_profit, stop_loss, client_order_id=None):
        if qty > self.held - self.reserved():
            raise _rejection()
        return self.pair(qty, "oco", None, stop_loss, take_profit)


@pytest.fixture
def session(mocker):
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})
    event.listen(engine, "connect", lambda c, _: c.create_function(
        "now", 0, lambda: datetime.now(timezone.utc).isoformat()))
    Order.__table__.create(engine)
    mocker.patch("execution.executor._lock_symbol_sells")
    mocker.patch("execution.executor._schedule_immediate_sync")
    mocker.patch("execution.protection.RELEASE_TIMEOUT_SECONDS", 0.02)
    mocker.patch("execution.protection.RELEASE_POLL_SECONDS", 0.001)
    with Session(engine) as s:
        s.add(Order(broker_order_id="parent", symbol="AAPL", side="buy", qty=10, filled_qty=10,
                    order_type="market", order_class="bracket", status="filled", paper=True))
        s.commit()
        yield s


@pytest.fixture
def broker():
    b = FakeBroker(held=10.0)
    b.pair(10)
    return b


@pytest.fixture
def alert(mocker):
    mocker.patch("execution.executor.send_alert")
    return mocker.patch("execution.protection.send_alert")


def _sell(session, broker, qty, **kw):
    from execution.executor import execute_sell_signal
    return execute_sell_signal({"symbol": "AAPL", "qty": qty, **kw}, session, broker)


def _live_stops(broker):
    return [(o["qty"], o["stop_price"]) for o in broker.live() if o["order_type"] == "stop"]


def test_full_market_sell_releases_the_stop_first(session, broker, alert):
    assert _sell(session, broker, 10)["status"] == "submitted"
    assert [o["order_type"] for o in broker.live()] == ["market"]
    alert.assert_not_called()


def test_partial_sell_protects_the_remainder_at_the_same_levels(session, broker, alert):
    assert _sell(session, broker, 4)["status"] == "submitted"
    assert _live_stops(broker) == [(6.0, 90.0)]
    oco = session.query(Order).filter(Order.order_class == "oco").one()
    assert (float(oco.qty), oco.side, oco.strategy) == (6.0, "sell", "protection")


def test_remainder_can_be_sold_later(session, broker, alert):
    _sell(session, broker, 4)
    for o in broker.live():
        if o["order_type"] == "market":
            o["status"] = "filled"
    session.query(Order).filter(Order.order_type == "market", Order.side == "sell").update(
        {"status": "filled", "filled_qty": 4})
    session.commit()
    broker.held = 6.0
    assert _sell(session, broker, 6)["status"] == "submitted"
    assert _live_stops(broker) == []


def test_sell_of_unprotected_shares_leaves_the_stop_alone(session, broker, alert):
    broker.held = 15.0
    assert _sell(session, broker, 5)["status"] == "submitted"
    assert _live_stops(broker) == [(10.0, 90.0)]
    assert session.query(Order).filter(Order.order_class == "oco").count() == 0


def test_rejected_sell_puts_protection_back(session, broker, alert):
    broker.fail_sell = True
    with pytest.raises(APIError):
        _sell(session, broker, 10)
    assert _live_stops(broker) == [(10.0, 90.0)]


def test_oversell_is_rejected_without_touching_the_stop(session, broker, alert):
    assert _sell(session, broker, 11)["status"] == "rejected"
    assert _live_stops(broker) == [(10.0, 90.0)]


def test_limit_sell_of_protected_shares_is_rejected(session, broker, alert):
    result = _sell(session, broker, 10, order_type="limit", limit_price=130)
    assert result["status"] == "rejected" and "stop-loss" in result["reason"]
    assert _live_stops(broker) == [(10.0, 90.0)]


def test_unconfirmed_cancel_sells_nothing(session, broker, alert):
    broker.stuck_cancel = True
    assert _sell(session, broker, 10)["status"] == "rejected"
    assert session.query(Order).count() == 1  # no sell intent was written


def test_stop_filling_during_the_cancel_does_not_oversell(session, broker, alert):
    def fill():
        for o in broker.orders.values():
            o["status"] = "filled" if o["order_type"] == "stop" else "canceled"
        broker.held = 0
    broker.on_cancel = fill
    result = _sell(session, broker, 10)
    assert result["status"] == "rejected" and "filled first" in result["reason"]
    assert broker.live() == []


def test_failed_rearm_alerts_and_keeps_the_sell_result(session, broker, alert):
    broker.submit_oco = MagicMock(side_effect=_rejection())
    assert _sell(session, broker, 4)["status"] == "submitted"
    assert alert.call_args.kwargs["level"] == "critical"


def test_close_position_releases_the_stop(session, broker, alert):
    from execution.executor import close_position
    assert close_position("AAPL", session, broker)["order_type"] == "market"
    assert _live_stops(broker) == []


def test_close_position_failure_puts_protection_back(session, broker, alert):
    from execution.executor import close_position
    broker.fail_sell = True
    with pytest.raises(APIError):
        close_position("AAPL", session, broker)
    assert _live_stops(broker) == [(10.0, 90.0)]


def test_done_for_day_stop_is_still_live():
    """A GTC leg reads done_for_day after the close but works again next session."""
    from execution.protection import is_live
    assert is_live({"status": "done_for_day"})
    assert not is_live({"status": "canceled"})


# ─── periodic checks ─────────────────────────────────────────────────────────

def _coverage_alerts(mocker, positions, open_orders, legs=()):
    from app.tasks import execution_tasks
    redis = mocker.patch("app.core.redis_client.redis_client")
    redis.set.return_value = True
    send = mocker.patch("app.core.alerting.send_alert")
    broker = MagicMock()
    broker.list_open_orders.return_value = open_orders
    broker.get_positions.return_value = positions
    execution_tasks._alert_unprotected_positions(broker, positions, list(legs))
    return [c.args[0] for c in send.call_args_list]


def test_position_without_a_stop_is_a_critical_alert(mocker):
    take_profit_only = [{"broker_order_id": "t", "symbol": "AAPL", "side": "sell",
                         "order_type": "limit", "remaining_qty": 10.0, "status": "new"}]
    alerts = _coverage_alerts(mocker, [{"symbol": "AAPL", "qty": 10.0}], take_profit_only)
    assert len(alerts) == 1 and "10 of 10" in alerts[0]


def test_stop_seen_twice_is_counted_once(mocker):
    stop = {"broker_order_id": "s", "symbol": "AAPL", "side": "sell", "order_type": "stop",
            "remaining_qty": 5.0, "status": "held"}
    assert _coverage_alerts(mocker, [{"symbol": "AAPL", "qty": 5.0}], [stop], [stop]) == []
    alerts = _coverage_alerts(mocker, [{"symbol": "AAPL", "qty": 10.0}], [stop], [stop])
    assert "5 of 10" in alerts[0]


@pytest.mark.parametrize("minutes_to_close,near_close", [(60, False), (4, True)])
def test_unfilled_entries_are_canceled_near_the_close(mocker, minutes_to_close, near_close):
    from app.tasks import execution_tasks
    conn = MagicMock()
    conn.__enter__.return_value = conn
    conn.execute.return_value.fetchall.return_value = [("ord-1", "AAPL", "new", 0)]
    mocker.patch("app.core.database.sync_engine.connect", return_value=conn)
    mocker.patch("app.core.alerting.send_alert")
    reconcile = mocker.patch.object(execution_tasks, "_reconcile_order")
    broker = MagicMock()
    execution_tasks._cancel_unfilled_entries(
        broker, {"next_close": datetime.now(timezone.utc) + timedelta(minutes=minutes_to_close)})
    params = conn.execute.call_args.args[1]
    assert params["near_close"] is near_close
    assert params["previous_close"] < datetime.now(timezone.utc)
    broker.cancel_order.assert_called_once_with("ord-1")
    reconcile.assert_called_once()


def test_split_day_cancels_unadjusted_exits(mocker, session, broker, alert):
    from app.tasks import execution_tasks
    conn = MagicMock()
    conn.__enter__.return_value = conn
    conn.execute.return_value.scalars.return_value.all.return_value = ["AAPL"]
    engine = MagicMock(wraps=session.get_bind())
    engine.connect.return_value = conn
    mocker.patch("app.core.database.sync_engine", engine)
    mocker.patch("sqlalchemy.orm.Session", side_effect=lambda _e: Session(session.get_bind()))
    send = mocker.patch("app.core.alerting.send_alert")
    execution_tasks._cancel_exits_before_split(broker, ["AAPL"])
    assert broker.live() == []
    assert "splits today" in send.call_args.args[0] and "were canceled" in send.call_args.args[0]


def test_startup_reconcile_does_not_adopt_known_bracket_legs(mocker, broker):
    """An adopted leg would count as an outstanding sell and block every exit."""
    from execution import reconcile
    conn = MagicMock()
    conn.__enter__.return_value = conn
    conn.execute.return_value.fetchall.side_effect = [[], [("parent",)]]
    mocker.patch.object(reconcile.sync_engine, "connect", return_value=conn)
    mocker.patch.object(reconcile.sync_engine, "begin")
    send = mocker.patch.object(reconcile, "send_alert")
    assert reconcile.reconcile_open_orders(broker) == 0
    send.assert_not_called()


def test_periodic_queries_pick_the_right_orders(db_ok, mocker):
    """The selections live in SQL, so run them on PostgreSQL (scratch DB)."""
    from sqlalchemy import text

    from app.core.database import sync_engine
    from app.tasks import execution_tasks
    from execution.protection import live_exits
    mocker.patch("app.core.alerting.send_alert")
    mocker.patch.object(execution_tasks, "_reconcile_order")
    rows = [("prot-old", "bracket", "buy", "new", 10), ("prot-new", "bracket", "buy", "new", 0),
            ("prot-dfd", "bracket", "buy", "done_for_day", 10),
            ("prot-plain", None, "buy", "new", 10), ("prot-oco", "oco", "sell", "new", 10),
            ("prot-filled", "bracket", "buy", "filled", 10)]
    broker = MagicMock(paper=True)
    broker.get_order_legs.return_value = []
    try:
        with sync_engine.begin() as conn:
            for oid, order_class, side, status, age in rows:
                conn.execute(text("""
                    INSERT INTO orders (broker_order_id, symbol, side, qty, order_type, order_class,
                                        status, paper, submitted_at, updated_at)
                    VALUES (:o, 'ZZPROT', :s, 1, 'limit', :c, :st, true,
                            NOW() - make_interval(days => :age), NOW())
                """), {"o": oid, "s": side, "c": order_class, "st": status, "age": age})

        def canceled(minutes_to_close):
            broker.cancel_order.reset_mock()
            execution_tasks._cancel_unfilled_entries(broker, {
                "next_close": datetime.now(timezone.utc) + timedelta(minutes=minutes_to_close)})
            return {c.args[0] for c in broker.cancel_order.call_args_list
                    if c.args[0].startswith("prot-")}

        assert canceled(60) == {"prot-old", "prot-dfd"}
        assert canceled(4) == {"prot-old", "prot-dfd", "prot-new"}
        execution_tasks._record_bracket_exits(broker)
        polled = {c.args[0] for c in broker.get_order_legs.call_args_list}
        assert {o for o in polled if o.startswith("prot-")} == {"prot-oco", "prot-filled"}
        execution_tasks._cancel_exits_before_split(broker, ["ZZPROT"])  # valid SQL, no split
        with Session(sync_engine) as s:
            assert live_exits(s, broker, "ZZPROT") == []
    finally:
        with sync_engine.begin() as conn:
            conn.execute(text("DELETE FROM orders WHERE symbol = 'ZZPROT'"))
