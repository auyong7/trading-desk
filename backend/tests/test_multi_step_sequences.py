"""Sequences rather than single calls (external audit CQ-1): the defects the
audit reproduced came from combinations, such as a halt after a halt, paper then
live, or a partial fill then a sell. Runs the real executor, tasks, breakers and
journal against stateful stand-ins for Alpaca and Redis and the scratch database."""
import itertools
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from alpaca.common.exceptions import APIError
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.database import sync_engine
from app.models.order import Order
from app.tasks import execution_tasks
from execution import circuit_breaker

SYM = "ZZSEQ"
FINAL = ("filled", "canceled")


def _api_error(status, message):
    return APIError(message, SimpleNamespace(
        response=SimpleNamespace(status_code=status), request=None))


class FakeRedis:
    """The commands the trading code uses, with expiry on a clock tests can move."""

    def __init__(self):
        self.data, self.now = {}, 0.0

    def get(self, key):
        value, expires = self.data.get(key, (None, None))
        return None if expires is not None and expires <= self.now else value

    def set(self, key, value, nx=False, ex=None):
        if nx and self.get(key) is not None:
            return None
        self.data[key] = (str(value), self.now + ex if ex else None)
        return True

    def setex(self, key, ttl, value):
        return self.set(key, value, ex=ttl)

    def incr(self, key):
        count = int(self.get(key) or 0) + 1
        self.data[key] = (str(count), self.data[key][1] if count > 1 else None)
        return count

    def expire(self, key, ttl):
        self.data[key] = (self.data[key][0], self.now + ttl)

    def delete(self, key):
        self.data.pop(key, None)


class FakeAlpaca:
    """One brokerage account. Like Alpaca it reserves shares for working sells,
    activates bracket legs only once the entry has filled completely, cancels
    the legs with it, cancels the stop as soon as its target starts to fill, and
    answers 404 for an order of another account."""

    def __init__(self, paper=True):
        self.paper, self.held, self.orders = paper, 0.0, {}
        self.prefix, self.ids = ("p" if paper else "l"), itertools.count(1)
        self.clock = datetime(2026, 6, 1, 15, tzinfo=timezone.utc)
        self.minutes_to_close, self.down = 120, set()  # `down`: methods that time out

    def _up(self, method):
        if method in self.down:
            raise TimeoutError(f"{method} timed out")

    def _add(self, side, qty, order_type, order_class="", parent=None, client_order_id=None,
             status="new", **prices):
        oid = f"zzseq-{self.prefix}{next(self.ids)}"
        self.orders[oid] = {
            "broker_order_id": oid, "client_order_id": client_order_id, "symbol": SYM,
            "side": side, "qty": float(qty), "filled_qty": 0.0, "remaining_qty": float(qty),
            "partial_fill": False, "order_type": order_type, "order_class": order_class,
            "limit_price": None, "stop_price": None, "filled_avg_price": None,
            "filled_at": None, "submitted_at": self.clock, "status": status,
            "parent": parent or oid, **prices}
        return self.orders[oid]

    def _find(self, oid):
        if oid not in self.orders:
            raise _api_error(404, "order not found")
        return self.orders[oid]

    def fill(self, oid, qty, price):
        o = self.orders[oid]
        self.clock += timedelta(minutes=1)
        o["filled_qty"] += qty
        o["remaining_qty"] -= qty
        o["partial_fill"] = o["remaining_qty"] > 0
        o.update(filled_avg_price=price, filled_at=self.clock,
                 status="partially_filled" if o["remaining_qty"] else "filled")
        self.held += qty if o["side"] == "buy" else -qty
        if o["side"] == "sell" and o["order_class"]:
            for leg in self.orders.values():
                if leg["parent"] == o["parent"] and leg["side"] == "sell" and leg is not o:
                    leg["status"] = "canceled"
        if o["status"] == "filled":
            for leg in self.orders.values():
                if leg["parent"] == oid and leg["status"] == "held":
                    leg["status"] = "new"

    def working_sells(self):
        groups = {o["parent"]: o["remaining_qty"] for o in self.orders.values()
                  if o["side"] == "sell" and o["status"] not in (*FINAL, "held")}
        return sum(groups.values())

    def stops(self):
        return [o["qty"] for o in self.orders.values()
                if o["order_type"] == "stop" and o["status"] == "new"]

    def get_clock(self):
        self._up("get_clock")
        return {"is_open": True, "next_close": datetime.now(timezone.utc)
                + timedelta(minutes=self.minutes_to_close)}

    def get_account(self):
        return {"equity": 100_000.0, "buying_power": 100_000.0, "paper": self.paper}

    def get_positions(self):
        self._up("get_positions")
        return [{"symbol": SYM, "qty": self.held}] if self.held else []

    def get_order(self, oid):
        self._up("get_order")
        return dict(self._find(oid))

    def get_order_by_client_id(self, client_order_id):
        for o in self.orders.values():
            if o["client_order_id"] == client_order_id:
                return dict(o)
        raise _api_error(404, "order not found")

    def get_order_legs(self, oid):
        self._up("get_order_legs")
        parent = self._find(oid)
        return [dict(o) for o in self.orders.values() if o["parent"] == oid
                and (o is not parent or parent["order_class"] == "oco")]

    def list_open_orders(self):
        return [dict(o) for o in self.orders.values()
                if o["status"] not in (*FINAL, "held")
                and (o["parent"] == o["broker_order_id"]
                     or self.orders[o["parent"]]["status"] == "filled")]

    def exits(self):
        return sorted((o["order_type"], o["qty"], o["stop_price"] or o["limit_price"])
                      for o in self.orders.values() if o["side"] == "sell" and o["status"] == "new")

    def target(self):
        return next(o["broker_order_id"] for o in self.orders.values()
                    if o["side"] == "sell" and o["order_type"] == "limit" and o["status"] == "new")

    def cancel_order(self, oid):
        self._up("cancel_order")
        parent = self._find(oid)["parent"]
        if self.orders[oid]["status"] in FINAL:
            raise _api_error(422, "order is already final")
        for o in self.orders.values():
            if o["parent"] == parent and o["status"] not in FINAL:
                o["status"] = "canceled"

    def submit_bracket(self, symbol, qty, side, take_profit, stop_loss, limit_price=None,
                       client_order_id=None):
        entry = self._add(side, qty, "limit", "bracket", client_order_id=client_order_id,
                          limit_price=limit_price)
        for order_type, price in (("limit", {"limit_price": take_profit}),
                                  ("stop", {"stop_price": stop_loss})):
            self._add("sell", qty, order_type, "bracket", entry["broker_order_id"],
                      status="held", **price)
        return dict(entry)

    def submit_oco(self, symbol, qty, take_profit, stop_loss, client_order_id=None):
        self._check_free(qty)
        target = self._add("sell", qty, "limit", "oco", client_order_id=client_order_id,
                           limit_price=take_profit)
        self._add("sell", qty, "stop", "oco", target["broker_order_id"], stop_price=stop_loss)
        return dict(target)

    def submit_market(self, symbol, qty, side, client_order_id=None):
        self._check_free(qty)
        return dict(self._add(side, qty, "market", client_order_id=client_order_id))

    def _check_free(self, qty):
        if qty > self.held - self.working_sells():
            raise _api_error(403, "insufficient qty available for order")


@pytest.fixture
def redis(mocker):
    fake = FakeRedis()
    for target in ("app.core.redis_client", "execution.circuit_breaker", "risk.monitor"):
        mocker.patch(f"{target}.redis_client", fake)
    return fake


@pytest.fixture
def alerts(mocker):
    """[(level, message)] from every module that sends one."""
    sent = []
    for target in ("app.core.alerting", "execution.circuit_breaker", "execution.executor",
                   "execution.protection", "risk.monitor"):
        mocker.patch(f"{target}.send_alert",
                     side_effect=lambda message, level="warning": sent.append((level, message)))
    return sent


def _critical(alerts, words=""):
    return [m for level, m in alerts if level == "critical" and words in m]


@pytest.fixture
def desk(db_ok, redis, alerts, mocker):
    """Trade SYM through the real pipeline: desk.use(broker) picks the account."""
    assert sync_engine.url.database.endswith("_test")
    mocker.patch("execution.broker.broker_enabled", return_value=True)
    mocker.patch("execution.executor._schedule_immediate_sync")
    mocker.patch("execution.protection.RELEASE_TIMEOUT_SECONDS", 0.02)
    mocker.patch("execution.protection.RELEASE_POLL_SECONDS", 0.001)
    mocker.patch("execution.executor.RiskGate.check_all",
                 return_value={"passed": True, "checks": []})
    mocker.patch("journal.builder.get_cached_regime", return_value="bull")
    mocker.patch("journal.builder.redis_client", MagicMock(get=MagicMock(return_value=None)))
    broker_class = mocker.patch("execution.broker.AlpacaBroker")

    class Desk:
        def use(self, broker):
            broker_class.return_value = self.broker = broker
            return broker

        def buy(self, qty):
            from execution.executor import execute_signal
            with Session(sync_engine) as s:
                result = execute_signal({"symbol": SYM, "qty": qty, "entry_price": 100.0,
                                         "order_type": "limit", "limit_price": 100.0,
                                         "stop_loss": 90.0, "take_profit": 120.0}, s, self.broker)
            return result["order"]["broker_order_id"]

        def sell(self, qty):
            from execution.executor import execute_sell_signal
            with Session(sync_engine) as s:
                result = execute_sell_signal({"symbol": SYM, "qty": qty}, s, self.broker)
            assert result["status"] == "submitted", result
            return result["order"]["broker_order_id"]

        def sync(self):
            execution_tasks.sync_order_status.run()

        def order(self, oid):
            with sync_engine.connect() as conn:
                return conn.execute(text(
                    "SELECT status, filled_qty::float, submission_state FROM orders "
                    "WHERE COALESCE(broker_order_id, client_order_id) = :o"), {"o": oid}).one()

        def journal(self):
            from journal.builder import sync_trades
            with sync_engine.connect() as conn:  # rolled back on close
                sync_trades(conn)
                return conn.execute(text("""
                    SELECT side, quantity::float, realized_pnl::float FROM trades
                    WHERE symbol = :s AND superseded_at IS NULL ORDER BY exit_date
                """), {"s": SYM}).fetchall()

    d = Desk()
    d.use(FakeAlpaca())
    yield d
    with sync_engine.begin() as conn:
        conn.execute(text("DELETE FROM orders WHERE symbol = :s"), {"s": SYM})


# ─── partial fills ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("ended", ["canceled", "expired"])
def test_partly_filled_entry_gets_its_stop_and_target_at_the_next_sync(desk, alerts, ended):
    broker = desk.broker
    entry = desk.buy(10)
    broker.fill(entry, 4, 100.0)
    broker.cancel_order(entry)
    broker.orders[entry]["status"] = ended
    assert broker.stops() == []  # the legs went with the entry

    desk.sync()
    assert desk.order(entry)[:2] == (ended, 4.0)
    exits = [(o["order_type"], o["qty"], o["stop_price"] or o["limit_price"])
             for o in broker.orders.values() if o["side"] == "sell" and o["status"] == "new"]
    assert sorted(exits) == [("limit", 4.0, 120.0), ("stop", 4.0, 90.0)]
    assert not _critical(alerts)

    desk.sync()
    assert broker.stops() == [4.0]  # placed once


def test_partly_filled_entry_canceled_at_the_close_then_sold(desk, alerts):
    broker = desk.broker
    entry = desk.buy(10)
    broker.fill(entry, 4, 100.0)
    desk.sync()
    assert desk.order(entry)[:2] == ("partially_filled", 4.0)
    assert desk.journal() == []  # may still fill
    assert _critical(alerts, "4 of 4 share(s)")  # the legs wait for the other 6

    broker.minutes_to_close = 3
    desk.sync()
    assert desk.order(entry)[:2] == ("canceled", 4.0)
    assert broker.stops() == [4.0]  # the canceled legs are replaced
    desk.sync()
    assert broker.stops() == [4.0]

    broker.fill(desk.sell(4), 4, 110.0)
    desk.sync()
    assert broker.held == 0
    assert desk.journal() == [("long", 4.0, 40.0)]


def test_partly_filled_entry_canceled_by_hand_after_selling_some(desk, alerts):
    """Only what is still held and free gets a stop."""
    broker = desk.broker
    entry = desk.buy(10)
    broker.fill(entry, 4, 100.0)
    desk.sync()
    broker.fill(desk.sell(1), 1, 100.0)
    broker.cancel_order(entry)
    desk.sync()
    assert broker.stops() == [3.0]


def test_refused_stop_for_a_partly_filled_entry_alerts_once(desk, alerts, mocker):
    broker = desk.broker
    entry = desk.buy(10)
    broker.fill(entry, 4, 100.0)
    broker.cancel_order(entry)
    mocker.patch.object(broker, "submit_oco", side_effect=_api_error(422, "stop price too high"))
    for _ in range(3):
        desk.sync()
    assert len(_critical(alerts, "could not confirm a new stop-loss")) == 1
    assert len(_critical(alerts, "4 of 4 share(s)")) == 1


def test_partly_filled_target_gets_its_stop_back_at_the_next_sync(desk, alerts):
    """ASST 2026-12-23: 448 of 1020 sold at the target, and Alpaca canceled the
    stop, leaving 572 shares without one."""
    broker = desk.broker
    broker.fill(desk.buy(10), 10, 100.0)
    desk.sync()
    broker.fill(broker.target(), 4, 120.0)
    assert broker.stops() == []

    desk.sync()
    assert broker.exits() == [("limit", 6.0, 120.0), ("stop", 6.0, 90.0)]
    desk.sync()
    assert broker.exits() == [("limit", 6.0, 120.0), ("stop", 6.0, 90.0)]  # placed once

    broker.fill(broker.target(), 1, 120.0)  # the replacement partly fills too
    desk.sync()
    assert broker.exits() == [("limit", 5.0, 120.0), ("stop", 5.0, 90.0)]

    broker.fill(broker.target(), 5, 120.0)
    desk.sync()
    assert broker.held == 0 and broker.exits() == []
    assert not _critical(alerts)
    assert sum(qty for _, qty, _ in desk.journal()) == 10


def test_target_that_fills_more_while_its_stop_is_put_back(desk, alerts, mocker):
    broker = desk.broker
    broker.fill(desk.buy(10), 10, 100.0)
    desk.sync()
    target = broker.target()
    broker.fill(target, 4, 120.0)
    cancel = broker.cancel_order

    def fill_then_cancel(oid):
        if oid == target and broker.orders[target]["status"] == "partially_filled":
            broker.fill(target, 2, 120.0)
        cancel(oid)
    mocker.patch.object(broker, "cancel_order", side_effect=fill_then_cancel)
    desk.sync()
    assert broker.exits() == [("limit", 4.0, 120.0), ("stop", 4.0, 90.0)]
    assert not _critical(alerts)


def test_partly_filled_target_keeps_working_when_it_cannot_be_canceled(desk, alerts):
    broker = desk.broker
    broker.fill(desk.buy(10), 10, 100.0)
    desk.sync()
    target = broker.target()
    broker.fill(target, 4, 120.0)
    broker.down.add("cancel_order")
    desk.sync()
    assert broker.orders[target]["status"] == "partially_filled"
    assert _critical(alerts, "6 of 6 share(s)")
    broker.down.clear()
    desk.sync()  # retried
    assert broker.exits() == [("limit", 6.0, 120.0), ("stop", 6.0, 90.0)]


def test_unreadable_position_while_a_stop_is_put_back(desk, alerts, mocker):
    """The target is already canceled by then, so protection must go back anyway."""
    broker = desk.broker
    broker.fill(desk.buy(10), 10, 100.0)
    desk.sync()
    broker.fill(broker.target(), 4, 120.0)
    cancel = broker.cancel_order

    def cancel_then_lose_positions(oid):
        cancel(oid)
        broker.down.add("get_positions")
    mocker.patch.object(broker, "cancel_order", side_effect=cancel_then_lose_positions)
    desk.sync()
    assert broker.exits() == [("limit", 6.0, 120.0), ("stop", 6.0, 90.0)]


def test_partly_filled_sell_is_canceled_and_the_rest_sold_later(desk, alerts):
    broker = desk.broker
    broker.fill(desk.buy(10), 10, 100.0)
    desk.sync()
    assert broker.stops() == [10.0] and not _critical(alerts)

    first = desk.sell(4)
    assert broker.stops() == [6.0]
    broker.fill(first, 1, 110.0)
    broker.cancel_order(first)  # the other 3 are held again, without a stop
    desk.sync()
    assert _critical(alerts, "3 of 9 share(s)")

    rest = desk.sell(9)
    assert broker.stops() == []
    broker.fill(rest, 9, 120.0)
    desk.sync()
    assert broker.held == 0
    assert desk.journal() == [("long", 1.0, 10.0), ("long", 9.0, 180.0)]


# ─── switching between the paper and the live account ────────────────────────

def test_paper_orders_do_not_affect_the_live_account(desk, alerts):
    paper = desk.broker
    paper.fill(desk.buy(10), 10, 100.0)
    desk.sync()
    unfinished = desk.sell(4)  # leaves an OCO, a working sell and, below, an intent
    with Session(sync_engine) as s:
        s.add(Order(client_order_id="zzseq-intent", submission_state="reconciliation_required",
                    symbol=SYM, side="buy", qty=1, order_type="limit", status="pending_submission",
                    paper=True, submitted_at=datetime.now(timezone.utc) - timedelta(hours=1)))
        s.commit()

    live = desk.use(FakeAlpaca(paper=False))
    live.held = 5.0
    desk.sync()
    assert desk.order(unfinished)[0] == "new"
    assert desk.order("zzseq-intent")[2] == "reconciliation_required"
    live.fill(desk.sell(5), 5, 100.0)
    assert live.held == 0

    desk.use(paper)
    paper.fill(unfinished, 4, 110.0)
    desk.sync()
    assert desk.order(unfinished)[0] == "filled"
    assert ("long", 4.0, 40.0) in desk.journal()


# ─── order monitoring that keeps failing ─────────────────────────────────────

@pytest.mark.parametrize("method", ["get_positions", "get_order", "get_order_legs", "get_clock"])
def test_order_monitoring_alerts_when_it_fails_twice_in_a_row(desk, alerts, method):
    broker = desk.broker
    broker.fill(desk.buy(10), 10, 100.0)
    desk.sync()
    desk.sell(4)

    def failing_sync():
        try:
            desk.sync()
        except TimeoutError:
            assert method == "get_clock"

    broker.down = {method}
    failing_sync()
    assert _critical(alerts) == []  # one slow answer is not worth a message
    broker.down = set()
    desk.sync()
    broker.down = {method}
    failing_sync()
    assert _critical(alerts) == []  # not in a row
    for _ in range(5):
        failing_sync()
    assert len(_critical(alerts, "Order monitoring")) == 1


def test_unreadable_legs_do_not_use_up_the_missing_stop_alert(desk, alerts):
    """A failed lookup read as "no stop" and silenced the real alert for 12 hours."""
    broker = desk.broker
    broker.fill(desk.buy(10), 10, 100.0)
    broker.down = {"get_order_legs"}
    desk.sync()
    assert _critical(alerts, "working stop-loss") == []
    broker.down = set()
    broker.cancel_order(next(o["broker_order_id"] for o in broker.orders.values()
                             if o["order_type"] == "stop"))
    desk.sync()
    assert _critical(alerts, "10 of 10 share(s)")


def test_entry_that_cannot_be_canceled_at_the_close_alerts(desk, alerts):
    desk.buy(10)
    desk.broker.minutes_to_close = 3
    desk.broker.down = {"cancel_order"}
    desk.sync()
    desk.sync()
    assert _critical(alerts, "Order monitoring")


# ─── selling while the broker connection fails ───────────────────────────────

def test_connection_lost_after_the_stop_was_canceled_puts_it_back(desk, alerts, mocker):
    broker = desk.broker
    broker.fill(desk.buy(10), 10, 100.0)
    desk.sync()
    real, calls = broker.get_positions, itertools.count(1)

    def second_read_fails():
        if next(calls) == 2:
            raise TimeoutError("read timed out")
        return real()
    mocker.patch.object(broker, "get_positions", side_effect=second_read_fails)
    with pytest.raises(TimeoutError):
        desk.sell(4)
    assert broker.stops() == [10.0]


def test_lost_answer_to_a_cancel_does_not_stop_the_sell(desk, alerts, mocker):
    """The cancel arrived but its answer didn't; the legs show what happened."""
    broker = desk.broker
    broker.fill(desk.buy(10), 10, 100.0)
    desk.sync()
    real = broker.cancel_order

    def cancel(oid):
        real(oid)
        raise TimeoutError("read timed out")
    mocker.patch.object(broker, "cancel_order", side_effect=cancel)
    desk.sell(4)
    assert broker.stops() == [6.0]


# ─── breakers over several monitor cycles ────────────────────────────────────

class Book:
    """Broker account for the monitor; close-all fills only when told to."""

    def __init__(self, account_id, *held, paper=True, refuse=()):
        self.paper, self.held, self.refuse, self.accepted = paper, set(held), set(refuse), set()
        self.account = {"account_id": account_id, "paper": paper,
                        "equity": 100_000.0, "last_equity": 100_000.0}
        self.calls = 0

    def get_account(self):
        return dict(self.account)

    def get_positions(self):
        return [{"symbol": s} for s in sorted(self.held)]

    def list_open_orders(self):
        return []

    def close_all_positions(self):
        self.calls += 1
        self.accepted = self.held - self.refuse
        return [{"symbol": s, "broker_order_id": s} for s in sorted(self.accepted)]

    def fill(self):
        self.held -= self.accepted


@pytest.fixture
def cycle(redis, alerts, mocker):
    from risk import monitor
    mocker.patch("execution.circuit_breaker._recent_splits", return_value={})
    mocker.patch("execution.executor.record_close_orders")
    mocker.patch("execution.circuit_breaker.audit")
    mocker.patch("risk.monitor.compute_risk_snapshot", return_value={"metrics": {}})
    mocker.patch("risk.monitor._fire_alerts", return_value=[])
    mocker.patch("risk.monitor._persist_equity_snapshot")

    def run(book, equity):
        book.account["equity"] = equity
        redis.now += 60
        monitor.run_monitor_cycle(book)
        return circuit_breaker.is_halted()
    return run


def test_daily_loss_then_drawdown_then_the_next_day(cycle, redis, alerts):
    book = Book("acct", "AAPL", "MSFT", refuse=["MSFT"])
    assert cycle(book, 100_000.0) is None
    assert "daily loss" in cycle(book, 96_500.0) and book.calls == 0
    cycle(book, 96_500.0)
    assert book.calls == 1 and _critical(alerts, "did not accept a close for MSFT")
    book.fill()
    book.refuse = set()
    cycle(book, 99_000.0)  # recovered, but the flatten still has to finish
    assert book.calls == 2
    book.fill()
    cycle(book, 99_000.0)
    assert any("flatten complete" in m for _, m in alerts)

    assert "drawdown" in cycle(book, 84_000.0)  # this halt waits for a person
    redis.now += 25 * 3600
    book.account["last_equity"] = 84_000.0
    assert "drawdown" in cycle(book, 84_000.0)
    circuit_breaker.clear_halt()
    assert "drawdown" in cycle(book, 84_000.0)  # still 16% below the peak
    circuit_breaker.reset_equity_peak(book.account)
    circuit_breaker.clear_halt()
    assert cycle(book, 84_000.0) is None
    assert book.calls == 2


def test_daily_loss_halt_ends_overnight_but_an_earlier_manual_halt_does_not(cycle, redis):
    book = Book("acct")
    cycle(book, 96_000.0)
    redis.now += 25 * 3600
    book.account["last_equity"] = 96_000.0
    assert cycle(book, 96_000.0) is None
    circuit_breaker.halt("checking something", actor="me")
    book.account["last_equity"] = 100_000.0
    cycle(book, 96_000.0)
    redis.now += 25 * 3600
    book.account["last_equity"] = 96_000.0
    assert cycle(book, 96_000.0) == "checking something"


def test_switching_accounts_during_a_flatten(cycle, redis):
    paper = Book("acct-paper", "AAPL", refuse=["AAPL"])
    live = Book("acct-live", "AAPL", paper=False)
    cycle(paper, 100_000.0)
    cycle(paper, 96_000.0)
    cycle(paper, 96_000.0)
    assert paper.calls == 1
    live.account["last_equity"] = 20_000.0
    for _ in range(3):
        assert cycle(live, 20_000.0)  # the halt itself covers both accounts
    assert live.calls == 0
    paper.refuse = set()
    cycle(paper, 100_000.0)  # back on paper: the flatten is finished
    assert paper.calls == 2
    paper.fill()
    live.account["last_equity"] = 21_000.0  # a loss on live needs its own two readings
    cycle(live, 20_000.0)
    assert live.calls == 0
    cycle(live, 20_000.0)
    assert live.calls == 1
