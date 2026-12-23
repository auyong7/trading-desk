"""Monitor loop: snapshot assembly, threshold evaluation, alert dedup, breakers."""
import json
from unittest.mock import MagicMock

import pandas as pd
import pytest

ACCOUNT = {"equity": 100_000.0, "last_equity": 100_000.0, "cash": 40_000.0,
           "buying_power": 60_000.0, "trading_blocked": False, "paper": True}
POSITIONS = [
    {"symbol": "AAPL", "market_value": 40_000.0},
    {"symbol": "MSFT", "market_value": 20_000.0},
]


@pytest.fixture
def env(mocker):
    """Monitor with mocked broker, DB reads, Redis, alerting, and breakers."""
    broker = MagicMock()
    broker.get_account.return_value = dict(ACCOUNT)
    broker.get_positions.return_value = [dict(p) for p in POSITIONS]

    import numpy as np
    rng = np.random.default_rng(9)
    spy = rng.normal(0.0005, 0.01, 100)
    returns = pd.DataFrame({"SPY": spy, "AAPL": spy * 1.2 + rng.normal(0, 0.003, 100),
                            "MSFT": spy * 0.9 + rng.normal(0, 0.003, 100)})
    mocker.patch("risk.monitor._returns_frame", return_value=returns)
    mocker.patch("risk.monitor._dollar_volume_tiers",
                 return_value={"AAPL": "mega_cap", "MSFT": "mega_cap"})
    mocker.patch("risk.monitor._position_sectors",
                 return_value={"AAPL": "Information Technology",
                               "MSFT": "Health Care"})

    store = {}
    redis = MagicMock()
    redis.get.side_effect = lambda k: store.get(k)
    redis.set.side_effect = lambda k, v: store.__setitem__(k, v)
    redis.setex.side_effect = lambda k, ttl, v: store.__setitem__(k, v)
    redis.hgetall.return_value = {}
    mocker.patch("risk.monitor.redis_client", redis)
    mocker.patch("execution.circuit_breaker.redis_client", redis)

    alert = mocker.patch("risk.monitor.send_alert")
    mocker.patch("execution.circuit_breaker.send_alert")
    persist = mocker.patch("risk.monitor._persist_equity_snapshot")
    return broker, redis, store, alert, persist


def test_returns_frame_issues_a_single_query(mocker):
    from risk.monitor import _returns_frame
    conn = MagicMock()
    conn.__enter__ = MagicMock(return_value=conn)
    conn.__exit__ = MagicMock(return_value=False)
    conn.execute.return_value.fetchall.return_value = []
    mocker.patch("risk.monitor.sync_engine.connect", return_value=conn)
    _returns_frame(["AAPL", "MSFT", "SPY"])
    assert conn.execute.call_count == 1


def test_a_symbol_that_stopped_updating_does_not_empty_the_frame(mocker):
    import pandas as pd

    from analysis.returns import daily_returns_frame
    days = pd.bdate_range("2026-01-01", periods=120)
    rows = [(s, t, 100.0 + i % 7) for s, span in
            (("OLD", days[:60]), ("AAPL", days[-60:]), ("SPY", days[-60:]))
            for i, t in enumerate(span)]
    conn = MagicMock()
    conn.__enter__ = MagicMock(return_value=conn)
    conn.__exit__ = MagicMock(return_value=False)
    conn.execute.return_value.fetchall.return_value = rows
    mocker.patch("analysis.returns.sync_engine.connect", return_value=conn)
    frame = daily_returns_frame(["OLD", "AAPL", "SPY"], 60)
    assert sorted(frame.columns) == ["AAPL", "SPY"] and len(frame) == 59


def test_dollar_volume_tiers_issues_a_single_query(mocker):
    from risk.monitor import _dollar_volume_tiers
    conn = MagicMock()
    conn.__enter__ = MagicMock(return_value=conn)
    conn.__exit__ = MagicMock(return_value=False)
    conn.execute.return_value.fetchall.return_value = []
    mocker.patch("risk.monitor.sync_engine.connect", return_value=conn)
    _dollar_volume_tiers(["AAPL", "MSFT"])
    assert conn.execute.call_count == 1


def test_snapshot_contains_all_section_10_metrics(env):
    from risk.monitor import compute_risk_snapshot
    broker, *_ = env
    snapshot = compute_risk_snapshot(broker)
    for key in ["var_95_pct", "cvar_95_pct", "cvar_var_ratio", "portfolio_beta",
                "drawdown_pct", "sector_concentration_pct", "avg_correlation",
                "liquidity_risk_pct", "earnings_exposure_pct", "buying_power_pct"]:
        assert key in snapshot["metrics"], key
    assert snapshot["equity"] == 100_000.0
    assert snapshot["greeks"]["delta"] == 0.0
    # sector rollup: AAPL (IT) 40k of 100k portfolio = 40% (not breached at limit 40)
    assert snapshot["metrics"]["sector_concentration_pct"]["value"] == pytest.approx(40.0)
    assert "Information Technology" in snapshot["metrics"]["sector_concentration_pct"]["note"]


def test_snapshot_contains_buying_power_metric(env):
    from risk.monitor import compute_risk_snapshot
    broker, *_ = env
    snapshot = compute_risk_snapshot(broker)
    assert "buying_power_pct" in snapshot["metrics"]
    assert snapshot["metrics"]["buying_power_pct"]["value"] == pytest.approx(60.0)
    assert snapshot["trading_blocked"] is False


def test_low_buying_power_breaches_and_alerts(env):
    from risk import monitor
    broker, redis, store, alert, _ = env
    broker.get_account.return_value = {**ACCOUNT, "buying_power": 5_000.0}  # 5% of equity
    snapshot = monitor.run_monitor_cycle(broker)
    assert snapshot["metrics"]["buying_power_pct"]["breached"] is True
    assert "buying_power_pct" in snapshot["alerts_fired"]


def test_trading_blocked_fires_a_critical_alert(env):
    from risk import monitor
    broker, redis, store, alert, _ = env
    broker.get_account.return_value = {**ACCOUNT, "trading_blocked": True}
    snapshot = monitor.run_monitor_cycle(broker)
    assert snapshot["trading_blocked"] is True
    critical_calls = [c for c in alert.call_args_list if c.kwargs.get("level") == "critical"]
    assert any("trading_blocked" in c.args[0] for c in critical_calls)


def test_threshold_breach_flags_and_alerts_once(env, mocker):
    from risk import monitor
    broker, redis, store, alert, _ = env
    # concentrate the portfolio: one 90k position in 100k equity → >40%
    broker.get_positions.return_value = [{"symbol": "AAPL", "market_value": 90_000.0}]
    snapshot = monitor.run_monitor_cycle(broker)
    assert snapshot["metrics"]["sector_concentration_pct"]["breached"] is True
    assert "sector_concentration_pct" in snapshot["alerts_fired"]
    first_calls = alert.call_count
    # second cycle within the dedup window: no new alert for the same metric
    snapshot2 = monitor.run_monitor_cycle(broker)
    assert "sector_concentration_pct" not in snapshot2["alerts_fired"]
    assert alert.call_count == first_calls


def test_cycle_caches_snapshot_and_persists_history(env):
    from risk import monitor
    broker, redis, store, _, persist = env
    monitor.run_monitor_cycle(broker)
    cached = json.loads(store[monitor.SNAPSHOT_KEY])
    assert cached["equity"] == 100_000.0
    persist.assert_called_once()


def test_cycle_invokes_circuit_breakers(env, mocker):
    from risk import monitor
    broker, *_ = env
    daily = mocker.patch("risk.monitor.circuit_breaker.check_daily_loss")
    drawdown = mocker.patch("risk.monitor.circuit_breaker.check_drawdown")
    monitor.run_monitor_cycle(broker)
    daily.assert_called_once()
    assert drawdown.called  # also called inside compute_risk_snapshot's drawdown read


def test_cycle_computes_split_adjustment_once(env, mocker):
    from risk import monitor
    broker, *_ = env
    phantom = mocker.patch("risk.monitor.circuit_breaker.split_phantom_loss", return_value=12.5)
    daily = mocker.patch("risk.monitor.circuit_breaker.check_daily_loss")
    drawdown = mocker.patch("risk.monitor.circuit_breaker.check_drawdown")
    monitor.run_monitor_cycle(broker)
    phantom.assert_called_once_with(broker)
    assert daily.call_args.kwargs["split_adjustment"] == 12.5
    assert drawdown.call_args.kwargs["split_adjustment"] == 12.5


def test_daily_loss_breach_halts_via_monitor(env):
    from risk import monitor
    broker, redis, store, *_ = env
    broker.get_account.return_value = {**ACCOUNT, "equity": 96_000.0}  # -4% day
    snapshot = monitor.run_monitor_cycle(broker)
    assert snapshot["halted"] is not None


def test_breakers_fire_when_the_analytics_snapshot_fails(env, mocker):
    """External audit EX-5: the breakers need only the broker account, so a
    failed analytics query must not leave them unevaluated."""
    from execution import circuit_breaker
    from risk import monitor
    broker, *_ = env
    broker.get_account.return_value = {**ACCOUNT, "equity": 96_000.0}  # -4% day
    mocker.patch("risk.monitor._returns_frame", side_effect=RuntimeError("db query failed"))
    with pytest.raises(RuntimeError):
        monitor.run_monitor_cycle(broker)
    assert "daily loss" in (circuit_breaker.is_halted() or "")


def _unreadable_settings(mocker, redis):
    mocker.patch("app.core.system_settings.get_effective_setting",
                 side_effect=ValueError("could not decrypt"))
    mocker.patch("app.core.redis_client.redis_client", redis)
    return mocker.patch("app.core.alerting.send_alert")


def test_risk_monitor_task_alerts_when_broker_settings_are_unreadable(mocker):
    """External audit EX-6: this used to read as "not configured", which
    switched the breakers off without telling anyone."""
    from app.tasks import risk_tasks
    store = {}
    redis = MagicMock()
    redis.set.side_effect = lambda k, v, **kw: None if k in store else store.setdefault(k, v)
    alert = _unreadable_settings(mocker, redis)
    for _ in range(2):  # two cycles, one alert
        with pytest.raises(ValueError):
            risk_tasks.risk_monitor.run()
    alert.assert_called_once()
    assert alert.call_args.kwargs["level"] == "critical"
    assert "circuit breakers are not running" in alert.call_args.args[0]


def test_unreadable_broker_settings_alert_does_not_need_redis(mocker):
    from app.tasks import risk_tasks
    redis = MagicMock()
    redis.set.side_effect = ConnectionError("redis down")
    alert = _unreadable_settings(mocker, redis)
    with pytest.raises(ValueError):
        risk_tasks.risk_monitor.run()
    alert.assert_called_once()


def test_risk_monitor_task_skips_quietly_without_credentials(mocker):
    from app.tasks import risk_tasks
    mocker.patch("app.core.system_settings.get_effective_setting", return_value="")
    alert = mocker.patch("app.core.alerting.send_alert")
    run_cycle = mocker.patch("risk.monitor.run_monitor_cycle")
    risk_tasks.risk_monitor.run()
    run_cycle.assert_not_called()
    alert.assert_not_called()


def test_risk_task_registered():
    from app.worker import celery_app
    assert any("risk_monitor" in t for t in celery_app.tasks)
    assert "risk-monitor" in celery_app.conf.beat_schedule


def test_risk_monitor_task_skips_when_market_closed(mocker):
    from app.tasks import risk_tasks
    mocker.patch("execution.broker.broker_configured", return_value=True)
    broker = MagicMock()
    broker.get_clock.return_value = {"is_open": False}
    mocker.patch("execution.broker.AlpacaBroker", return_value=broker)
    run_cycle = mocker.patch("risk.monitor.run_monitor_cycle")
    risk_tasks.risk_monitor.run()
    run_cycle.assert_not_called()


def test_risk_monitor_task_runs_when_market_open(mocker):
    from app.tasks import risk_tasks
    mocker.patch("execution.broker.broker_configured", return_value=True)
    broker = MagicMock()
    broker.get_clock.return_value = {"is_open": True}
    mocker.patch("execution.broker.AlpacaBroker", return_value=broker)
    run_cycle = mocker.patch("risk.monitor.run_monitor_cycle",
                             return_value={"equity": 1, "metrics": {}, "halted": None})
    risk_tasks.risk_monitor.run()
    run_cycle.assert_called_once_with(broker)


def test_risk_monitor_task_alerts_on_broker_construction_failure(mocker):
    from app.tasks import risk_tasks
    mocker.patch("execution.broker.broker_configured", return_value=True)
    mocker.patch("execution.broker.AlpacaBroker", side_effect=RuntimeError("boom"))
    on_failure = mocker.patch("app.tasks.risk_tasks._on_failure")
    with pytest.raises(RuntimeError):
        risk_tasks.risk_monitor.run()
    on_failure.assert_called_once()
    assert on_failure.call_args.args[0] == "risk_monitor"


def test_risk_monitor_task_alerts_on_get_clock_failure(mocker):
    from app.tasks import risk_tasks
    mocker.patch("execution.broker.broker_configured", return_value=True)
    broker = MagicMock()
    broker.get_clock.side_effect = RuntimeError("boom")
    mocker.patch("execution.broker.AlpacaBroker", return_value=broker)
    on_failure = mocker.patch("app.tasks.risk_tasks._on_failure")
    with pytest.raises(RuntimeError):
        risk_tasks.risk_monitor.run()
    on_failure.assert_called_once()
    assert on_failure.call_args.args[0] == "risk_monitor"


# ─── external heartbeat (external audit RL-1) ────────────────────────────────

@pytest.fixture
def heartbeat(mocker):
    from app.core.config import settings
    mocker.patch.object(settings, "HEARTBEAT_URL", "https://heartbeat.example/abc")
    return mocker.patch("app.tasks.risk_tasks.httpx.get")


def _monitor_env(mocker, is_open=True):
    mocker.patch("execution.broker.broker_configured", return_value=True)
    broker = MagicMock()
    broker.get_clock.return_value = {"is_open": is_open}
    mocker.patch("execution.broker.AlpacaBroker", return_value=broker)
    return mocker.patch("risk.monitor.run_monitor_cycle",
                        return_value={"equity": 1, "metrics": {}, "halted": None})


@pytest.mark.parametrize("is_open", [True, False])
def test_successful_monitor_run_sends_a_heartbeat(mocker, heartbeat, is_open):
    from app.tasks import risk_tasks
    _monitor_env(mocker, is_open)
    risk_tasks.risk_monitor.run()
    heartbeat.assert_called_once_with("https://heartbeat.example/abc", timeout=5)


def test_failed_monitor_run_sends_no_heartbeat(mocker, heartbeat):
    from app.tasks import risk_tasks
    _monitor_env(mocker).side_effect = RuntimeError("boom")
    mocker.patch("app.tasks.risk_tasks._on_failure")
    with pytest.raises(RuntimeError):
        risk_tasks.risk_monitor.run()
    heartbeat.assert_not_called()


def test_unconfigured_broker_sends_no_heartbeat(mocker, heartbeat):
    from app.tasks import risk_tasks
    mocker.patch("execution.broker.broker_configured", return_value=False)
    risk_tasks.risk_monitor.run()
    heartbeat.assert_not_called()


def test_heartbeat_failure_does_not_fail_the_monitor(mocker, heartbeat):
    from app.tasks import risk_tasks
    _monitor_env(mocker)
    heartbeat.side_effect = RuntimeError("network down")
    risk_tasks.risk_monitor.run()


def test_no_heartbeat_without_a_url(mocker, heartbeat):
    from app.core.config import settings
    from app.tasks import risk_tasks
    mocker.patch.object(settings, "HEARTBEAT_URL", "")
    _monitor_env(mocker)
    risk_tasks.risk_monitor.run()
    heartbeat.assert_not_called()


def test_system_page_reports_the_trading_queue():
    from app.api.health import _CELERY_QUEUES
    assert "trading" in _CELERY_QUEUES


def test_monitor_follows_up_a_flatten_before_the_breakers(mocker):
    """After them, a close that just failed would be retried in the same cycle."""
    from risk import monitor
    calls = []
    for name in ("split_phantom_loss", "follow_up_flatten", "check_daily_loss", "check_drawdown"):
        mocker.patch(f"risk.monitor.circuit_breaker.{name}",
                     side_effect=lambda *a, _n=name, **k: calls.append(_n))
    mocker.patch("risk.monitor.compute_risk_snapshot", side_effect=RuntimeError("stop here"))
    with pytest.raises(RuntimeError):
        monitor.run_monitor_cycle(MagicMock())
    assert calls.index("follow_up_flatten") < calls.index("check_daily_loss")
