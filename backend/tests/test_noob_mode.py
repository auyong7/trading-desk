"""Tests for NoobModeConfig model and storage."""
import json
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.auth import hash_password
from app.core.config import settings
from app.core.database import sync_engine
from app.models.noob_mode import NoobModeConfig
from app.models.order import Order
from app.models.user import User
from execution.noob_tiers import NOOB_TIERS, fits_under_cap, get_tier


def test_create_and_read_noob_mode_config(db_ok, _isolated_noob_configs):
    """Test that NoobModeConfig can be created and read."""
    email = f"noob-test-{uuid.uuid4().hex[:8]}@example.com"
    with Session(sync_engine) as session:
        # Create a user
        user = User(email=email, hashed_password=hash_password("secret123"))
        session.add(user)
        session.commit()
        session.refresh(user)

        # Create a NoobModeConfig for the user
        config = NoobModeConfig(
            user_id=user.id,
            enabled=True,
            amount_usd=Decimal("1000.00"),
            risk_tier="medium",
            horizon="week",
        )
        session.add(config)
        session.commit()
        session.refresh(config)

        # Verify the config was stored correctly
        assert config.id is not None
        assert config.user_id == user.id
        assert config.enabled is True
        assert config.amount_usd == Decimal("1000.00")
        assert config.risk_tier == "medium"
        assert config.horizon == "week"
        assert config.paused_until is None
        assert config.created_at is not None
        assert config.updated_at is not None


def test_noob_mode_config_unique_constraint_on_user_id(db_ok, _isolated_noob_configs):
    """Test that the unique constraint on user_id is enforced."""
    email = f"noob-unique-test-{uuid.uuid4().hex[:8]}@example.com"
    with Session(sync_engine) as session:
        # Create a user
        user = User(email=email, hashed_password=hash_password("secret123"))
        session.add(user)
        session.commit()
        session.refresh(user)

        # Create a NoobModeConfig for the user
        config1 = NoobModeConfig(
            user_id=user.id,
            enabled=True,
            amount_usd=Decimal("1000.00"),
            risk_tier="low",
            horizon="day",
        )
        session.add(config1)
        session.commit()

        # Try to create another config for the same user — should fail
        config2 = NoobModeConfig(
            user_id=user.id,
            enabled=False,
            amount_usd=Decimal("500.00"),
            risk_tier="high",
            horizon="month",
        )
        session.add(config2)

        try:
            session.commit()
            assert False, "Expected IntegrityError due to unique constraint violation"
        except IntegrityError:
            session.rollback()


def test_noob_mode_config_all_fields(db_ok, _isolated_noob_configs):
    """Test that all fields can be set and retrieved correctly."""
    from datetime import datetime

    email = f"noob-full-test-{uuid.uuid4().hex[:8]}@example.com"
    pause_time = datetime.now(tz=None).replace(microsecond=0)

    with Session(sync_engine) as session:
        # Create a user
        user = User(email=email, hashed_password=hash_password("secret123"))
        session.add(user)
        session.commit()
        session.refresh(user)

        # Create a NoobModeConfig with all fields
        config = NoobModeConfig(
            user_id=user.id,
            enabled=True,
            amount_usd=Decimal("5000.50"),
            risk_tier="high",
            horizon="month",
            paused_until=pause_time,
        )
        session.add(config)
        session.commit()
        session.refresh(config)

        # Read it back and verify all fields
        config_read = session.query(NoobModeConfig).filter_by(user_id=user.id).first()
        assert config_read is not None
        assert config_read.id == config.id
        assert config_read.user_id == user.id
        assert config_read.enabled is True
        assert config_read.amount_usd == Decimal("5000.50")
        assert config_read.risk_tier == "high"
        assert config_read.horizon == "month"
        assert config_read.paused_until is not None
        assert config_read.created_at is not None
        assert config_read.updated_at is not None


# --- Task 2: risk-tier knobs + deployed-capital cap (execution/noob_tiers.py) ---


def test_noob_tiers_exact_values():
    """Each tier's 5 knobs match the plan's table exactly (fractions, not
    whole-number percentages)."""
    assert get_tier("low") == {
        "risk_per_trade_pct": 0.01,
        "max_position_pct": 0.05,
        "confidence_filter": {"High"},
        "max_concurrent_positions": 2,
        "daily_loss_cooldown_pct": -0.02,
    }
    assert get_tier("medium") == {
        "risk_per_trade_pct": 0.02,
        "max_position_pct": 0.10,
        "confidence_filter": {"High", "Medium"},
        "max_concurrent_positions": 4,
        "daily_loss_cooldown_pct": -0.03,
    }
    assert get_tier("high") == {
        "risk_per_trade_pct": 0.03,
        "max_position_pct": 0.10,
        "confidence_filter": {"High", "Medium"},
        "max_concurrent_positions": 6,
        "daily_loss_cooldown_pct": -0.05,
    }


def test_noob_tiers_unknown_tier_raises():
    import pytest
    with pytest.raises(ValueError):
        get_tier("extreme")


def test_low_confidence_never_traded_any_tier():
    """A "Low" confidence setup must be excluded from every tier's confidence
    filter — this floor is unconditional, not tier-configurable."""
    for tier_name in NOOB_TIERS:
        assert "Low" not in get_tier(tier_name)["confidence_filter"]


def test_noob_tier_units_match_risk_gate_and_sizing_conventions():
    """Unit-conversion sanity check: the Medium tier's max_position_pct,
    expressed as the fraction fixed_fractional() expects, must equal
    risk_gate.py's MAX_POSITION_PCT (a whole-number percentage) divided by
    100 — catches a 100x unit-conversion bug between the two conventions."""
    from execution.risk_gate import MAX_POSITION_PCT

    assert get_tier("medium")["max_position_pct"] == MAX_POSITION_PCT / 100
    # High tier is clamped to the same ceiling, never raised past it
    assert get_tier("high")["max_position_pct"] == MAX_POSITION_PCT / 100

    from execution.sizing import fixed_fractional

    tier = get_tier("medium")
    # 100k portfolio, medium tier: 2% risk / $5 stop = 400 shares, capped at
    # 10% of 100k / entry_price = 100 shares
    assert fixed_fractional(100_000, 100.0, 95.0,
                            risk_per_trade_pct=tier["risk_per_trade_pct"],
                            max_position_pct=tier["max_position_pct"]) == 100


def test_fits_under_cap_boundary():
    # exactly at the cap: fits
    assert fits_under_cap(deployed_notional=900.0, amount_usd=1000.0,
                          new_order_notional=100.0) is True
    # just under the cap: fits
    assert fits_under_cap(deployed_notional=900.0, amount_usd=1000.0,
                          new_order_notional=99.99) is True
    # just over the cap: rejected
    assert fits_under_cap(deployed_notional=900.0, amount_usd=1000.0,
                          new_order_notional=100.01) is False


# --- Task 3: execute_noob_mode_setups Celery task (app/tasks/auto_trade_tasks.py) ---

@pytest.fixture(autouse=True)
def _last_close_near_entry(mocker):
    """_setups_payload's entry is 100; the LLM-setup sanity guard needs a
    nearby last close, which the test symbols have no OHLCV rows for."""
    mocker.patch("app.tasks.auto_trade_tasks._last_daily_close", return_value=100.0)


_SUBMIT_RESULT = {"status": "submitted", "order": {"id": 1}, "risk": {"passed": True, "checks": []}}


def _make_noob_config(session, risk_tier="medium", amount_usd="1000.00",
                      enabled=True, paused_until=None, horizon="week", is_admin=True):
    email = f"noob-task3-{uuid.uuid4().hex[:8]}@example.com"
    if is_admin:  # tasks only act for the sole administrator; one admin at a time (DB constraint)
        session.execute(text("UPDATE users SET is_admin = false WHERE is_admin"))
    user = User(email=email, hashed_password=hash_password("secret123"), is_admin=is_admin)
    session.add(user)
    session.commit()
    session.refresh(user)
    config = NoobModeConfig(user_id=user.id, enabled=enabled, amount_usd=Decimal(amount_usd),
                            risk_tier=risk_tier, horizon=horizon, paused_until=paused_until)
    session.add(config)
    session.commit()
    session.refresh(config)
    return config


def _insert_noob_order(session, symbol):
    order = Order(
        broker_order_id=f"bo-{uuid.uuid4().hex[:10]}", symbol=symbol, side="buy",
        qty=Decimal("1"), filled_qty=Decimal("1"), order_type="market", status="filled",
        strategy="noob_mode", source="automation", paper=True,
    )
    session.add(order)
    session.commit()


def _setups_payload(symbol, confidence="High", direction="long",
                    entry_high=100.0, stop_loss=95.0, target=120.0):
    return json.dumps({"setups": [{
        "symbol": symbol,
        "setup": {"direction": direction, "confidence": confidence,
                  "entry_high": entry_high, "stop_loss": stop_loss,
                  "target_primary": target},
    }]})


# _isolated_noob_configs fixture moved to conftest.py (shared with
# test_noob_mode_api.py) and extended to also delete rows the test itself
# created, not just restore pre-existing ones — see its docstring there.


def _mock_broker(mocker, equity=100_000.0, positions=()):
    broker = mocker.MagicMock()
    broker.get_account.return_value = {"equity": equity}
    broker.get_positions.return_value = list(positions)
    mocker.patch("execution.broker.broker_enabled", return_value=True)
    mocker.patch("execution.broker.AlpacaBroker", return_value=broker)
    return broker


def _mock_redis(mocker, payload, set_return=True):
    redis_mock = mocker.MagicMock()
    redis_mock.get.return_value = payload
    redis_mock.set.return_value = set_return
    mocker.patch("app.core.redis_client.redis_client", redis_mock)
    return redis_mock


def test_execute_noob_mode_setups_refuses_live_mode(mocker, db_ok, db_setting, _isolated_noob_configs):
    """ALPACA_PAPER is DB-first (app/core/system_settings.get_effective_bool),
    so the gate must be flipped via the db_setting snapshot/restore pattern
    (see test_broker_settings_wiring.py) rather than by patching
    settings.ALPACA_PAPER directly, which is a no-op once a real
    system_settings row exists. Redis is also mocked with a real setup
    payload (unlike before) so the task would actually reach the gate --
    and get blocked by it -- instead of exiting early via the unrelated
    "no cached AI setups" path."""
    from app.tasks import auto_trade_tasks

    with Session(sync_engine) as session:
        _make_noob_config(session, risk_tier="medium")

    snap = db_setting.snapshot("ALPACA_PAPER")
    db_setting.set("ALPACA_PAPER", "false")
    _mock_broker(mocker)
    broker_cls = mocker.patch("execution.broker.AlpacaBroker")
    execute_signal = mocker.patch("execution.executor.execute_signal")
    symbol = f"V{uuid.uuid4().hex[:6].upper()}"
    _mock_redis(mocker, _setups_payload(symbol))

    try:
        auto_trade_tasks.execute_noob_mode_setups.run()
    finally:
        db_setting.restore("ALPACA_PAPER", snap)

    broker_cls.assert_not_called()
    execute_signal.assert_not_called()


def test_execute_noob_mode_setups_cooldown_skips_whole_config(mocker, db_ok, _isolated_noob_configs):
    from app.tasks import auto_trade_tasks

    with Session(sync_engine) as session:
        _make_noob_config(session, risk_tier="medium",
                          paused_until=datetime.now(timezone.utc) + timedelta(hours=1))

    _mock_broker(mocker)
    symbol = f"C{uuid.uuid4().hex[:6].upper()}"
    _mock_redis(mocker, _setups_payload(symbol))
    execute_signal = mocker.patch("execution.executor.execute_signal", return_value=_SUBMIT_RESULT)

    auto_trade_tasks.execute_noob_mode_setups.run()

    execute_signal.assert_not_called()


def test_execute_noob_mode_setups_low_confidence_never_submitted_any_tier(
        mocker, db_ok, _isolated_noob_configs):
    from app.tasks import auto_trade_tasks

    for tier_name in ("low", "medium", "high"):
        with Session(sync_engine) as session:
            _make_noob_config(session, risk_tier=tier_name)

        _mock_broker(mocker, positions=[])
        symbol = f"L{uuid.uuid4().hex[:6].upper()}"
        _mock_redis(mocker, _setups_payload(symbol, confidence="Low"))
        execute_signal = mocker.patch("execution.executor.execute_signal", return_value=_SUBMIT_RESULT)

        auto_trade_tasks.execute_noob_mode_setups.run()

        execute_signal.assert_not_called()


@pytest.mark.parametrize("direction, bought", [
    ("long", True), ("neutral", False), ("short", False), (None, False)])
def test_execute_noob_mode_setups_buys_only_long_setups(
        mocker, db_ok, _isolated_noob_configs, direction, bought):
    from app.tasks import auto_trade_tasks

    with Session(sync_engine) as session:
        _make_noob_config(session, risk_tier="medium")

    _mock_broker(mocker)
    mocker.patch("app.tasks.auto_trade_tasks._last_daily_close", return_value=100.0)
    symbol = f"D{uuid.uuid4().hex[:6].upper()}"
    _mock_redis(mocker, _setups_payload(symbol, direction=direction))
    execute_signal = mocker.patch("execution.executor.execute_signal", return_value=_SUBMIT_RESULT)

    auto_trade_tasks.execute_noob_mode_setups.run()

    assert execute_signal.called is bought


def test_execute_noob_mode_setups_deployed_capital_cap_skips_order(
        mocker, db_ok, _isolated_noob_configs):
    from app.tasks import auto_trade_tasks

    held_symbol = f"H{uuid.uuid4().hex[:6].upper()}"
    new_symbol = f"N{uuid.uuid4().hex[:6].upper()}"

    with Session(sync_engine) as session:
        _make_noob_config(session, risk_tier="medium", amount_usd="1000.00")
        _insert_noob_order(session, held_symbol)

    # $950 of the $1000 cap already deployed in the held symbol; a new $100
    # order (1 share @ $100, sized by fixed_fractional below) doesn't fit.
    _mock_broker(mocker, positions=[
        {"symbol": held_symbol, "market_value": 950.0, "unrealized_pl": 0.0},
    ])
    _mock_redis(mocker, _setups_payload(new_symbol, entry_high=100.0, stop_loss=95.0))
    execute_signal = mocker.patch("execution.executor.execute_signal", return_value=_SUBMIT_RESULT)

    auto_trade_tasks.execute_noob_mode_setups.run()

    execute_signal.assert_not_called()


def test_execute_noob_mode_setups_max_concurrent_positions_skips_config(
        mocker, db_ok, _isolated_noob_configs):
    from app.tasks import auto_trade_tasks

    # "low" tier caps at 2 concurrent positions.
    symbol_1 = f"P{uuid.uuid4().hex[:6].upper()}"
    symbol_2 = f"Q{uuid.uuid4().hex[:6].upper()}"
    new_symbol = f"R{uuid.uuid4().hex[:6].upper()}"

    with Session(sync_engine) as session:
        _make_noob_config(session, risk_tier="low", amount_usd="1000.00")
        _insert_noob_order(session, symbol_1)
        _insert_noob_order(session, symbol_2)

    _mock_broker(mocker, positions=[
        {"symbol": symbol_1, "market_value": 100.0, "unrealized_pl": 0.0},
        {"symbol": symbol_2, "market_value": 100.0, "unrealized_pl": 0.0},
    ])
    _mock_redis(mocker, _setups_payload(new_symbol, confidence="High"))
    execute_signal = mocker.patch("execution.executor.execute_signal", return_value=_SUBMIT_RESULT)

    auto_trade_tasks.execute_noob_mode_setups.run()

    execute_signal.assert_not_called()


def test_execute_noob_mode_setups_submits_with_explicit_tier_sized_qty(
        mocker, db_ok, _isolated_noob_configs):
    """Happy path: qty passed to execute_signal is tier-sized via
    fixed_fractional (not execute_signal's own internal 2% default)."""
    from app.tasks import auto_trade_tasks

    symbol = f"S{uuid.uuid4().hex[:6].upper()}"
    with Session(sync_engine) as session:
        _make_noob_config(session, risk_tier="medium", amount_usd="1000.00")

    _mock_broker(mocker, positions=[])
    _mock_redis(mocker, _setups_payload(symbol, confidence="High",
                                        entry_high=100.0, stop_loss=95.0))
    execute_signal = mocker.patch("execution.executor.execute_signal", return_value=_SUBMIT_RESULT)

    auto_trade_tasks.execute_noob_mode_setups.run()

    execute_signal.assert_called_once()
    signal = execute_signal.call_args.args[0]
    assert signal["strategy"] == "noob_mode"
    assert signal["source"] == "automation"
    # medium tier, $1000 amount_usd, $100 entry/$95 stop: 2% risk / $5 stop
    # = 4 shares, capped at 10% of $1000 / $100 entry = 1 share -> qty=1.
    # execute_signal's own internal fixed_fractional (2% of the $100k account
    # equity, ignoring amount_usd/tier entirely) would instead compute a much
    # larger qty -- asserting the exact value catches that regression.
    assert signal["qty"] == 1


def test_execute_noob_mode_setups_dedup_namespace_isolated_from_ai_setups(
        mocker, db_ok, _isolated_noob_configs):
    """Different Redis key namespace than execute_ai_setups's ai:executed:...
    — a symbol already claimed under the AI namespace must not block noob
    mode, and vice versa."""
    from app.tasks import auto_trade_tasks

    symbol = f"D{uuid.uuid4().hex[:6].upper()}"
    with Session(sync_engine) as session:
        _make_noob_config(session, risk_tier="high", amount_usd="1000.00")

    _mock_broker(mocker, positions=[])
    redis_mock = mocker.MagicMock()
    redis_mock.get.return_value = _setups_payload(symbol, confidence="High",
                                                   entry_high=100.0, stop_loss=95.0)
    # Pretend execute_ai_setups already claimed this symbol/date under its
    # OWN namespace — that must not block the noob-mode task.
    redis_mock.set.side_effect = lambda key, *a, **kw: not key.startswith("ai:executed:")
    mocker.patch("app.core.redis_client.redis_client", redis_mock)
    execute_signal = mocker.patch("execution.executor.execute_signal", return_value=_SUBMIT_RESULT)

    auto_trade_tasks.execute_noob_mode_setups.run()

    execute_signal.assert_called_once()
    used_keys = [c.args[0] for c in redis_mock.set.call_args_list]
    assert any(k.startswith(f"noob:executed:{symbol}:") for k in used_keys)
    assert not any(k.startswith("ai:executed:") for k in used_keys)

    # ...and vice versa: execute_ai_setups must not be blocked by a
    # pre-claimed noob:executed:... key either.
    redis_mock2 = mocker.MagicMock()
    redis_mock2.get.return_value = json.dumps({"setups": [{
        "symbol": symbol,
        "setup": {"direction": "long", "confidence": "High",
                  "entry_high": 100.0, "stop_loss": 95.0, "target_primary": 120.0}}]})
    redis_mock2.set.side_effect = lambda key, *a, **kw: not key.startswith("noob:executed:")
    mocker.patch("app.core.redis_client.redis_client", redis_mock2)
    mocker.patch("execution.circuit_breaker.auto_execute_ai_setups_enabled", return_value=True)
    mocker.patch("execution.broker.broker_enabled", return_value=True)
    ai_broker = mocker.MagicMock()
    ai_broker.get_positions.return_value = []
    mocker.patch("execution.broker.AlpacaBroker", return_value=ai_broker)
    execute_signal2 = mocker.patch("execution.executor.execute_signal", return_value=_SUBMIT_RESULT)

    auto_trade_tasks.execute_ai_setups.run()

    execute_signal2.assert_called_once()


def test_execute_noob_mode_setups_cooldown_breach_pauses_config(
        mocker, db_ok, _isolated_noob_configs):
    from app.tasks import auto_trade_tasks

    with Session(sync_engine) as session:
        config = _make_noob_config(session, risk_tier="medium", amount_usd="1000.00")
        config_id = config.id

    _mock_broker(mocker, positions=[])
    _mock_redis(mocker, json.dumps({"setups": []}))
    # medium tier's cooldown threshold is -3% of $1000 = -$30; breach it.
    mocker.patch("app.tasks.auto_trade_tasks._noob_mode_daily_pnl",
                return_value={"realized_pnl": -50.0, "unrealized_pnl": 0.0, "total_pnl": -50.0})

    auto_trade_tasks.execute_noob_mode_setups.run()

    with Session(sync_engine) as session:
        refreshed = session.get(NoobModeConfig, config_id)
        assert refreshed.paused_until is not None
        assert refreshed.paused_until > datetime.now(timezone.utc)


def test_execute_noob_mode_setups_blocked_by_circuit_breaker_halt(
        mocker, db_ok, _isolated_noob_configs):
    """Real safety-property integration test (final-whole-branch-review
    finding #4): every other noob-mode test mocks execution.executor.
    execute_signal directly, so RiskGate/circuit_breaker are never actually
    entered by a noob-mode test — the property held by code inspection but
    had zero regression coverage. Here execute_signal is left UNMOCKED (only
    the broker and redis boundaries are) so the real RiskGate.check_all()
    path runs with the circuit breaker halted, and the resulting order must
    be rejected on the automation_halt check with nothing persisted."""
    import json as _json

    from app.tasks import auto_trade_tasks
    from execution import circuit_breaker, executor

    symbol = f"H{uuid.uuid4().hex[:6].upper()}"
    with Session(sync_engine) as session:
        _make_noob_config(session, risk_tier="medium", amount_usd="1000.00")

    broker = mocker.MagicMock()
    broker.get_account.return_value = {
        "equity": 100_000.0, "last_equity": 100_000.0, "buying_power": 1_000_000.0}
    broker.get_positions.return_value = []
    broker.get_latest_price.return_value = 100.0  # above the 95.0 stop
    mocker.patch("execution.broker.broker_enabled", return_value=True)
    mocker.patch("execution.broker.AlpacaBroker", return_value=broker)

    halt_payload = _json.dumps({"reason": "circuit-breaker-integration-test halt"})
    setups_payload = _setups_payload(symbol, confidence="High", entry_high=100.0, stop_loss=95.0)

    def _redis_get(key, *a, **kw):
        if key == "ai:trade_setups":
            return setups_payload
        if key == circuit_breaker.HALT_KEY:
            return halt_payload
        return None

    redis_mock = mocker.MagicMock()
    redis_mock.get.side_effect = _redis_get
    redis_mock.hget.return_value = None
    redis_mock.set.return_value = True
    mocker.patch("app.core.redis_client.redis_client", redis_mock)
    mocker.patch("execution.risk_gate.redis_client", redis_mock)
    mocker.patch("execution.circuit_breaker.redis_client", redis_mock)

    # execute_signal is spied, not stubbed — the real function (and thus the
    # real RiskGate.check_all()) actually runs; this only lets the test read
    # back its return value.
    spy = mocker.spy(executor, "execute_signal")

    auto_trade_tasks.execute_noob_mode_setups.run()

    spy.assert_called_once()
    result = spy.spy_return
    assert result["status"] == "rejected"
    failed_checks = [c["name"] for c in result["risk"]["checks"] if not c["passed"]]
    assert "automation_halt" in failed_checks

    with Session(sync_engine) as session:
        assert session.query(Order).filter_by(symbol=symbol).count() == 0


# --- Task 4: enforce_noob_mode_exits Celery task (app/tasks/auto_trade_tasks.py) ---

_NOOB_TZ = ZoneInfo(settings.TZ)
_SELL_SUBMIT_RESULT = {"status": "submitted", "order": {"id": 1}}


def _insert_noob_buy_order(session, symbol, submitted_at):
    """Like _insert_noob_order above, but with an explicit submitted_at so
    tests can control hold duration precisely."""
    order = Order(
        broker_order_id=f"bo-{uuid.uuid4().hex[:10]}", symbol=symbol, side="buy",
        qty=Decimal("1"), filled_qty=Decimal("1"), order_type="market", status="filled",
        strategy="noob_mode", source="automation", paper=True, submitted_at=submitted_at,
    )
    session.add(order)
    session.commit()


def test_enforce_noob_mode_exits_refuses_live_mode(mocker, db_ok, db_setting,
                                                     _isolated_noob_configs):
    """ALPACA_PAPER is DB-first, so the gate must be flipped via the
    db_setting snapshot/restore pattern (see test_execute_noob_mode_setups_
    refuses_live_mode above) rather than patching settings.ALPACA_PAPER
    directly, which is a no-op once a real system_settings row exists."""
    from app.tasks import auto_trade_tasks

    with Session(sync_engine) as session:
        _make_noob_config(session, risk_tier="medium", horizon="week")

    snap = db_setting.snapshot("ALPACA_PAPER")
    db_setting.set("ALPACA_PAPER", "false")
    _mock_broker(mocker)
    broker_cls = mocker.patch("execution.broker.AlpacaBroker")
    execute_sell_signal = mocker.patch("execution.executor.execute_sell_signal")

    try:
        auto_trade_tasks.enforce_noob_mode_exits.run()
    finally:
        db_setting.restore("ALPACA_PAPER", snap)

    broker_cls.assert_not_called()
    execute_sell_signal.assert_not_called()


def test_enforce_noob_mode_exits_day_horizon_before_and_at_close_buffer(
        mocker, db_ok, _isolated_noob_configs):
    """A 'day' horizon position entered today isn't exited before the close
    buffer, and is exited (full held qty) at/after it."""
    from app.tasks import auto_trade_tasks

    symbol = f"D{uuid.uuid4().hex[:6].upper()}"
    entry_today = datetime.combine(datetime.now(_NOOB_TZ).date(),
                                   datetime.min.time(), tzinfo=_NOOB_TZ).replace(hour=9, minute=35)

    with Session(sync_engine) as session:
        _make_noob_config(session, risk_tier="medium", horizon="day")
        _insert_noob_buy_order(session, symbol, entry_today)

    _mock_broker(mocker, positions=[{"symbol": symbol, "qty": 3}])
    execute_sell_signal = mocker.patch("execution.executor.execute_sell_signal",
                                       return_value=_SELL_SUBMIT_RESULT)

    before_buffer = entry_today.replace(
        hour=auto_trade_tasks.NOOB_MODE_DAY_EXIT_TIME.hour,
        minute=auto_trade_tasks.NOOB_MODE_DAY_EXIT_TIME.minute - 5)
    mock_dt = mocker.patch("app.tasks.auto_trade_tasks.datetime")
    mock_dt.now.return_value = before_buffer

    auto_trade_tasks.enforce_noob_mode_exits.run()

    execute_sell_signal.assert_not_called()

    at_buffer = entry_today.replace(
        hour=auto_trade_tasks.NOOB_MODE_DAY_EXIT_TIME.hour,
        minute=auto_trade_tasks.NOOB_MODE_DAY_EXIT_TIME.minute)
    mock_dt.now.return_value = at_buffer

    auto_trade_tasks.enforce_noob_mode_exits.run()

    execute_sell_signal.assert_called_once()
    signal = execute_sell_signal.call_args.args[0]
    assert signal["symbol"] == symbol
    assert signal["qty"] == 3
    assert signal["order_type"] == "market"


def test_enforce_noob_mode_exits_day_horizon_honours_early_close(
        mocker, db_ok, _isolated_noob_configs):
    """On a 13:00 ET early close the exit fires at 12:45, not at the regular 15:45."""
    from app.tasks import auto_trade_tasks

    symbol = f"E{uuid.uuid4().hex[:6].upper()}"
    today = datetime.now(_NOOB_TZ).date()
    entry_today = datetime.combine(today, datetime.min.time(), tzinfo=_NOOB_TZ).replace(hour=9, minute=35)
    with Session(sync_engine) as session:
        _make_noob_config(session, risk_tier="medium", horizon="day")
        _insert_noob_buy_order(session, symbol, entry_today)

    broker = _mock_broker(mocker, positions=[{"symbol": symbol, "qty": 3}])
    broker.get_clock.return_value = {
        "is_open": True, "next_close": entry_today.replace(hour=13, minute=0)}
    execute_sell_signal = mocker.patch("execution.executor.execute_sell_signal",
                                       return_value=_SELL_SUBMIT_RESULT)
    mock_dt = mocker.patch("app.tasks.auto_trade_tasks.datetime")

    mock_dt.now.return_value = entry_today.replace(hour=12, minute=30)
    auto_trade_tasks.enforce_noob_mode_exits.run()
    execute_sell_signal.assert_not_called()

    mock_dt.now.return_value = entry_today.replace(hour=12, minute=45)
    auto_trade_tasks.enforce_noob_mode_exits.run()
    execute_sell_signal.assert_called_once()


@pytest.mark.parametrize("clock", [
    RuntimeError("broker unreachable"),
    {"is_open": False, "next_close": None},
], ids=["clock-unavailable", "market-closed"])
def test_day_exit_deadline_falls_back_to_regular_exit_time(mocker, clock):
    """Without a usable broker clock the deadline is the regular 15:45 ET, even on
    an early-close day (the 12:45 deadline only comes from the clock's next_close)."""
    from app.tasks import auto_trade_tasks

    broker = mocker.Mock()
    if isinstance(clock, Exception):
        broker.get_clock.side_effect = clock
    else:
        broker.get_clock.return_value = clock
    now_et = datetime(2026, 11, 27, 12, 30, tzinfo=_NOOB_TZ)  # day after Thanksgiving, 13:00 close

    deadline = auto_trade_tasks._day_exit_deadline(broker, now_et, _NOOB_TZ)

    assert deadline == now_et.replace(hour=15, minute=45, second=0, microsecond=0)


def test_noob_mode_tasks_ignore_non_admin_configs(mocker, db_ok, _isolated_noob_configs):
    """A config owned by a non-admin user must never drive the global broker account."""
    from app.tasks import auto_trade_tasks

    symbol = f"N{uuid.uuid4().hex[:6].upper()}"
    old = datetime.now(timezone.utc) - timedelta(days=10)
    with Session(sync_engine) as session:
        _make_noob_config(session, risk_tier="medium", horizon="week", is_admin=False)
        _insert_noob_buy_order(session, symbol, old)
    _mock_broker(mocker, positions=[{"symbol": symbol, "qty": 2}])
    execute_sell_signal = mocker.patch("execution.executor.execute_sell_signal",
                                       return_value=_SELL_SUBMIT_RESULT)

    auto_trade_tasks.enforce_noob_mode_exits.run()

    execute_sell_signal.assert_not_called()


def test_enforce_noob_mode_exits_day_horizon_catches_up_missed_window(
        mocker, db_ok, _isolated_noob_configs):
    """If the entry-day exit window (NOOB_MODE_DAY_EXIT_TIME) was missed
    entirely — e.g. a worker outage spanning 15:50-16:00 ET — a 'day'
    horizon position must not become permanently unenforced. It should
    force-exit on the very next tick regardless of time-of-day, including
    well before the normal cutoff (e.g. 10:00 ET the next day)."""
    from app.tasks import auto_trade_tasks

    symbol = f"D{uuid.uuid4().hex[:6].upper()}"
    entry_yesterday = datetime.combine(
        datetime.now(_NOOB_TZ).date() - timedelta(days=1),
        datetime.min.time(), tzinfo=_NOOB_TZ).replace(hour=9, minute=35)

    with Session(sync_engine) as session:
        _make_noob_config(session, risk_tier="medium", horizon="day")
        _insert_noob_buy_order(session, symbol, entry_yesterday)

    _mock_broker(mocker, positions=[{"symbol": symbol, "qty": 3}])
    execute_sell_signal = mocker.patch("execution.executor.execute_sell_signal",
                                       return_value=_SELL_SUBMIT_RESULT)

    # Well before the normal same-day cutoff, but the entry date is in the
    # past — this must still force-exit via the catch-up path.
    next_morning_well_before_cutoff = (entry_yesterday + timedelta(days=1)).replace(
        hour=10, minute=0)
    mock_dt = mocker.patch("app.tasks.auto_trade_tasks.datetime")
    mock_dt.now.return_value = next_morning_well_before_cutoff

    auto_trade_tasks.enforce_noob_mode_exits.run()

    execute_sell_signal.assert_called_once()
    signal = execute_sell_signal.call_args.args[0]
    assert signal["symbol"] == symbol
    assert signal["qty"] == 3
    assert signal["order_type"] == "market"


def test_enforce_noob_mode_exits_week_horizon_boundary(mocker, db_ok, _isolated_noob_configs):
    """'week' horizon: 5 days held is not exited, 6+ days held is."""
    from app.tasks import auto_trade_tasks

    now = datetime.now(timezone.utc)

    symbol_5d = f"W{uuid.uuid4().hex[:6].upper()}"
    with Session(sync_engine) as session:
        _make_noob_config(session, risk_tier="medium", horizon="week")
        _insert_noob_buy_order(session, symbol_5d, now - timedelta(days=5, hours=1))

    _mock_broker(mocker, positions=[{"symbol": symbol_5d, "qty": 2}])
    execute_sell_signal = mocker.patch("execution.executor.execute_sell_signal",
                                       return_value=_SELL_SUBMIT_RESULT)

    auto_trade_tasks.enforce_noob_mode_exits.run()

    execute_sell_signal.assert_not_called()

    symbol_6d = f"X{uuid.uuid4().hex[:6].upper()}"
    with Session(sync_engine) as session:
        _insert_noob_buy_order(session, symbol_6d, now - timedelta(days=6, hours=1))
    _mock_broker(mocker, positions=[{"symbol": symbol_5d, "qty": 2},
                                    {"symbol": symbol_6d, "qty": 4}])

    auto_trade_tasks.enforce_noob_mode_exits.run()

    execute_sell_signal.assert_called_once()
    signal = execute_sell_signal.call_args.args[0]
    assert signal["symbol"] == symbol_6d
    assert signal["qty"] == 4


def test_enforce_noob_mode_exits_month_horizon_boundary(mocker, db_ok, _isolated_noob_configs):
    """'month' horizon: 20 days held is not exited, 21+ days held is."""
    from app.tasks import auto_trade_tasks

    now = datetime.now(timezone.utc)

    symbol_20d = f"M{uuid.uuid4().hex[:6].upper()}"
    with Session(sync_engine) as session:
        _make_noob_config(session, risk_tier="medium", horizon="month")
        _insert_noob_buy_order(session, symbol_20d, now - timedelta(days=20, hours=1))

    _mock_broker(mocker, positions=[{"symbol": symbol_20d, "qty": 5}])
    execute_sell_signal = mocker.patch("execution.executor.execute_sell_signal",
                                       return_value=_SELL_SUBMIT_RESULT)

    auto_trade_tasks.enforce_noob_mode_exits.run()

    execute_sell_signal.assert_not_called()

    symbol_21d = f"N{uuid.uuid4().hex[:6].upper()}"
    with Session(sync_engine) as session:
        _insert_noob_buy_order(session, symbol_21d, now - timedelta(days=21, hours=1))
    _mock_broker(mocker, positions=[{"symbol": symbol_20d, "qty": 5},
                                    {"symbol": symbol_21d, "qty": 7}])

    auto_trade_tasks.enforce_noob_mode_exits.run()

    execute_sell_signal.assert_called_once()
    signal = execute_sell_signal.call_args.args[0]
    assert signal["symbol"] == symbol_21d
    assert signal["qty"] == 7


def test_enforce_noob_mode_exits_skips_symbol_not_currently_held(
        mocker, db_ok, _isolated_noob_configs):
    """A symbol with an old noob-mode order but no current broker position
    (already closed manually) must be skipped, not force-sold."""
    from app.tasks import auto_trade_tasks

    symbol = f"Z{uuid.uuid4().hex[:6].upper()}"
    with Session(sync_engine) as session:
        _make_noob_config(session, risk_tier="medium", horizon="week")
        _insert_noob_buy_order(
            session, symbol, datetime.now(timezone.utc) - timedelta(days=30))

    _mock_broker(mocker, positions=[])  # no longer held
    execute_sell_signal = mocker.patch("execution.executor.execute_sell_signal",
                                       return_value=_SELL_SUBMIT_RESULT)

    auto_trade_tasks.enforce_noob_mode_exits.run()

    execute_sell_signal.assert_not_called()


def test_enforce_noob_mode_exits_per_symbol_error_isolation(
        mocker, db_ok, _isolated_noob_configs):
    """If execute_sell_signal raises for one symbol, exit-checking must
    continue for a second symbol in the same run: both are attempted, one
    fails, one succeeds — this is the behavior that's genuinely different
    from execute_noob_mode_setups's all-or-nothing outer try/except."""
    from app.tasks import auto_trade_tasks

    symbol_fail = f"F{uuid.uuid4().hex[:6].upper()}"
    symbol_ok = f"K{uuid.uuid4().hex[:6].upper()}"
    now = datetime.now(timezone.utc)

    with Session(sync_engine) as session:
        _make_noob_config(session, risk_tier="medium", horizon="week")
        _insert_noob_buy_order(session, symbol_fail, now - timedelta(days=10))
        _insert_noob_buy_order(session, symbol_ok, now - timedelta(days=10))

    _mock_broker(mocker, positions=[{"symbol": symbol_fail, "qty": 1},
                                    {"symbol": symbol_ok, "qty": 1}])

    def _side_effect(signal, session, broker):
        if signal["symbol"] == symbol_fail:
            raise Exception("simulated Pattern Day Trader restriction")
        return _SELL_SUBMIT_RESULT

    execute_sell_signal = mocker.patch("execution.executor.execute_sell_signal",
                                       side_effect=_side_effect)

    alert = mocker.patch("app.core.alerting.send_alert")
    # Must not raise — the per-symbol try/except swallows symbol_fail's error.
    auto_trade_tasks.enforce_noob_mode_exits.run()

    called_symbols = {c.args[0]["symbol"] for c in execute_sell_signal.call_args_list}
    assert called_symbols == {symbol_fail, symbol_ok}
    alert.assert_called_once()
    assert symbol_fail in alert.call_args.args[0] and alert.call_args.kwargs["level"] == "critical"
