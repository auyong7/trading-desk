"""Executor pipeline and paper-validation checklist tests."""
from unittest.mock import MagicMock

import pytest

from execution.validation import paper_validation_checklist

ACCOUNT = {"equity": 100_000.0, "last_equity": 100_000.0, "paper": True}


@pytest.fixture
def pipeline(mocker):
    """execute_signal with mocked broker, gate, alerting, and persistence."""
    broker = MagicMock()
    broker.paper = True
    broker.get_account.return_value = ACCOUNT
    broker.get_positions.return_value = []
    broker.get_latest_price.return_value = 100.0
    broker.submit_bracket.return_value = {
        "broker_order_id": "ord-1", "client_order_id": None, "symbol": "AAPL",
        "side": "buy", "qty": 20.0, "filled_qty": 0.0, "remaining_qty": 20.0,
        "partial_fill": False, "order_type": "market", "order_class": "bracket",
        "limit_price": None, "stop_price": None, "filled_avg_price": None,
        "status": "new",
    }
    gate = mocker.patch("execution.executor.RiskGate")
    gate.return_value.check_all.return_value = {"passed": True, "checks": []}
    alert = mocker.patch("execution.executor.send_alert")
    persist = mocker.patch("execution.executor._persist_submission_intent")
    mocker.patch("execution.executor._lock_symbol_sells")
    mocker.patch("execution.executor._outstanding_sell_qty", return_value=0.0)
    mocker.patch("execution.executor.live_exits", return_value=[])
    persist.return_value = MagicMock(id=7, client_order_id="exec-test", broker_order_id=None)
    return broker, gate, alert, persist


def test_gate_sees_open_orders_read_before_positions(pipeline):
    """Read in this order, an order filling in between is counted twice, not missed."""
    broker, gate, _, _ = pipeline
    broker.list_open_orders.return_value = [{"symbol": "AAPL"}]
    from execution.executor import execute_signal
    execute_signal({"symbol": "AAPL", "entry_price": 100.0}, MagicMock(), broker)
    assert gate.return_value.check_all.call_args.kwargs["open_orders"] == [{"symbol": "AAPL"}]
    calls = [c[0] for c in broker.method_calls]
    assert calls.index("list_open_orders") < calls.index("get_positions")


def test_happy_path_sizes_submits_persists_alerts(pipeline):
    broker, gate, alert, persist = pipeline
    from execution.executor import execute_signal
    result = execute_signal(
        {"symbol": "aapl", "entry_price": 100.0, "stop_loss": 95.0, "strategy": "manual"},
        session=MagicMock(), broker=broker)
    assert result["status"] == "submitted"
    assert result["order"]["id"] == 7
    # fixed fractional: $2000 risk / $5 stop distance = 400, capped at 10% → 100 shares
    kwargs = broker.submit_bracket.call_args.kwargs
    assert kwargs["symbol"] == "AAPL"
    assert kwargs["qty"] == 100
    assert kwargs["stop_loss"] == 95.0
    persist.assert_called_once()
    alert.assert_called_once()
    assert "New trade entered" in alert.call_args.args[0]


def test_default_stop_and_target_applied(pipeline):
    broker, *_ = pipeline
    from execution.executor import execute_signal
    execute_signal({"symbol": "AAPL", "entry_price": 100.0},
                   session=MagicMock(), broker=broker)
    kwargs = broker.submit_bracket.call_args.kwargs
    assert kwargs["stop_loss"] == pytest.approx(93.0)     # 7% default stop
    assert kwargs["take_profit"] == pytest.approx(120.0)  # 20% default target


def test_rejection_blocks_submission(pipeline, mocker):
    broker, gate, alert, persist = pipeline
    gate.return_value.check_all.return_value = {
        "passed": False,
        "checks": [{"name": "position_size", "passed": False, "detail": "too big"}]}
    from execution.executor import execute_signal
    result = execute_signal({"symbol": "AAPL", "entry_price": 100.0},
                            session=MagicMock(), broker=broker)
    assert result["status"] == "rejected"
    broker.submit_bracket.assert_not_called()
    persist.assert_not_called()
    assert "rejected" in alert.call_args.args[0]


def test_zero_size_rejected_before_gate(pipeline):
    broker, *_ = pipeline
    broker.get_account.return_value = {"equity": 50.0, "last_equity": 50.0}
    from execution.executor import execute_signal
    result = execute_signal({"symbol": "AAPL", "entry_price": 100.0},
                            session=MagicMock(), broker=broker)
    assert result["status"] == "rejected"
    assert "0 shares" in result["reason"]


def test_sell_side_rejected_before_gate(pipeline):
    broker, gate, alert, persist = pipeline
    from execution.executor import execute_signal
    result = execute_signal({"symbol": "AAPL", "side": "sell", "entry_price": 100.0},
                            session=MagicMock(), broker=broker)
    assert result["status"] == "rejected"
    assert "sell" in result["reason"]
    gate.return_value.check_all.assert_not_called()
    broker.submit_bracket.assert_not_called()


def test_explicit_qty_respected(pipeline):
    broker, *_ = pipeline
    from execution.executor import execute_signal
    execute_signal({"symbol": "AAPL", "entry_price": 100.0, "qty": 5},
                   session=MagicMock(), broker=broker)
    assert broker.submit_bracket.call_args.kwargs["qty"] == 5


def test_client_order_id_is_stable_and_fits_the_column():
    from execution.executor import _client_order_id
    coid = _client_order_id("k" * 64)
    assert coid == _client_order_id("k" * 64)
    assert coid.startswith("exec-") and len(coid) <= 64


def test_client_order_id_does_not_collide_for_long_keys_sharing_a_prefix():
    from execution.executor import _client_order_id
    assert _client_order_id("a" * 63 + "1") != _client_order_id("a" * 63 + "2")


def test_execute_signal_passes_the_persisted_client_order_id_to_the_broker(pipeline):
    broker, *_ = pipeline
    from execution.executor import execute_signal
    execute_signal({"symbol": "AAPL", "entry_price": 100.0, "stop_loss": 95.0},
                   session=MagicMock(), broker=broker)
    assert broker.submit_bracket.call_args.kwargs["client_order_id"] == "exec-test"


def test_persist_failure_after_submission_fires_critical_alert(pipeline, mocker):
    broker, gate, alert, persist = pipeline
    mocker.patch("execution.executor._complete_submission", side_effect=RuntimeError("db unreachable"))
    from execution.executor import execute_signal
    with pytest.raises(RuntimeError):
        execute_signal({"symbol": "AAPL", "entry_price": 100.0, "stop_loss": 95.0},
                       session=MagicMock(), broker=broker)
    critical_calls = [c for c in alert.call_args_list if c.kwargs.get("level") == "critical"]
    assert len(critical_calls) == 1
    assert "ord-1" in critical_calls[0].args[0]  # broker_order_id from the fixture summary


# ─── sell-to-close signal (bypasses RiskGate/sizing, unlike execute_signal) ──

def test_execute_sell_signal_market_submits_and_persists(pipeline):
    broker, gate, alert, persist = pipeline
    broker.get_positions.return_value = [{"symbol": "AAPL", "qty": 10.0}]
    broker.submit_market.return_value = {
        "broker_order_id": "ord-sell-1", "client_order_id": None, "symbol": "AAPL",
        "side": "sell", "qty": 5.0, "filled_qty": 0.0, "remaining_qty": 5.0,
        "partial_fill": False, "order_type": "market", "order_class": "",
        "limit_price": None, "stop_price": None, "filled_avg_price": None,
        "status": "accepted",
    }
    persist.return_value = MagicMock(id=8, client_order_id="exec-test")
    from execution.executor import execute_sell_signal
    result = execute_sell_signal({"symbol": "aapl", "qty": 5}, session=MagicMock(), broker=broker)
    assert result["status"] == "submitted"
    assert result["order"]["broker_order_id"] == "ord-sell-1"
    assert result["order"]["id"] == 8
    broker.submit_market.assert_called_once_with("AAPL", 5, "sell", client_order_id="exec-test")
    broker.submit_limit.assert_not_called()
    gate.return_value.check_all.assert_not_called()  # exits skip the entry risk gate
    persist.assert_called_once()


def test_execute_sell_signal_limit_uses_limit_price(pipeline):
    broker, *_, persist = pipeline
    broker.get_positions.return_value = [{"symbol": "AAPL", "qty": 10.0}]
    broker.submit_limit.return_value = {
        "broker_order_id": "ord-sell-2", "client_order_id": None, "symbol": "AAPL",
        "side": "sell", "qty": 5.0, "filled_qty": 0.0, "remaining_qty": 5.0,
        "partial_fill": False, "order_type": "limit", "order_class": "",
        "limit_price": 220.0, "stop_price": None, "filled_avg_price": None,
        "status": "accepted",
    }
    persist.return_value = MagicMock(id=9, client_order_id="exec-test")
    from execution.executor import execute_sell_signal
    execute_sell_signal({"symbol": "AAPL", "qty": 5, "order_type": "limit", "limit_price": 220.0},
                        session=MagicMock(), broker=broker)
    broker.submit_limit.assert_called_once_with("AAPL", 5, "sell", 220.0, client_order_id="exec-test")
    broker.submit_market.assert_not_called()


def test_execute_sell_signal_broker_error_propagates(pipeline):
    from alpaca.common.exceptions import APIError
    broker, *_, persist = pipeline
    broker.get_positions.return_value = [{"symbol": "AAPL", "qty": 10.0}]
    broker.submit_market.side_effect = APIError("market closed")
    from execution.executor import execute_sell_signal
    with pytest.raises(APIError):
        execute_sell_signal({"symbol": "AAPL", "qty": 5}, session=MagicMock(), broker=broker)
    # the intent is durable before the broker call; without a broker status
    # code the failure is ambiguous and left for reconciliation
    assert persist.return_value.submission_state == "reconciliation_required"


def test_execute_sell_signal_rejects_when_no_position_held(pipeline):
    """The broker doesn't reject an oversell on its own (Alpaca paper accounts
    are margin-enabled and will happily open a short) — the app must refuse a
    sell with nothing held instead of relying on the broker to say no."""
    broker, *_, persist = pipeline
    broker.get_positions.return_value = []  # pipeline fixture default, made explicit here
    from execution.executor import execute_sell_signal
    result = execute_sell_signal({"symbol": "AAPL", "qty": 5}, session=MagicMock(), broker=broker)
    assert result["status"] == "rejected"
    assert "AAPL" in result["reason"]
    broker.submit_market.assert_not_called()
    persist.assert_not_called()


def test_execute_sell_signal_rejects_qty_over_held(pipeline):
    broker, *_, persist = pipeline
    broker.get_positions.return_value = [{"symbol": "AAPL", "qty": 3.0}]
    from execution.executor import execute_sell_signal
    result = execute_sell_signal({"symbol": "AAPL", "qty": 5}, session=MagicMock(), broker=broker)
    assert result["status"] == "rejected"
    assert "3" in result["reason"]
    broker.submit_market.assert_not_called()
    persist.assert_not_called()


def test_execute_signal_schedules_immediate_sync_after_submit(pipeline, mocker):
    """A liquid market order can fill in 1-2s but the batch poll only runs
    every 2 minutes — execute_signal fires a short-delay one-off check on
    the order it just submitted instead of leaving the row stale."""
    broker, gate, alert, persist = pipeline
    persist.return_value = MagicMock(id=7, broker_order_id="ord-1")
    schedule = mocker.patch("app.tasks.execution_tasks.sync_single_order.apply_async")
    from execution.executor import execute_signal
    execute_signal({"symbol": "AAPL", "entry_price": 100.0, "stop_loss": 95.0},
                   session=MagicMock(), broker=broker)
    schedule.assert_called_once_with(args=["ord-1"], countdown=3)


def test_execute_signal_submission_survives_schedule_failure(pipeline, mocker):
    """Scheduling the one-off check is best-effort: a broker order that
    already submitted and persisted must not be reported as failed just
    because enqueueing the follow-up check couldn't reach Redis."""
    broker, gate, alert, persist = pipeline
    persist.return_value = MagicMock(id=7, broker_order_id="ord-1")
    mocker.patch("app.tasks.execution_tasks.sync_single_order.apply_async",
                side_effect=RuntimeError("redis down"))
    from execution.executor import execute_signal
    result = execute_signal({"symbol": "AAPL", "entry_price": 100.0, "stop_loss": 95.0},
                            session=MagicMock(), broker=broker)
    assert result["status"] == "submitted"


def test_execute_sell_signal_schedules_immediate_sync_after_submit(pipeline, mocker):
    broker, *_, persist = pipeline
    broker.get_positions.return_value = [{"symbol": "AAPL", "qty": 10.0}]
    broker.submit_market.return_value = {
        "broker_order_id": "ord-sell-1", "client_order_id": None, "symbol": "AAPL",
        "side": "sell", "qty": 5.0, "filled_qty": 0.0, "remaining_qty": 5.0,
        "partial_fill": False, "order_type": "market", "order_class": "",
        "limit_price": None, "stop_price": None, "filled_avg_price": None,
        "status": "accepted",
    }
    persist.return_value = MagicMock(id=8, broker_order_id="ord-sell-1")
    schedule = mocker.patch("app.tasks.execution_tasks.sync_single_order.apply_async")
    from execution.executor import execute_sell_signal
    execute_sell_signal({"symbol": "AAPL", "qty": 5}, session=MagicMock(), broker=broker)
    schedule.assert_called_once_with(args=["ord-sell-1"], countdown=3)


def test_execute_sell_signal_allows_qty_equal_to_held(pipeline):
    broker, *_, persist = pipeline
    broker.get_positions.return_value = [{"symbol": "AAPL", "qty": 5.0}]
    broker.submit_market.return_value = {
        "broker_order_id": "ord-sell-3", "client_order_id": None, "symbol": "AAPL",
        "side": "sell", "qty": 5.0, "filled_qty": 0.0, "remaining_qty": 5.0,
        "partial_fill": False, "order_type": "market", "order_class": "",
        "limit_price": None, "stop_price": None, "filled_avg_price": None,
        "status": "accepted",
    }
    persist.return_value = MagicMock(id=10, client_order_id="exec-test")
    from execution.executor import execute_sell_signal
    result = execute_sell_signal({"symbol": "AAPL", "qty": 5}, session=MagicMock(), broker=broker)
    assert result["status"] == "submitted"


# ─── paper validation checklist ──────────────────────────────────────────────

def test_paper_validation_passes_when_matching():
    paper = {"total_return_pct": 10.0, "sharpe_ratio": 1.9}
    backtest = {"total_return_pct": 11.0, "sharpe_ratio": 2.0}
    result = paper_validation_checklist(paper, backtest, paper_days=70)
    assert result["ready_for_live"] is True
    assert len(result["go_live_protocol"]) == 3


def test_paper_validation_fails_on_short_history_or_deviation():
    paper = {"total_return_pct": 10.0, "sharpe_ratio": 1.9}
    backtest = {"total_return_pct": 11.0, "sharpe_ratio": 2.0}
    assert paper_validation_checklist(paper, backtest, 30)["ready_for_live"] is False
    divergent = {"total_return_pct": 5.0, "sharpe_ratio": 1.9}  # ~55% off
    assert paper_validation_checklist(divergent, backtest, 70)["ready_for_live"] is False


# ─── durable submission: failure states, replay, races ───────────────────────

def _api_error(status_code):
    from alpaca.common.exceptions import APIError
    http_error = MagicMock()
    http_error.response.status_code = status_code
    return APIError("boom", http_error)


def _critical_alerts(alert):
    return [c for c in alert.call_args_list if c.kwargs.get("level") == "critical"]


def test_definite_broker_rejection_closes_the_intent_without_critical_alert(pipeline):
    from alpaca.common.exceptions import APIError
    broker, gate, alert, persist = pipeline
    broker.submit_bracket.side_effect = _api_error(403)
    from execution.executor import execute_signal
    with pytest.raises(APIError):
        execute_signal({"symbol": "AAPL", "entry_price": 100.0, "stop_loss": 95.0},
                       session=MagicMock(), broker=broker)
    assert persist.return_value.submission_state == "rejected"
    assert persist.return_value.status == "rejected"
    assert not _critical_alerts(alert)


@pytest.mark.parametrize("exc", [_api_error(503), _api_error(408), TimeoutError("read timed out")])
def test_ambiguous_broker_failure_is_left_for_reconciliation_with_critical_alert(pipeline, exc):
    broker, gate, alert, persist = pipeline
    broker.submit_bracket.side_effect = exc
    from execution.executor import execute_signal
    with pytest.raises(type(exc)):
        execute_signal({"symbol": "AAPL", "entry_price": 100.0, "stop_loss": 95.0},
                       session=MagicMock(), broker=broker)
    assert persist.return_value.submission_state == "reconciliation_required"
    assert len(_critical_alerts(alert)) == 1


def test_failure_bookkeeping_rolls_back_first_and_never_masks_the_original_error(pipeline):
    """A dead DB connection must not replace the broker error, and the
    CRITICAL alert must still go out for an order that may be live."""
    broker, gate, alert, persist = pipeline
    broker.submit_bracket.side_effect = TimeoutError("read timed out")
    session = MagicMock()
    session.commit.side_effect = RuntimeError("connection lost")
    from execution.executor import execute_signal
    with pytest.raises(TimeoutError):
        execute_signal({"symbol": "AAPL", "entry_price": 100.0, "stop_loss": 95.0},
                       session=session, broker=broker)
    session.rollback.assert_called()
    assert len(_critical_alerts(alert)) == 1


def test_sell_failure_after_broker_accepts_is_alerted(pipeline, mocker):
    broker, gate, alert, persist = pipeline
    broker.get_positions.return_value = [{"symbol": "AAPL", "qty": 10.0}]
    broker.submit_market.return_value = {**broker.submit_bracket.return_value,
                                         "broker_order_id": "ord-sell-1", "side": "sell"}
    mocker.patch("execution.executor._complete_submission", side_effect=RuntimeError("db unreachable"))
    from execution.executor import execute_sell_signal
    with pytest.raises(RuntimeError):
        execute_sell_signal({"symbol": "AAPL", "qty": 5}, session=MagicMock(), broker=broker)
    critical = _critical_alerts(alert)
    assert len(critical) == 1 and "ord-sell-1" in critical[0].args[0]


def test_concurrent_duplicate_key_replays_instead_of_failing(pipeline, mocker):
    broker, gate, alert, persist = pipeline
    persist.return_value = None  # the other request committed the key first
    replay = mocker.patch("execution.executor._replay_if_known",
                          return_value={"status": "submitted", "replayed": True})
    from execution.executor import execute_signal
    result = execute_signal({"symbol": "AAPL", "entry_price": 100.0, "stop_loss": 95.0,
                             "idempotency_key": "k1"}, session=MagicMock(), broker=broker)
    assert result["replayed"] is True
    replay.assert_called_with(mocker.ANY, "k1")
    broker.submit_bracket.assert_not_called()


def test_persist_submission_intent_returns_none_on_duplicate_key():
    from sqlalchemy.exc import IntegrityError

    from execution.executor import _persist_submission_intent
    session = MagicMock()
    session.commit.side_effect = IntegrityError("insert", {}, Exception("dup"))
    intent = {"symbol": "AAPL", "side": "buy", "order_type": "market"}
    assert _persist_submission_intent(session, intent, 5, True, "k1") is None
    session.rollback.assert_called_once()


@pytest.mark.parametrize("broker_order_id,state,expected", [
    ("ord-1", "submitted", "submitted"),
    (None, "rejected", "rejected"),
    (None, "not_submitted", "rejected"),
    (None, "reconciliation_required", "reconciliation_required"),
    (None, "pending_submission", "reconciliation_required"),
])
def test_replay_status_reflects_the_stored_submission_state(broker_order_id, state, expected):
    from execution.executor import _replay_if_known
    session = MagicMock()
    session.query.return_value.filter.return_value.one_or_none.return_value = MagicMock(
        id=1, broker_order_id=broker_order_id, client_order_id="exec-x",
        status="x", submission_state=state)
    assert _replay_if_known(session, "k1")["status"] == expected


def test_complete_submission_records_order_class_and_stop_price():
    from decimal import Decimal

    from execution.executor import _complete_submission
    row, session = MagicMock(), MagicMock()
    _complete_submission(session, row, {
        "broker_order_id": "ord-1", "client_order_id": "exec-x", "status": "new",
        "order_type": "market", "order_class": "bracket", "stop_price": 95.0,
        "filled_qty": 0.0, "filled_avg_price": None})
    assert row.order_class == "bracket"
    assert row.stop_price == Decimal("95.0")
    assert row.order_type == "market"
    assert row.submission_state == "submitted"
    session.commit.assert_called_once()


def test_execute_signal_rejects_limit_without_price_before_gate(pipeline):
    broker, gate, *_ = pipeline
    from execution.executor import execute_signal
    result = execute_signal({"symbol": "AAPL", "entry_price": 100.0, "order_type": "limit"},
                            session=MagicMock(), broker=broker)
    assert result["status"] == "rejected"
    assert "limit_price" in result["reason"]
    gate.return_value.check_all.assert_not_called()
    broker.submit_bracket.assert_not_called()


def test_execute_sell_signal_rejects_qty_covered_by_open_sell_orders(pipeline, mocker):
    broker, *_, persist = pipeline
    broker.get_positions.return_value = [{"symbol": "AAPL", "qty": 10.0}]
    mocker.patch("execution.executor._outstanding_sell_qty", return_value=8.0)
    from execution.executor import execute_sell_signal
    result = execute_sell_signal({"symbol": "AAPL", "qty": 5}, session=MagicMock(), broker=broker)
    assert result["status"] == "rejected"
    assert "open sell orders" in result["reason"]
    persist.assert_not_called()
    broker.submit_market.assert_not_called()


def test_record_close_orders_persists_each_summary_once(mocker):
    mocker.patch("execution.executor._schedule_immediate_sync")
    session = MagicMock()
    session.query.return_value.filter.return_value.first.side_effect = [None, ("existing",)]
    summaries = [
        {"broker_order_id": "c1", "symbol": "AAPL", "side": "sell", "qty": 5.0,
         "filled_qty": 0.0, "order_type": "market", "status": "accepted"},
        {"broker_order_id": "c2", "symbol": "MSFT", "side": "sell", "qty": 2.0,
         "filled_qty": 2.0, "order_type": "market", "status": "filled"},
    ]
    from execution.executor import record_close_orders
    record_close_orders(session, summaries, paper=True)
    assert session.add.call_count == 1
    row = session.add.call_args.args[0]
    assert (row.broker_order_id, row.side, row.strategy) == ("c1", "sell", "close")
    session.commit.assert_called_once()


# ─── the caller's entry_price is checked, not trusted (external audit EX-10) ─

@pytest.mark.parametrize("entry", [96.0, 104.0])
def test_market_buy_rejected_when_entry_price_is_far_from_live(pipeline, entry):
    broker, gate, *_ = pipeline
    from execution.executor import execute_signal
    result = execute_signal({"symbol": "AAPL", "entry_price": entry, "qty": 5}, MagicMock(), broker)
    assert result["status"] == "rejected" and "100.00" in result["reason"]
    gate.return_value.check_all.assert_not_called()
    broker.submit_bracket.assert_not_called()


def test_market_buy_is_sized_and_valued_at_the_live_price(pipeline):
    broker, gate, *_ = pipeline
    from execution.executor import execute_signal
    execute_signal({"symbol": "AAPL", "entry_price": 98.0, "stop_loss": 60.0}, MagicMock(), broker)
    assert broker.submit_bracket.call_args.kwargs["qty"] == 50  # $2000 risk / $40, not / $38
    assert gate.return_value.check_all.call_args.args[0]["notional"] == 5_000.0


def test_market_buy_rejected_without_a_live_price(pipeline):
    broker, *_ = pipeline
    broker.get_latest_price.side_effect = RuntimeError("feed down")
    from execution.executor import execute_signal
    result = execute_signal({"symbol": "AAPL", "entry_price": 100.0}, MagicMock(), broker)
    assert result["status"] == "rejected" and "live price" in result["reason"]
    broker.submit_bracket.assert_not_called()


def test_limit_buy_is_valued_at_its_limit_price(pipeline):
    """The most it can cost, whatever entry_price the caller states."""
    broker, gate, *_ = pipeline
    from execution.executor import execute_signal
    execute_signal({"symbol": "AAPL", "entry_price": 1.0, "qty": 10, "order_type": "limit",
                    "limit_price": 90.0}, MagicMock(), broker)
    intent = gate.return_value.check_all.call_args.args[0]
    assert (intent["notional"], intent["entry_price"]) == (900.0, 90.0)
    assert broker.submit_bracket.call_args.kwargs["stop_loss"] == pytest.approx(83.7)


# ─── buys are admitted one at a time (external audit EX-14) ──────────────────

def test_concurrent_buys_cannot_spend_the_same_buying_power(pipeline, mocker, db_ok):
    import threading
    import time

    from sqlalchemy.orm import Session

    from app.core.database import sync_engine
    from execution.executor import execute_signal
    broker, gate, *_ = pipeline
    mocker.patch("execution.executor._complete_submission")
    power = {"left": 1_000.0}
    summary = broker.submit_bracket.return_value

    def submit(**kw):
        time.sleep(0.3)
        power["left"] -= kw["qty"] * 100.0
        return summary
    broker.submit_bracket.side_effect = submit
    broker.get_account.side_effect = lambda: {**ACCOUNT, "buying_power": power["left"]}
    gate.return_value.check_all.side_effect = lambda intent, account, *a, **k: {
        "passed": intent["notional"] <= account["buying_power"], "checks": []}

    results = []

    def buy(symbol):
        with Session(sync_engine) as session:
            results.append(execute_signal(
                {"symbol": symbol, "entry_price": 100.0, "qty": 6}, session, broker)["status"])
    threads = [threading.Thread(target=buy, args=(s,)) for s in ("AAPL", "MSFT")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)
    assert sorted(results) == ["rejected", "submitted"]


def test_buy_is_rejected_when_another_buy_holds_the_lock_too_long(pipeline, mocker, db_ok):
    from sqlalchemy.orm import Session

    from app.core.database import sync_engine
    from execution import executor
    broker, *_ = pipeline
    mocker.patch.object(executor, "BUY_LOCK_TIMEOUT_SECONDS", 1)
    with Session(sync_engine) as other, executor._buy_lock(other), Session(sync_engine) as session:
        result = executor.execute_signal({"symbol": "AAPL", "entry_price": 100.0}, session, broker)
    assert result["status"] == "rejected" and "another buy" in result["reason"].lower()
    broker.submit_bracket.assert_not_called()
