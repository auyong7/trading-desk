"""Order-sync Celery tasks: the 2-minute batch poll and the post-submit
one-off check that closes the staleness gap for a just-submitted order
(trading-audit cancel-race follow-up)."""
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

_UNSET = object()


def _conn_mock(fetchall_result=_UNSET, fetchone_result=_UNSET):
    conn = MagicMock()
    conn.__enter__ = MagicMock(return_value=conn)
    conn.__exit__ = MagicMock(return_value=False)
    if fetchall_result is not _UNSET:
        conn.execute.return_value.fetchall.return_value = fetchall_result
    if fetchone_result is not _UNSET:
        conn.execute.return_value.fetchone.return_value = fetchone_result
    return conn


def _order_summary(**overrides):
    base = dict(broker_order_id="ord-1", symbol="AAPL", status="new", qty=5.0,
                filled_qty=0.0, filled_avg_price=None, partial_fill=False)
    base.update(overrides)
    return base


# ─── sync_single_order (post-submit one-off check) ───────────────────────────

def test_sync_single_order_skips_when_broker_not_ready(mocker):
    from app.tasks import execution_tasks
    mocker.patch("execution.broker.broker_enabled", return_value=False)
    connect = mocker.patch("app.core.database.sync_engine.connect")
    execution_tasks.sync_single_order.run("ord-1")
    connect.assert_not_called()


def test_sync_single_order_noop_when_order_row_missing(mocker):
    from app.tasks import execution_tasks
    mocker.patch("execution.broker.broker_enabled", return_value=True)
    mocker.patch("app.core.database.sync_engine.connect",
                return_value=_conn_mock(fetchone_result=None))
    broker_cls = mocker.patch("execution.broker.AlpacaBroker")
    execution_tasks.sync_single_order.run("ord-missing")
    broker_cls.assert_not_called()


def test_sync_single_order_reconciles_and_alerts_on_fill(mocker):
    from app.tasks import execution_tasks
    mocker.patch("execution.broker.broker_enabled", return_value=True)
    mocker.patch("app.core.database.sync_engine.connect",
                return_value=_conn_mock(fetchone_result=("AAPL", "new", 0.0)))
    begin_conn = _conn_mock()
    mocker.patch("app.core.database.sync_engine.begin", return_value=begin_conn)
    broker = MagicMock()
    broker.get_order.return_value = _order_summary(
        status="filled", filled_qty=5.0, filled_avg_price=101.0,
        filled_at=datetime(2026, 11, 6, 15, 4, tzinfo=timezone.utc))
    mocker.patch("execution.broker.AlpacaBroker", return_value=broker)
    alert = mocker.patch("app.core.alerting.send_alert")

    execution_tasks.sync_single_order.run("ord-1")

    broker.get_order.assert_called_once_with("ord-1")
    params = begin_conn.execute.call_args[0][1]
    assert params["status"] == "filled"
    assert params["filled_qty"] == 5.0
    assert params["oid"] == "ord-1"
    # the broker's fill time, not the poll time, is what the journal orders by
    assert params["filled_at"] == broker.get_order.return_value["filled_at"]
    assert "COALESCE(:filled_at, filled_at)" in str(begin_conn.execute.call_args[0][0])
    alert.assert_called_once()
    assert "AAPL" in alert.call_args.args[0]


def test_sync_single_order_no_alert_when_status_unchanged(mocker):
    """Fired 3s after submission, a slow-to-fill order is often still "new" —
    that's an expected no-op, not a fill worth alerting on."""
    from app.tasks import execution_tasks
    mocker.patch("execution.broker.broker_enabled", return_value=True)
    mocker.patch("app.core.database.sync_engine.connect",
                return_value=_conn_mock(fetchone_result=("AAPL", "new", 0.0)))
    begin_conn = _conn_mock()
    mocker.patch("app.core.database.sync_engine.begin", return_value=begin_conn)
    broker = MagicMock()
    broker.get_order.return_value = _order_summary(status="new")
    mocker.patch("execution.broker.AlpacaBroker", return_value=broker)
    alert = mocker.patch("app.core.alerting.send_alert")

    execution_tasks.sync_single_order.run("ord-1")

    begin_conn.execute.assert_called_once()  # row still refreshed
    alert.assert_not_called()


def test_sync_single_order_swallows_broker_error(mocker):
    """A broker hiccup on the one-off check must not raise into Celery —
    the batch poll will pick this order up on its next pass regardless."""
    from app.tasks import execution_tasks
    mocker.patch("execution.broker.broker_enabled", return_value=True)
    mocker.patch("app.core.database.sync_engine.connect",
                return_value=_conn_mock(fetchone_result=("AAPL", "new", 0.0)))
    broker = MagicMock()
    broker.get_order.side_effect = RuntimeError("timeout")
    mocker.patch("execution.broker.AlpacaBroker", return_value=broker)

    execution_tasks.sync_single_order.run("ord-1")  # must not raise


# ─── sync_order_status (batch poll, refactored to share _reconcile_order) ────

def test_sync_order_status_updates_rows_and_isolates_per_order_failures(mocker):
    from app.tasks import execution_tasks
    mocker.patch("execution.broker.broker_enabled", return_value=True)
    broker = MagicMock()
    broker.get_clock.return_value = {"is_open": True}
    broker.get_order.side_effect = [
        RuntimeError("boom"),  # ord-bad: must not stop the loop
        _order_summary(broker_order_id="ord-good", status="filled",
                       filled_qty=5.0, filled_avg_price=101.0),
    ]
    mocker.patch("execution.broker.AlpacaBroker", return_value=broker)
    mocker.patch("app.core.database.sync_engine.connect", side_effect=[
        _conn_mock(fetchall_result=[]),  # no unresolved submission intents
        _conn_mock(fetchall_result=[("ord-bad", "AAPL", "new", 0.0),
                                    ("ord-good", "MSFT", "new", 0.0)]),
    ])
    begin_conn = _conn_mock()
    mocker.patch("app.core.database.sync_engine.begin", return_value=begin_conn)
    alert = mocker.patch("app.core.alerting.send_alert")
    mocker.patch.object(execution_tasks, "_record_bracket_exits")

    execution_tasks.sync_order_status.run()

    assert broker.get_order.call_count == 2
    begin_conn.execute.assert_called_once()  # only the succeeding order updated
    alert.assert_called_once()
    assert "MSFT" in alert.call_args.args[0]


# ─── sync_order_status: unresolved submission intents ────────────────────────

def _intent_sync(mocker, pending_rows, get_by_client_id):
    from app.tasks import execution_tasks
    mocker.patch("execution.broker.broker_enabled", return_value=True)
    broker = MagicMock()
    broker.get_clock.return_value = {"is_open": True}
    broker.get_order_by_client_id.side_effect = get_by_client_id
    mocker.patch("execution.broker.AlpacaBroker", return_value=broker)
    mocker.patch("app.core.database.sync_engine.connect", side_effect=[
        _conn_mock(fetchall_result=pending_rows), _conn_mock(fetchall_result=[])])
    begin_conn = _conn_mock()
    mocker.patch("app.core.database.sync_engine.begin", return_value=begin_conn)
    mocker.patch.object(execution_tasks, "_record_bracket_exits")
    execution_tasks.sync_order_status.run()
    return begin_conn


def test_sync_attaches_broker_order_to_ambiguous_intent(mocker):
    summary = _order_summary(broker_order_id="ord-9", client_order_id="exec-abc",
                             order_type="market", order_class="bracket", stop_price=None)
    begin_conn = _intent_sync(mocker, [(5, "exec-abc", False)], [summary])
    begin_conn.execute.assert_called_once()
    params = begin_conn.execute.call_args.args[1]
    assert params["id"] == 5 and params["broker_order_id"] == "ord-9"
    assert params["order_class"] == "bracket"


def test_sync_closes_intent_the_broker_never_received(mocker):
    class _NotFound(Exception):
        status_code = 404

    begin_conn = _intent_sync(mocker, [(5, "exec-abc", True)], _NotFound("order not found"))
    begin_conn.execute.assert_called_once()
    assert "not_submitted" in str(begin_conn.execute.call_args.args[0])


def test_sync_keeps_recent_unfound_intent_for_a_later_pass(mocker):
    class _NotFound(Exception):
        status_code = 404

    begin_conn = _intent_sync(mocker, [(5, "exec-abc", False)], _NotFound("order not found"))
    begin_conn.execute.assert_not_called()


def test_sync_does_not_close_intent_on_transient_broker_error(mocker):
    begin_conn = _intent_sync(mocker, [(5, "exec-abc", True)], RuntimeError("timeout"))
    begin_conn.execute.assert_not_called()


# ─── bracket exit legs (AAOI 2026-11-25: stop-leg sell never reached orders) ──

def _leg(**overrides):
    from datetime import datetime, timezone
    ts = datetime(2026, 11, 25, 14, 37, tzinfo=timezone.utc)
    base = _order_summary(broker_order_id="leg-stop", symbol="AAOI", side="sell",
                          qty=240.0, filled_qty=240.0, filled_avg_price=34.29,
                          status="filled", order_type="stop", order_class="bracket",
                          limit_price=None, stop_price=34.8, client_order_id="leg-cli",
                          submitted_at=ts, filled_at=ts)
    base.update(overrides)
    return base


def _run_exits(mocker, legs, inserted=(1,)):
    from app.tasks import execution_tasks
    broker = MagicMock()
    broker.get_order_legs.return_value = legs
    mocker.patch("app.core.database.sync_engine.connect", return_value=_conn_mock(
        fetchall_result=[("ord-parent", "ai_auto_setup", "automation", "ai:AAOI", True)]))
    begin_conn = _conn_mock(fetchone_result=inserted)
    mocker.patch("app.core.database.sync_engine.begin", return_value=begin_conn)
    alert = mocker.patch("app.core.alerting.send_alert")
    execution_tasks._record_bracket_exits(broker)
    return broker, begin_conn, alert


def test_record_bracket_exits_inserts_filled_leg_with_parent_provenance(mocker):
    broker, begin_conn, alert = _run_exits(
        mocker, [_leg(), _leg(broker_order_id="leg-tp", order_type="limit",
                              status="canceled", filled_qty=0.0, filled_avg_price=None)])
    broker.get_order_legs.assert_called_once_with("ord-parent")
    assert begin_conn.execute.call_count == 2  # canceled take-profit leg not recorded
    sql, params = begin_conn.execute.call_args_list[0].args
    assert "ON CONFLICT (broker_order_id) DO NOTHING" in str(sql)
    assert params["broker_order_id"] == "leg-stop" and params["side"] == "sell"
    assert params["filled_avg_price"] == 34.29 and params["status"] == "filled"
    assert params["strategy"] == "ai_auto_setup" and params["source"] == "automation"
    assert params["setup_id"] == "ai:AAOI" and params["paper"] is True
    assert params["updated_at"] == _leg()["filled_at"]
    assert params["filled_at"] == _leg()["filled_at"]  # journal orders fills by filled_at
    alert.assert_called_once()
    assert "AAOI" in alert.call_args.args[0] and "stop" in alert.call_args.args[0]


def test_record_bracket_exits_is_idempotent_no_alert_when_already_recorded(mocker):
    _, begin_conn, alert = _run_exits(mocker, [_leg()], inserted=None)
    assert "INSERT INTO orders" in str(begin_conn.execute.call_args_list[0].args[0])
    alert.assert_not_called()


def test_record_bracket_exits_marks_parent_settled_when_all_legs_final(mocker):
    _, begin_conn, _ = _run_exits(
        mocker, [_leg(), _leg(broker_order_id="leg-tp", order_type="limit",
                              status="canceled", filled_qty=0.0, filled_avg_price=None)])
    sql, params = begin_conn.execute.call_args_list[-1].args
    assert "legs_settled_at = NOW()" in str(sql) and params == {"oid": "ord-parent"}


def test_record_bracket_exits_leaves_parent_unsettled_while_a_leg_is_open(mocker):
    _, begin_conn, _ = _run_exits(
        mocker, [_leg(broker_order_id="leg-stop", status="new", filled_qty=0.0),
                 _leg(broker_order_id="leg-tp", order_type="limit", status="held",
                      filled_qty=0.0)])
    begin_conn.execute.assert_not_called()


def test_record_bracket_exits_skips_settled_parents_in_query(mocker):
    from app.tasks import execution_tasks
    conn = _conn_mock(fetchall_result=[])
    mocker.patch("app.core.database.sync_engine.connect", return_value=conn)
    broker = MagicMock()
    execution_tasks._record_bracket_exits(broker)
    assert "legs_settled_at IS NULL" in str(conn.execute.call_args.args[0])
    broker.get_order_legs.assert_not_called()


def test_record_bracket_exits_isolates_per_parent_failures(mocker):
    from app.tasks import execution_tasks
    broker = MagicMock()
    broker.get_order_legs.side_effect = [RuntimeError("boom"), [_leg()]]
    mocker.patch("app.core.database.sync_engine.connect", return_value=_conn_mock(
        fetchall_result=[("ord-bad", None, "manual", None, True),
                         ("ord-good", None, "manual", None, True)]))
    begin_conn = _conn_mock(fetchone_result=(1,))
    mocker.patch("app.core.database.sync_engine.begin", return_value=begin_conn)
    mocker.patch("app.core.alerting.send_alert")
    with pytest.raises(RuntimeError, match="ord-bad"):  # reported once the rest are done
        execution_tasks._record_bracket_exits(broker)
    assert "INSERT INTO orders" in str(begin_conn.execute.call_args_list[0].args[0])
    assert begin_conn.execute.call_args_list[-1].args[1] == {"oid": "ord-good"}


def test_sync_order_status_records_bracket_exits(mocker):
    from app.tasks import execution_tasks
    mocker.patch("execution.broker.broker_enabled", return_value=True)
    broker = MagicMock()
    broker.get_clock.return_value = {"is_open": True}
    mocker.patch("execution.broker.AlpacaBroker", return_value=broker)
    mocker.patch("app.core.database.sync_engine.connect", side_effect=[
        _conn_mock(fetchall_result=[]), _conn_mock(fetchall_result=[])])
    exits = mocker.patch.object(execution_tasks, "_record_bracket_exits")
    journal = mocker.patch.object(execution_tasks, "_journal_new_sells")
    execution_tasks.sync_order_status.run()
    exits.assert_called_once_with(broker)
    journal.assert_called_once_with()


@pytest.mark.parametrize("unjournaled", [True, False])
def test_new_sells_are_journaled_right_after_the_order_sync(mocker, unjournaled):
    from app.tasks import execution_tasks
    mocker.patch("app.core.database.sync_engine.connect", return_value=_conn_mock())
    begin_conn = _conn_mock()
    mocker.patch("app.core.database.sync_engine.begin", return_value=begin_conn)
    mocker.patch("journal.builder.has_unjournaled_sells", return_value=unjournaled)
    sync = mocker.patch("journal.builder.sync_trades", return_value=1)
    execution_tasks._journal_new_sells()
    assert sync.call_args_list == ([mocker.call(begin_conn)] if unjournaled else [])


def test_journal_failure_does_not_break_the_order_sync(mocker):
    from app.tasks import execution_tasks
    mocker.patch("app.core.database.sync_engine.connect", side_effect=RuntimeError("db down"))
    execution_tasks._journal_new_sells()  # must not raise


def test_refresh_earnings_calendar_caches_blackout_hash_without_db(mocker):
    """The job only feeds the RiskGate blackout hash; the earnings_calendar
    table had no reader and is no longer written."""
    from app.tasks import execution_tasks
    mocker.patch("ingest.edgar.fetch_earnings_calendar", return_value=[
        {"symbol": "AAPL", "report_date": "2026-11-20"},
        {"symbol": "AAPL", "report_date": "2026-11-18"},
        {"symbol": "MSFT", "report_date": "2026-11-25"},
    ])
    engine = mocker.patch("app.core.database.sync_engine")
    redis = mocker.patch("app.core.redis_client.redis_client")

    execution_tasks.refresh_earnings_calendar.run()

    engine.begin.assert_not_called()
    engine.connect.assert_not_called()
    redis.hset.assert_called_once_with(
        "earnings:calendar", mapping={"AAPL": "2026-11-18", "MSFT": "2026-11-25"})
