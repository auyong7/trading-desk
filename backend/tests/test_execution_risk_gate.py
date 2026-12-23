"""RiskGate and circuit breaker tests — Redis and DB boundaries mocked."""
import json
from unittest.mock import MagicMock

import pytest

ACCOUNT = {"equity": 100_000.0, "last_equity": 100_000.0, "buying_power": 1_000_000.0}


@pytest.fixture
def gate(mocker):
    from execution.risk_gate import RiskGate
    return RiskGate()


@pytest.fixture
def redis_mock(mocker):
    mock = MagicMock()
    mock.get.return_value = None
    mock.hget.return_value = None
    mocker.patch("execution.risk_gate.redis_client", mock)
    mocker.patch("execution.circuit_breaker.redis_client", mock)
    return mock


def _intent(**overrides):
    base = {"symbol": "AAPL", "side": "buy", "order_type": "limit",
            "notional": 5_000.0, "entry_price": 100.0}
    base.update(overrides)
    return base


# ─── individual checks ───────────────────────────────────────────────────────

def test_halt_check_blocks_when_halted(gate, redis_mock):
    redis_mock.get.return_value = json.dumps({"reason": "daily loss"})
    check = gate.check_halt()
    assert check["passed"] is False
    assert "daily loss" in check["detail"]


def test_position_size_check(gate):
    ok = gate.check_position_size(_intent(notional=5_000), ACCOUNT)
    assert ok["passed"] is True
    too_big = gate.check_position_size(_intent(notional=15_000), ACCOUNT)
    assert too_big["passed"] is False


def test_position_size_counts_the_existing_holding(gate):
    """The cap is per position: a second 9.9% order in one name must fail."""
    held = [{"symbol": "AAPL", "market_value": 9_900.0},
            {"symbol": "MSFT", "market_value": 50_000.0}]
    check = gate.check_position_size(_intent(notional=9_900), ACCOUNT, held)
    assert check["passed"] is False and "19.80%" in check["detail"]
    assert gate.check_position_size(_intent(notional=100), ACCOUNT, held)["passed"] is True


def _open_order(**overrides):
    return {"symbol": "AAPL", "side": "buy", "remaining_qty": 99.0, "limit_price": 100.0,
            **overrides}


def test_open_buys_count_as_exposure():
    from execution.risk_gate import _open_buy_exposure
    broker = MagicMock()
    broker.get_latest_price.return_value = 50.0
    orders = [
        _open_order(),
        _open_order(symbol="MSFT", limit_price=None, remaining_qty=10.0),  # market: last trade
        _open_order(side="sell"),
    ]
    assert _open_buy_exposure(orders, ACCOUNT, broker) == [
        {"symbol": "AAPL", "market_value": 9_900.0}, {"symbol": "MSFT", "market_value": 500.0}]


def test_unpriceable_open_buy_counts_at_the_position_cap():
    from execution.risk_gate import _open_buy_exposure
    broker = MagicMock()
    broker.get_latest_price.side_effect = RuntimeError("feed down")
    assert _open_buy_exposure([_open_order(limit_price=None)], ACCOUNT, broker) == [
        {"symbol": "AAPL", "market_value": 10_000.0}]


def test_check_all_applies_open_buys_to_size_sector_and_beta(gate, mocker):
    import pandas as pd
    frame = mocker.patch("execution.risk_gate._daily_returns", return_value=pd.DataFrame())
    ok = {"name": "x", "passed": True, "detail": ""}
    for name in ("check_halt", "check_earnings_blackout", "check_liquidity", "check_drawdown",
                 "check_wash_sale", "check_stop_below_price"):
        mocker.patch.object(gate, name, return_value=ok)
    sector = mocker.patch.object(gate, "check_sector_concentration", return_value=ok)
    beta = mocker.patch.object(gate, "check_portfolio_beta", return_value=ok)
    held = [{"symbol": "MSFT", "market_value": 1_000.0}]
    result = gate.check_all(_intent(notional=9_900), ACCOUNT, held,
                            open_orders=[_open_order(), _open_order(symbol="NVDA")])
    assert [c["name"] for c in result["checks"] if not c["passed"]] == ["position_size"]
    exposure = held + [{"symbol": "AAPL", "market_value": 9_900.0},
                       {"symbol": "NVDA", "market_value": 9_900.0}]
    assert sector.call_args.args[1] == exposure and beta.call_args.args[1] == exposure
    assert "NVDA" in frame.call_args.args[0]  # its beta is computed, not assumed


def test_buying_power_check(gate):
    ok = gate.check_buying_power(_intent(notional=5_000), ACCOUNT)
    assert ok["passed"] is True
    too_big = gate.check_buying_power(_intent(notional=15_000),
                                      {"buying_power": 10_000.0})
    assert too_big["passed"] is False


def test_buying_power_check_fails_closed_when_unavailable(gate):
    check = gate.check_buying_power(_intent(notional=5_000), {})
    assert check["passed"] is False
    assert "unavailable" in check["detail"]


def test_sector_check_fails_open_without_metadata(gate, mocker, db_ok):
    mocker.patch("ingest.sectors.get_sectors", return_value={})
    check = gate.check_sector_concentration(_intent(), [], ACCOUNT)
    assert check["passed"] is True
    assert "data_unavailable" in check["detail"]


def test_sector_check_blocks_concentration_breach(gate, mocker, db_ok):
    """AAPL order joins 38k of existing IT exposure → 43% > 40% limit."""
    mocker.patch("ingest.sectors.get_sectors", return_value={
        "AAPL": "Information Technology", "MSFT": "Information Technology",
        "XOM": "Energy"})
    positions = [{"symbol": "MSFT", "market_value": 38_000.0},
                 {"symbol": "XOM", "market_value": 30_000.0}]
    check = gate.check_sector_concentration(_intent(notional=5_000), positions, ACCOUNT)
    assert check["passed"] is False
    assert "Information Technology" in check["detail"]


def test_sector_check_passes_under_limit(gate, mocker, db_ok):
    mocker.patch("ingest.sectors.get_sectors", return_value={
        "AAPL": "Information Technology", "XOM": "Energy"})
    positions = [{"symbol": "XOM", "market_value": 30_000.0}]
    check = gate.check_sector_concentration(_intent(notional=5_000), positions, ACCOUNT)
    assert check["passed"] is True


def test_earnings_blackout(gate, redis_mock):
    from datetime import date, timedelta
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    redis_mock.hget.return_value = tomorrow
    check = gate.check_earnings_blackout(_intent())
    assert check["passed"] is False
    far = (date.today() + timedelta(days=10)).isoformat()
    redis_mock.hget.return_value = far
    assert gate.check_earnings_blackout(_intent())["passed"] is True
    redis_mock.hget.return_value = None
    no_data = gate.check_earnings_blackout(_intent())
    assert no_data["passed"] is True and "data_unavailable" in no_data["detail"]


def test_market_hours_limit_orders_always_allowed(gate):
    check = gate.check_market_hours(_intent(order_type="limit"))
    assert check["passed"] is True


def test_liquidity_check(gate, mocker):
    conn = MagicMock()
    conn.__enter__ = MagicMock(return_value=conn)
    conn.__exit__ = MagicMock(return_value=False)
    conn.execute.return_value.fetchone.return_value = (1_000_000,)
    mocker.patch("execution.risk_gate.sync_engine.connect", return_value=conn)
    assert gate.check_liquidity(_intent())["passed"] is True
    conn.execute.return_value.fetchone.return_value = (100_000,)
    assert gate.check_liquidity(_intent())["passed"] is False


def test_spread_check(gate, redis_mock):
    redis_mock.get.return_value = json.dumps({"bid": 100.0, "ask": 100.05})
    assert gate.check_spread(_intent(order_type="market"))["passed"] is True   # 0.05%
    redis_mock.get.return_value = json.dumps({"bid": 100.0, "ask": 101.0})
    assert gate.check_spread(_intent(order_type="market"))["passed"] is False  # ~1%
    redis_mock.get.return_value = None
    assert gate.check_spread(_intent(order_type="market"))["passed"] is False  # no quote


def test_spread_check_applies_iex_safety_margin(gate, redis_mock):
    """The live feed is IEX-only, not SIP-consolidated, and can understate
    the true spread (compliance audit 2026-09-20 #6) — a raw spread just
    under MAX_SPREAD_PCT must still fail once the safety margin is applied."""
    from execution.risk_gate import IEX_SPREAD_SAFETY_MARGIN, MAX_SPREAD_PCT
    assert IEX_SPREAD_SAFETY_MARGIN > 1  # a no-op margin would defeat the point of this check
    # raw spread ~0.4% — under the raw 0.5% cap, but 0.4% * 1.5 = 0.6% > cap
    mid = 100.0
    raw_spread_pct = MAX_SPREAD_PCT * 0.8
    half_spread = mid * raw_spread_pct / 100 / 2
    redis_mock.get.return_value = json.dumps({"bid": mid - half_spread, "ask": mid + half_spread})
    check = gate.check_spread(_intent(order_type="market"))
    assert check["passed"] is False
    assert "safety margin" in check["detail"]


def test_spread_check_fails_closed_for_market_orders_without_a_quote(gate, redis_mock):
    redis_mock.get.return_value = None
    check = gate.check_spread(_intent(order_type="market"))
    assert check["passed"] is False
    redis_mock.get.return_value = "not json"
    check = gate.check_spread(_intent(order_type="market"))
    assert check["passed"] is False


def test_spread_check_skips_limit_orders(gate, redis_mock):
    redis_mock.get.return_value = json.dumps({"bid": 100.0, "ask": 105.0})  # ~5%
    check = gate.check_spread(_intent(order_type="limit"))
    assert check["passed"] is True
    assert "skipped" in check["detail"]
    redis_mock.get.return_value = None
    assert gate.check_spread(_intent(order_type="limit"))["passed"] is True


def test_daily_returns_issues_a_single_query(mocker, db_ok):
    from execution.risk_gate import _daily_returns
    conn = MagicMock()
    conn.__enter__ = MagicMock(return_value=conn)
    conn.__exit__ = MagicMock(return_value=False)
    conn.execute.return_value.fetchall.return_value = []
    mocker.patch("execution.risk_gate.sync_engine.connect", return_value=conn)
    _daily_returns(["AAPL", "MSFT", "SPY"])
    assert conn.execute.call_count == 1


def test_beta_and_correlation_fail_open_without_history(gate, mocker, redis_mock):
    import pandas as pd
    mocker.patch("execution.risk_gate._daily_returns", return_value=pd.DataFrame())
    beta = gate.check_portfolio_beta(_intent(), [], ACCOUNT)
    assert beta["passed"] is True and "data_unavailable" in beta["detail"]
    corr = gate.check_correlation(_intent(), [{"symbol": "MSFT"}])
    assert corr["passed"] is True and "data_unavailable" in corr["detail"]


def test_checks_without_data_are_marked_not_checked(gate, mocker):
    import pandas as pd
    mocker.patch("execution.risk_gate._daily_returns", return_value=pd.DataFrame())
    beta = gate.check_portfolio_beta(_intent(), [], ACCOUNT)
    assert (beta["passed"], beta["checked"]) == (True, False)
    assert gate.check_position_size(_intent(), ACCOUNT)["checked"] is True


def test_correlation_says_when_a_holding_has_no_history(gate, mocker):
    import numpy as np
    import pandas as pd
    rng = np.random.default_rng(1)
    returns = pd.DataFrame({"AAPL": rng.normal(0, 0.01, 60), "MSFT": rng.normal(0, 0.01, 60)})
    mocker.patch("execution.risk_gate._daily_returns", return_value=returns)
    check = gate.check_correlation(_intent(), [{"symbol": "MSFT"}, {"symbol": "NEWCO"}])
    assert (check["passed"], check["checked"]) == (True, False)
    assert "NEWCO" in check["detail"]
    assert gate.check_correlation(_intent(), [{"symbol": "MSFT"}])["checked"] is True


def test_correlation_blocks_highly_correlated_position(gate, mocker):
    import numpy as np
    import pandas as pd
    rng = np.random.default_rng(1)
    base = rng.normal(0, 0.01, 60)
    returns = pd.DataFrame({"AAPL": base, "MSFT": base * 1.01})  # ~1.0 correlation
    mocker.patch("execution.risk_gate._daily_returns", return_value=returns)
    check = gate.check_correlation(_intent(), [{"symbol": "MSFT"}])
    assert check["passed"] is False


def test_wash_sale_blocks_recent_loss_symbol(gate, mocker):
    from datetime import datetime
    conn = MagicMock()
    conn.__enter__ = MagicMock(return_value=conn)
    conn.__exit__ = MagicMock(return_value=False)
    conn.execute.return_value.fetchone.return_value = (datetime(2026, 7, 1),)
    mocker.patch("execution.risk_gate.sync_engine.connect", return_value=conn)
    check = gate.check_wash_sale(_intent())
    assert check["passed"] is False and "wash sale" in check["detail"]
    # no loss exits → allowed
    conn.execute.return_value.fetchone.return_value = (None,)
    assert gate.check_wash_sale(_intent())["passed"] is True
    # sells are never wash-sale blocked
    assert gate.check_wash_sale(_intent(side="sell"))["passed"] is True


def test_wash_sale_fails_open_when_table_unavailable(gate, mocker):
    mocker.patch("execution.risk_gate.sync_engine.connect",
                 side_effect=RuntimeError("no db"))
    check = gate.check_wash_sale(_intent())
    assert check["passed"] is True and "data_unavailable" in check["detail"]


def test_check_all_aggregates(gate, mocker, redis_mock, db_ok):
    mocker.patch.object(gate, "check_liquidity",
                        return_value={"name": "liquidity", "passed": True, "detail": ""})
    mocker.patch.object(gate, "check_portfolio_beta",
                        return_value={"name": "portfolio_beta", "passed": True, "detail": ""})
    mocker.patch.object(gate, "check_correlation",
                        return_value={"name": "correlation", "passed": True, "detail": ""})
    mocker.patch.object(gate, "check_wash_sale",
                        return_value={"name": "wash_sale", "passed": True, "detail": ""})
    result = gate.check_all(_intent(), ACCOUNT, [])
    assert len(result["checks"]) == 13
    assert result["passed"] is True
    # one hard failure flips the aggregate
    mocker.patch.object(gate, "check_position_size",
                        return_value={"name": "position_size", "passed": False, "detail": ""})
    result = gate.check_all(_intent(), ACCOUNT, [])
    assert result["passed"] is False


def test_check_all_computes_returns_frame_once(gate, mocker, redis_mock, db_ok):
    import pandas as pd
    frame_calls = mocker.patch("execution.risk_gate._daily_returns",
                               return_value=pd.DataFrame())
    mocker.patch.object(gate, "check_liquidity",
                        return_value={"name": "liquidity", "passed": True, "detail": ""})
    mocker.patch.object(gate, "check_wash_sale",
                        return_value={"name": "wash_sale", "passed": True, "detail": ""})
    # non-empty positions so check_correlation doesn't short-circuit before
    # ever calling _daily_returns — otherwise this test can't distinguish
    # "computed once" from "computed twice"
    gate.check_all(_intent(), ACCOUNT, [{"symbol": "MSFT", "market_value": 1_000.0}])
    assert frame_calls.call_count == 1  # was 2 (beta + correlation each called it)


def test_market_hours_uses_broker_clock_when_provided(gate):
    broker = MagicMock()
    broker.get_clock.return_value = {"is_open": False}
    check = gate.check_market_hours(_intent(order_type="market"), broker=broker)
    assert check["passed"] is False
    broker.get_clock.assert_called_once()


def test_market_hours_falls_back_to_local_calendar_on_broker_error(gate):
    broker = MagicMock()
    broker.get_clock.side_effect = RuntimeError("unreachable")
    check = gate.check_market_hours(_intent(order_type="market"), broker=broker)
    # broker.get_clock() was attempted and raised; should fall back to local calendar
    broker.get_clock.assert_called_once()
    # detail should reflect local weekday+hours check, not broker clock
    assert "ET)" in check["detail"]  # format: "market open/closed (Day HH:MM ET)"
    assert "(broker clock)" not in check["detail"]


# ─── circuit breakers ────────────────────────────────────────────────────────

def test_daily_loss_halts(mocker):
    mock_redis = MagicMock()
    mock_redis.get.return_value = "1"  # first breach reading already pending
    mocker.patch("execution.circuit_breaker.redis_client", mock_redis)
    alert = mocker.patch("execution.circuit_breaker.send_alert")
    from execution import circuit_breaker
    assert circuit_breaker.check_daily_loss(
        {"equity": 96_500.0, "last_equity": 100_000.0}) is True
    assert circuit_breaker.SESSION_HALT_KEY in {c.args[0] for c in mock_redis.setex.call_args_list}
    alert.assert_called_once()
    assert circuit_breaker.check_daily_loss(
        {"equity": 99_000.0, "last_equity": 100_000.0}) is False


def test_drawdown_halts_and_tracks_peak(mocker):
    store = {}
    mock_redis = MagicMock()
    mock_redis.get.side_effect = lambda k: store.get(k)
    mock_redis.set.side_effect = lambda k, v: store.__setitem__(k, v)
    mocker.patch("execution.circuit_breaker.redis_client", mock_redis)
    mocker.patch("execution.circuit_breaker.send_alert")
    from execution import circuit_breaker
    assert circuit_breaker.check_drawdown({"equity": 100_000.0}) is False  # sets peak
    assert store[circuit_breaker.EQUITY_PEAK_KEY] == "100000.0"
    assert circuit_breaker.check_drawdown({"equity": 90_000.0}) is False   # -10%
    assert circuit_breaker.check_drawdown({"equity": 84_000.0}) is True    # -16% → halt


def test_reset_equity_peak_clears_the_tracked_peak(mocker):
    mock_redis = MagicMock()
    mocker.patch("execution.circuit_breaker.redis_client", mock_redis)
    from execution import circuit_breaker
    circuit_breaker.reset_equity_peak({})
    mock_redis.delete.assert_called_once_with(circuit_breaker.EQUITY_PEAK_KEY)


def test_halt_and_flatten_without_broker_only_halts(mocker):
    mock_redis = MagicMock()
    mocker.patch("execution.circuit_breaker.redis_client", mock_redis)
    alert = mocker.patch("execution.circuit_breaker.send_alert")
    from execution import circuit_breaker
    circuit_breaker.halt_and_flatten("test breach")
    alert.assert_called_once()  # only the halt alert, no flatten attempted


def test_halt_and_flatten_closes_positions_when_broker_given(mocker):
    mock_redis = MagicMock()
    mock_redis.get.return_value = None
    mocker.patch("execution.circuit_breaker.redis_client", mock_redis)
    mocker.patch("execution.circuit_breaker.send_alert")
    from execution import circuit_breaker
    broker = MagicMock()
    broker.close_all_positions.return_value = []
    circuit_breaker.halt_and_flatten("test breach", broker=broker)
    broker.close_all_positions.assert_called_once()


def test_halt_and_flatten_alerts_critically_if_close_fails(mocker):
    mock_redis = MagicMock()
    mock_redis.get.return_value = None
    mocker.patch("execution.circuit_breaker.redis_client", mock_redis)
    alert = mocker.patch("execution.circuit_breaker.send_alert")
    from execution import circuit_breaker
    broker = MagicMock()
    broker.close_all_positions.side_effect = RuntimeError("broker unreachable")
    circuit_breaker.halt_and_flatten("test breach", broker=broker)
    # filtered on the failure message too, not just level: halt() itself also
    # alerts at level="critical" by default, so a bare level filter would
    # (incorrectly) also match that unrelated halt notice.
    critical_calls = [c for c in alert.call_args_list
                       if c.kwargs.get("level") == "critical"
                       and "flattening positions failed" in c.args[0]]
    assert len(critical_calls) == 1
    assert "flattening positions failed" in critical_calls[0].args[0]


def test_daily_loss_does_not_flatten_on_a_single_breach_reading(mocker):
    """Flattening is debounced (compliance audit 2026-09-20 P2-1): a single
    breach reading halts but must not close positions on its own — only a
    second consecutive confirming reading does."""
    store = {}
    mock_redis = MagicMock()
    mock_redis.get.side_effect = lambda k: store.get(k)
    mock_redis.setex.side_effect = lambda k, ttl, v: store.__setitem__(k, v)
    mock_redis.set.side_effect = lambda k, v: store.__setitem__(k, v)
    mocker.patch("execution.circuit_breaker.redis_client", mock_redis)
    mocker.patch("execution.circuit_breaker.send_alert")
    from execution import circuit_breaker
    broker = MagicMock()
    broker.close_all_positions.return_value = []
    assert circuit_breaker.check_daily_loss(
        {"equity": 96_500.0, "last_equity": 100_000.0}, broker=broker) is True
    broker.close_all_positions.assert_not_called()
    assert circuit_breaker.is_halted() is not None  # still halted immediately


def test_daily_loss_flattens_on_second_consecutive_breach_reading(mocker):
    store = {}
    mock_redis = MagicMock()
    mock_redis.get.side_effect = lambda k: store.get(k)
    mock_redis.setex.side_effect = lambda k, ttl, v: store.__setitem__(k, v)
    mock_redis.set.side_effect = lambda k, v: store.__setitem__(k, v)
    mock_redis.delete.side_effect = lambda k: store.pop(k, None)
    mocker.patch("execution.circuit_breaker.redis_client", mock_redis)
    mocker.patch("execution.circuit_breaker.send_alert")
    from execution import circuit_breaker
    broker = MagicMock()
    broker.close_all_positions.return_value = []
    account = {"equity": 96_500.0, "last_equity": 100_000.0}
    circuit_breaker.check_daily_loss(account, broker=broker)          # 1st reading — arms only
    assert circuit_breaker.check_daily_loss(account, broker=broker) is True  # 2nd — confirms
    broker.close_all_positions.assert_called_once()


def test_drawdown_does_not_flatten_on_a_single_breach_reading(mocker):
    store = {}
    mock_redis = MagicMock()
    mock_redis.get.side_effect = lambda k: store.get(k)
    mock_redis.setex.side_effect = lambda k, ttl, v: store.__setitem__(k, v)
    mock_redis.set.side_effect = lambda k, v: store.__setitem__(k, v)
    mocker.patch("execution.circuit_breaker.redis_client", mock_redis)
    mocker.patch("execution.circuit_breaker.send_alert")
    from execution import circuit_breaker
    broker = MagicMock()
    broker.close_all_positions.return_value = []
    circuit_breaker.check_drawdown({"equity": 100_000.0}, broker=broker)  # sets peak
    circuit_breaker.check_drawdown({"equity": 90_000.0}, broker=broker)   # -10%, no breach
    assert circuit_breaker.check_drawdown({"equity": 84_000.0}, broker=broker) is True  # -16%, 1st reading
    broker.close_all_positions.assert_not_called()


def test_drawdown_flattens_on_second_consecutive_breach_reading(mocker):
    store = {}
    mock_redis = MagicMock()
    mock_redis.get.side_effect = lambda k: store.get(k)
    mock_redis.setex.side_effect = lambda k, ttl, v: store.__setitem__(k, v)
    mock_redis.set.side_effect = lambda k, v: store.__setitem__(k, v)
    mock_redis.delete.side_effect = lambda k: store.pop(k, None)
    mocker.patch("execution.circuit_breaker.redis_client", mock_redis)
    mocker.patch("execution.circuit_breaker.send_alert")
    from execution import circuit_breaker
    broker = MagicMock()
    broker.close_all_positions.return_value = []
    circuit_breaker.check_drawdown({"equity": 100_000.0}, broker=broker)  # sets peak
    circuit_breaker.check_drawdown({"equity": 84_000.0}, broker=broker)   # -16%, 1st reading
    assert circuit_breaker.check_drawdown({"equity": 84_000.0}, broker=broker) is True  # 2nd
    broker.close_all_positions.assert_called_once()


def test_daily_loss_and_drawdown_debounce_independently(mocker):
    """Each breach type gets its own two-reading confirmation — a single
    daily-loss reading must not "use up" the drawdown breach's pending
    confirmation, or vice versa."""
    store = {}
    mock_redis = MagicMock()
    mock_redis.get.side_effect = lambda k: store.get(k)
    mock_redis.setex.side_effect = lambda k, ttl, v: store.__setitem__(k, v)
    mock_redis.set.side_effect = lambda k, v: store.__setitem__(k, v)
    mock_redis.delete.side_effect = lambda k: store.pop(k, None)
    mocker.patch("execution.circuit_breaker.redis_client", mock_redis)
    mocker.patch("execution.circuit_breaker.send_alert")
    from execution import circuit_breaker
    broker = MagicMock()
    broker.close_all_positions.return_value = []
    circuit_breaker.check_drawdown({"equity": 100_000.0}, broker=broker)  # sets peak
    circuit_breaker.check_drawdown({"equity": 84_000.0}, broker=broker)   # drawdown 1st reading
    circuit_breaker.check_daily_loss(
        {"equity": 96_500.0, "last_equity": 100_000.0}, broker=broker)    # daily-loss 1st reading
    broker.close_all_positions.assert_not_called()
    circuit_breaker.check_drawdown({"equity": 84_000.0}, broker=broker)   # drawdown 2nd — confirms
    broker.close_all_positions.assert_called_once()


def test_halt_and_flatten_does_not_repeat_close_all_within_the_dedup_window(mocker):
    store = {}
    mock_redis = MagicMock()
    mock_redis.get.side_effect = lambda k: store.get(k)
    mock_redis.setex.side_effect = lambda k, ttl, v: store.__setitem__(k, v)
    mock_redis.set.side_effect = lambda k, v: store.__setitem__(k, v)
    mocker.patch("execution.circuit_breaker.redis_client", mock_redis)
    mocker.patch("execution.circuit_breaker.send_alert")
    from execution import circuit_breaker
    broker = MagicMock()
    broker.close_all_positions.return_value = []
    circuit_breaker.halt_and_flatten("breach 1", broker=broker)
    circuit_breaker.halt_and_flatten("breach 2 (same episode)", broker=broker)
    broker.close_all_positions.assert_called_once()


def test_clear_halt_resets_the_flatten_marker_for_the_next_breach(mocker):
    store = {}
    mock_redis = MagicMock()
    mock_redis.get.side_effect = lambda k: store.get(k)
    mock_redis.setex.side_effect = lambda k, ttl, v: store.__setitem__(k, v)
    mock_redis.set.side_effect = lambda k, v: store.__setitem__(k, v)
    mock_redis.delete.side_effect = lambda k: store.pop(k, None)
    mocker.patch("execution.circuit_breaker.redis_client", mock_redis)
    mocker.patch("execution.circuit_breaker.send_alert")
    from execution import circuit_breaker
    broker = MagicMock()
    broker.close_all_positions.return_value = []
    circuit_breaker.halt_and_flatten("breach 1", broker=broker)
    circuit_breaker.clear_halt()
    circuit_breaker.halt_and_flatten("breach 2 (new episode after clear)", broker=broker)
    assert broker.close_all_positions.call_count == 2


def _ttl_redis(mocker):
    """Redis stand-in that keeps each key's TTL; expire() drops the keys that have one."""
    store, ttls = {}, {}
    mock_redis = MagicMock()

    def _set(k, v):
        store[k] = v
        ttls.pop(k, None)

    def _setex(k, ttl, v):
        store[k] = v
        ttls[k] = ttl

    def expire():
        for k in list(ttls):
            store.pop(k, None)
        ttls.clear()

    mock_redis.get.side_effect = lambda k: store.get(k)
    mock_redis.set.side_effect = _set
    mock_redis.setex.side_effect = _setex
    mock_redis.delete.side_effect = lambda k: (store.pop(k, None), ttls.pop(k, None))
    mocker.patch("execution.circuit_breaker.redis_client", mock_redis)
    mocker.patch("execution.circuit_breaker.send_alert")
    return expire


def test_manual_halt_survives_a_later_daily_loss_halt(mocker):
    """External audit EX-4: the daily-loss halt's overnight expiry must not
    end a halt that was meant to wait for a person."""
    expire = _ttl_redis(mocker)
    from execution import circuit_breaker
    circuit_breaker.halt("close-all issued", level="warning")
    circuit_breaker.check_daily_loss({"equity": 96_500.0, "last_equity": 100_000.0})
    expire()  # 00:05 ET
    assert circuit_breaker.is_halted() == "close-all issued"


def test_daily_loss_halt_alone_still_expires_overnight(mocker):
    expire = _ttl_redis(mocker)
    from execution import circuit_breaker
    circuit_breaker.check_daily_loss({"equity": 96_500.0, "last_equity": 100_000.0})
    assert "daily loss" in circuit_breaker.is_halted()
    expire()
    assert circuit_breaker.is_halted() is None


def test_clear_halt_clears_manual_and_daily_loss_halts(mocker):
    _ttl_redis(mocker)
    from execution import circuit_breaker
    circuit_breaker.halt("manual halt via API", level="warning")
    circuit_breaker.check_daily_loss({"equity": 96_500.0, "last_equity": 100_000.0})
    circuit_breaker.clear_halt()
    assert circuit_breaker.is_halted() is None


# ─── stop vs live price (AAOI 2026-11-25: stop above the open → instant stop-out) ──

def test_stop_below_price_blocks_when_market_already_at_or_below_stop(gate):
    broker = MagicMock()
    broker.get_latest_price.return_value = 34.60
    check = gate.check_stop_below_price(_intent(stop_loss=34.80), broker=broker)
    assert check["passed"] is False
    assert "34.60" in check["detail"] and "34.80" in check["detail"]
    broker.get_latest_price.return_value = 34.80
    assert gate.check_stop_below_price(_intent(stop_loss=34.80), broker=broker)["passed"] is False


def test_stop_below_price_passes_when_market_above_stop(gate):
    broker = MagicMock()
    broker.get_latest_price.return_value = 38.00
    check = gate.check_stop_below_price(_intent(stop_loss=34.80), broker=broker)
    assert check["passed"] is True
    broker.get_latest_price.assert_called_once_with("AAPL")


def test_stop_below_price_fails_closed_when_price_unavailable(gate):
    broker = MagicMock()
    broker.get_latest_price.side_effect = RuntimeError("data api down")
    check = gate.check_stop_below_price(_intent(stop_loss=34.80), broker=broker)
    assert check["passed"] is False
    assert "unavailable" in check["detail"]


def test_stop_below_price_skipped_without_broker_or_stop(gate):
    assert gate.check_stop_below_price(_intent(stop_loss=34.80))["passed"] is True
    broker = MagicMock()
    assert gate.check_stop_below_price(_intent(), broker=broker)["passed"] is True
    broker.get_latest_price.assert_not_called()


def test_limit_far_above_price_blocks_buy(gate):
    broker = MagicMock()
    broker.get_latest_price.return_value = 34.60
    check = gate.check_stop_below_price(_intent(limit_price=38.20), broker=broker)
    assert check["passed"] is False
    assert "38.20" in check["detail"] and "above" in check["detail"]


def test_limit_within_band_of_price_passes(gate):
    broker = MagicMock()
    broker.get_latest_price.return_value = 34.60
    check = gate.check_stop_below_price(_intent(limit_price=35.00, stop_loss=33.00),
                                        broker=broker)
    assert check["passed"] is True


def test_limit_check_fails_closed_when_price_unavailable(gate):
    broker = MagicMock()
    broker.get_latest_price.side_effect = RuntimeError("data api down")
    check = gate.check_stop_below_price(_intent(limit_price=38.20), broker=broker)
    assert check["passed"] is False
    assert "unavailable" in check["detail"]


def test_limit_check_ignores_sells(gate):
    broker = MagicMock()
    check = gate.check_stop_below_price(_intent(side="sell", limit_price=38.20), broker=broker)
    assert check["passed"] is True
    broker.get_latest_price.assert_not_called()


def test_limit_exactly_at_max_above_price_passes(gate):
    broker = MagicMock()
    broker.get_latest_price.return_value = 100.0
    assert gate.check_stop_below_price(_intent(limit_price=103.0), broker=broker)["passed"] is True
    check = gate.check_stop_below_price(_intent(limit_price=103.01), broker=broker)
    assert check["passed"] is False
    assert "above" in check["detail"]


def test_limit_below_price_passes(gate):
    broker = MagicMock()
    broker.get_latest_price.return_value = 100.0
    check = gate.check_stop_below_price(_intent(limit_price=95.0), broker=broker)
    assert check["passed"] is True
    broker.get_latest_price.assert_called_once_with("AAPL")


# ─── split phantom-loss guard (SNDK 2026-11-20) ─────────────────────────────

def _split_broker(market_value=530.0, booked=()):
    broker = MagicMock()
    broker.get_positions.return_value = [
        {"symbol": "SNDK", "market_value": market_value},
        {"symbol": "AAPL", "market_value": 10_000.0}]
    broker.split_activity_symbols.return_value = set(booked)
    broker.close_all_positions.return_value = []
    return broker


def test_unbooked_split_adds_back_phantom_loss(mocker):
    mocker.patch("execution.circuit_breaker._recent_splits", return_value={"SNDK": [8.0]})
    mocker.patch("execution.circuit_breaker.redis_client", MagicMock())
    alert = mocker.patch("execution.circuit_breaker.send_alert")
    from execution import circuit_breaker
    # 6 pre-split shares marked at the post-split ~$88 → really worth 8x
    assert circuit_breaker.split_phantom_loss(_split_broker()) == 530.0 * 7
    alert.assert_called_once()
    assert "SNDK" in alert.call_args.args[0]


def test_booked_split_needs_no_adjustment(mocker):
    mocker.patch("execution.circuit_breaker._recent_splits", return_value={"SNDK": [8.0]})
    mocker.patch("execution.circuit_breaker.redis_client", MagicMock())
    from execution import circuit_breaker
    assert circuit_breaker.split_phantom_loss(_split_broker(booked={"SNDK"})) == 0.0


def test_no_recent_splits_skips_broker_calls(mocker):
    mocker.patch("execution.circuit_breaker._recent_splits", return_value={})
    from execution import circuit_breaker
    broker = _split_broker()
    assert circuit_breaker.split_phantom_loss(broker) == 0.0
    broker.get_positions.assert_not_called()


def test_split_adjustment_fails_open(mocker):
    mocker.patch("execution.circuit_breaker._recent_splits", side_effect=RuntimeError("db down"))
    mocker.patch("execution.circuit_breaker.redis_client").set.side_effect = [True, None]
    alert = mocker.patch("execution.circuit_breaker.send_alert")
    from execution import circuit_breaker
    for _ in range(2):
        assert circuit_breaker.split_phantom_loss(_split_broker()) == 0.0
    alert.assert_called_once()  # at most hourly


def test_daily_loss_ignores_phantom_split_loss(mocker):
    """The 11-20 replay: -4.3% raw, ~-0.15% once the unbooked split is added back."""
    mocker.patch("execution.circuit_breaker._recent_splits", return_value={"SNDK": [8.0]})
    store = {}
    mock_redis = MagicMock()
    mock_redis.get.side_effect = lambda k: store.get(k)
    mocker.patch("execution.circuit_breaker.redis_client", mock_redis)
    mocker.patch("execution.circuit_breaker.send_alert")
    from execution import circuit_breaker
    broker = _split_broker(market_value=530.0)
    account = {"equity": 91_946.0, "last_equity": 96_089.0}
    assert circuit_breaker.check_daily_loss(account, broker=broker) is False
    assert circuit_breaker.check_daily_loss(account, broker=broker) is False
    broker.close_all_positions.assert_not_called()


def test_drawdown_uses_split_adjusted_equity(mocker):
    mocker.patch("execution.circuit_breaker._recent_splits", return_value={"SNDK": [8.0]})
    store = {"exec:equity_peak": "100000.0"}
    mock_redis = MagicMock()
    mock_redis.get.side_effect = lambda k: store.get(k)
    mocker.patch("execution.circuit_breaker.redis_client", mock_redis)
    mocker.patch("execution.circuit_breaker.send_alert")
    from execution import circuit_breaker
    # raw 84k = -16%; +7 x 1,000 phantom → 91k = -9%
    assert circuit_breaker.check_drawdown(
        {"equity": 84_000.0}, broker=_split_broker(market_value=1_000.0)) is False


def test_reverse_split_removes_phantom_gain(mocker):
    # 1:10 reverse split unbooked: 10x pre-split shares marked at the 10x price
    mocker.patch("execution.circuit_breaker._recent_splits", return_value={"SNDK": [0.1]})
    mocker.patch("execution.circuit_breaker.redis_client", MagicMock())
    alert = mocker.patch("execution.circuit_breaker.send_alert")
    from execution import circuit_breaker
    assert circuit_breaker.split_phantom_loss(
        _split_broker(market_value=5_000.0)) == pytest.approx(-4_500.0)
    msg = alert.call_args.args[0]
    assert "1:10 reverse split" in msg and "remove $4,500.00 of phantom gain" in msg


def test_odd_reverse_split_alert_uses_exact_ratio(mocker):
    mocker.patch("execution.circuit_breaker._recent_splits", return_value={"SNDK": [3 / 10]})
    mocker.patch("execution.circuit_breaker.redis_client", MagicMock())
    alert = mocker.patch("execution.circuit_breaker.send_alert")
    from execution import circuit_breaker
    circuit_breaker.split_phantom_loss(_split_broker())
    assert "3:10 reverse split" in alert.call_args.args[0]


def test_two_splits_in_window_compound(mocker):
    mocker.patch("execution.circuit_breaker._recent_splits", return_value={"SNDK": [2.0, 4.0]})
    mocker.patch("execution.circuit_breaker.redis_client", MagicMock())
    mocker.patch("execution.circuit_breaker.send_alert")
    from execution import circuit_breaker
    assert circuit_breaker.split_phantom_loss(_split_broker(market_value=100.0)) == 100.0 * 7


def test_precomputed_split_adjustment_skips_lookup(mocker):
    lookup = mocker.patch("execution.circuit_breaker._recent_splits")
    store = {"exec:equity_peak": "100000.0"}
    mock_redis = MagicMock()
    mock_redis.get.side_effect = lambda k: store.get(k)
    mocker.patch("execution.circuit_breaker.redis_client", mock_redis)
    from execution import circuit_breaker
    broker = _split_broker()
    assert circuit_breaker.check_daily_loss(
        {"equity": 91_946.0, "last_equity": 96_089.0}, broker=broker,
        split_adjustment=3_710.0) is False
    assert circuit_breaker.check_drawdown(
        {"equity": 84_000.0}, broker=broker, split_adjustment=7_000.0) is False
    lookup.assert_not_called()


# ─── breaker state is per broker account (external audit EX-7) ───────────────

PAPER = {"account_id": "acct-paper", "paper": True}
LIVE = {"account_id": "acct-live", "paper": False}


def test_paper_equity_peak_does_not_read_as_a_live_drawdown(mocker):
    _ttl_redis(mocker)
    from execution import circuit_breaker
    broker = MagicMock()
    circuit_breaker.check_drawdown({**PAPER, "equity": 100_000.0}, broker=broker)
    for _ in range(2):
        assert circuit_breaker.check_drawdown({**LIVE, "equity": 20_000.0}, broker=broker) is False
    broker.close_all_positions.assert_not_called()
    assert circuit_breaker.is_halted() is None
    # the paper peak is still there when switching back
    assert circuit_breaker.check_drawdown({**PAPER, "equity": 84_000.0}, broker=broker) is True


def test_peak_saved_before_the_per_account_key_carries_over_to_paper_only(mocker):
    _ttl_redis(mocker)
    from execution import circuit_breaker
    circuit_breaker.redis_client.set("exec:equity_peak", "100000.0")
    assert circuit_breaker.equity_peak(LIVE) is None
    assert circuit_breaker.equity_peak(PAPER) == 100_000.0
    # claimed by that account: a second paper account starts fresh
    assert circuit_breaker.equity_peak({**PAPER, "account_id": "other"}) is None


def test_paper_breach_reading_does_not_confirm_a_live_flatten(mocker):
    _ttl_redis(mocker)
    from execution import circuit_breaker
    broker = MagicMock()
    breach = {"equity": 96_500.0, "last_equity": 100_000.0}
    circuit_breaker.check_daily_loss({**PAPER, **breach}, broker=broker)
    circuit_breaker.check_daily_loss({**LIVE, **breach}, broker=broker)
    broker.close_all_positions.assert_not_called()


def test_paper_flatten_does_not_suppress_a_live_flatten(mocker):
    _ttl_redis(mocker)
    from execution import circuit_breaker
    paper, live = MagicMock(), MagicMock()
    paper.close_all_positions.return_value = live.close_all_positions.return_value = []
    breach = {"equity": 96_500.0, "last_equity": 100_000.0}
    for account, broker in ((PAPER, paper), (LIVE, live)):
        for _ in range(2):
            circuit_breaker.check_daily_loss({**account, **breach}, broker=broker)
        broker.close_all_positions.assert_called_once()


# ─── flatten confirmation and follow-up (external audit EX-12, EX-13) ────────

BREACH = {**PAPER, "equity": 96_500.0, "last_equity": 100_000.0}
NORMAL = {**PAPER, "equity": 99_500.0, "last_equity": 100_000.0}


class _Book:
    """Broker stand-in: close_all_positions() accepts a close for every held
    symbol except `refuse`; fill() completes the accepted ones."""
    paper = True

    def __init__(self, *symbols, refuse=()):
        self.held, self.refuse, self.accepted = set(symbols), set(refuse), set()
        self.orders, self.calls, self.error = [], 0, None

    def get_positions(self):
        return [{"symbol": s} for s in sorted(self.held)]

    def list_open_orders(self):
        return self.orders

    def close_all_positions(self):
        self.calls += 1
        if self.error:
            raise self.error
        self.accepted = self.held - self.refuse
        return [{"symbol": s, "broker_order_id": s} for s in sorted(self.accepted)]

    def fill(self):
        self.held -= self.accepted


@pytest.fixture
def breaker(mocker):
    from execution import circuit_breaker
    _ttl_redis(mocker)
    mocker.patch("execution.executor.record_close_orders")
    return circuit_breaker


def _alerts(breaker, text):
    return [c.args[0] for c in breaker.send_alert.call_args_list if text in c.args[0]]


def test_a_normal_reading_between_two_breaches_prevents_the_flatten(breaker):
    book = _Book("AAPL")
    for account in (BREACH, NORMAL, BREACH):
        breaker.check_daily_loss(account, broker=book)
    assert book.calls == 0
    breaker.check_daily_loss(BREACH, broker=book)
    assert book.calls == 1


def test_a_normal_drawdown_reading_also_resets_the_confirmation(breaker):
    book = _Book("AAPL")
    for equity in (100_000.0, 84_000.0, 95_000.0, 84_000.0):
        breaker.check_drawdown({**PAPER, "equity": equity}, broker=book)
    assert book.calls == 0


def test_pre_trade_checks_halt_but_do_not_count_as_a_reading(breaker, gate):
    book = _Book("AAPL")
    breaker.check_drawdown({**PAPER, "equity": 100_000.0}, broker=book)
    low = {**PAPER, "equity": 84_000.0}
    for _ in range(2):
        assert gate.check_drawdown(low, broker=book)["passed"] is False
    assert breaker.is_halted()
    breaker.check_drawdown(low, broker=book)  # the monitor's first reading
    assert book.calls == 0
    gate.check_drawdown({**PAPER, "equity": 95_000.0}, broker=book)  # nor does a normal one
    breaker.check_drawdown(low, broker=book)
    assert book.calls == 1


def _flatten(breaker, book):
    for _ in range(2):
        breaker.check_daily_loss(BREACH, broker=book)


def test_failed_close_is_retried_on_the_next_cycle(breaker):
    book = _Book("AAPL")
    book.error = RuntimeError("broker unreachable")
    _flatten(breaker, book)
    assert book.calls == 1 and _alerts(breaker, "flattening positions failed")
    book.error = None
    breaker.follow_up_flatten(NORMAL, book)  # even though equity has recovered
    assert book.calls == 2


def test_refused_symbols_are_reported_and_retried(breaker):
    book = _Book("AAPL", "MSFT", refuse=["MSFT"])
    _flatten(breaker, book)
    assert any("MSFT" in m and "AAPL" not in m for m in _alerts(breaker, "did not accept"))
    book.fill()
    book.refuse = set()
    breaker.follow_up_flatten(BREACH, book)
    assert book.calls == 2


def test_follow_up_waits_while_accepted_closes_are_filling(breaker):
    book = _Book("AAPL")
    _flatten(breaker, book)
    breaker.follow_up_flatten(BREACH, book)
    breaker.check_daily_loss(BREACH, broker=book)
    assert book.calls == 1


def test_follow_up_retries_when_an_accepted_close_never_fills(breaker):
    book = _Book("AAPL")
    _flatten(breaker, book)
    breaker.redis_client.delete(breaker.FLATTEN_MARKER_KEY)  # its time ran out
    breaker.follow_up_flatten(BREACH, book)
    assert book.calls == 2


def test_flatten_ends_once_the_book_is_confirmed_flat(breaker):
    book = _Book("AAPL")
    _flatten(breaker, book)
    book.fill()
    breaker.follow_up_flatten(BREACH, book)
    assert len(_alerts(breaker, "flatten complete")) == 1
    book.held = {"MSFT"}  # opened by hand later
    breaker.follow_up_flatten(NORMAL, book)
    assert book.calls == 1 and len(_alerts(breaker, "flatten complete")) == 1


def test_a_working_order_means_the_book_is_not_flat(breaker):
    book = _Book("AAPL")
    _flatten(breaker, book)
    book.fill()
    book.orders = [{"symbol": "NVDA", "side": "buy"}]
    breaker.follow_up_flatten(BREACH, book)
    assert not _alerts(breaker, "flatten complete")


def test_continued_breach_on_a_flat_book_does_nothing(breaker):
    book = _Book()
    for _ in range(4):
        breaker.follow_up_flatten(BREACH, book)
        breaker.check_daily_loss(BREACH, broker=book)
    assert book.calls == 0 and not _alerts(breaker, "flatten complete")


def test_clearing_the_halt_stops_the_follow_up(breaker):
    book = _Book("AAPL")
    book.error = RuntimeError("down")
    _flatten(breaker, book)
    breaker.clear_halt()
    breaker.follow_up_flatten(BREACH, book)
    assert book.calls == 1


def test_follow_up_ignores_another_accounts_flatten(breaker):
    book = _Book("AAPL")
    book.error = RuntimeError("down")
    _flatten(breaker, book)
    live = _Book("TSLA")
    breaker.follow_up_flatten({**BREACH, **LIVE}, live)
    assert live.calls == 0


def test_follow_up_failure_alerts_and_does_not_stop_the_monitor(breaker, mocker):
    book = _Book("AAPL")
    _flatten(breaker, book)
    mocker.patch.object(book, "get_positions", side_effect=RuntimeError("down"))
    breaker.follow_up_flatten(BREACH, book)
    assert _alerts(breaker, "could not be confirmed")


def test_reset_equity_peak_only_resets_the_given_account(mocker):
    _ttl_redis(mocker)
    from execution import circuit_breaker
    circuit_breaker.check_drawdown({**PAPER, "equity": 100_000.0})
    circuit_breaker.check_drawdown({**LIVE, "equity": 20_000.0})
    circuit_breaker.reset_equity_peak(LIVE)
    assert circuit_breaker.equity_peak(LIVE) is None
    assert circuit_breaker.equity_peak(PAPER) == 100_000.0


def test_wash_sale_check_ignores_the_other_mode(gate, mocker):
    conn = MagicMock()
    conn.__enter__ = MagicMock(return_value=conn)
    conn.__exit__ = MagicMock(return_value=False)
    conn.execute.return_value.fetchone.return_value = (None,)
    mocker.patch("execution.risk_gate.sync_engine.connect", return_value=conn)
    gate.check_wash_sale(_intent(), LIVE)
    sql, params = conn.execute.call_args.args
    assert "paper = :paper" in str(sql) and params["paper"] is False
    assert "superseded_at IS NULL" in str(sql)
