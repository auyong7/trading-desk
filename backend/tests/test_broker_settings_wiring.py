def test_broker_enabled_reads_from_db_with_env_blank(db_ok, db_setting, monkeypatch):
    from app.core.config import settings
    from execution.broker import broker_enabled
    monkeypatch.setattr(settings, "ALPACA_API_KEY", "")
    monkeypatch.setattr(settings, "ALPACA_SECRET_KEY", "")
    # ALPACA_API_KEY/SECRET_KEY are real singleton rows a live dev process
    # (and the user) also reads — snapshot and restore rather than clear(),
    # which would permanently delete whatever was configured before this
    # test ran (see conftest.py's db_setting.snapshot/restore).
    key_snap = db_setting.snapshot("ALPACA_API_KEY")
    secret_snap = db_setting.snapshot("ALPACA_SECRET_KEY")
    db_setting.set("ALPACA_API_KEY", "test-key")
    db_setting.set("ALPACA_SECRET_KEY", "test-secret")
    try:
        assert broker_enabled() is True
    finally:
        db_setting.restore("ALPACA_API_KEY", key_snap)
        db_setting.restore("ALPACA_SECRET_KEY", secret_snap)


def test_auto_execute_fallback_reads_db_when_no_redis_override(db_ok, redis_ok, db_setting, monkeypatch):
    from app.core.config import settings
    from app.core.redis_client import redis_client
    from execution.circuit_breaker import AUTO_EXECUTE_KEY, auto_execute_ai_setups_enabled
    redis_client.delete(AUTO_EXECUTE_KEY)  # ensure no live override
    monkeypatch.setattr(settings, "AUTO_EXECUTE_AI_SETUPS", False)
    snap = db_setting.snapshot("AUTO_EXECUTE_AI_SETUPS")
    db_setting.set("AUTO_EXECUTE_AI_SETUPS", "true")
    try:
        assert auto_execute_ai_setups_enabled() is True
    finally:
        db_setting.restore("AUTO_EXECUTE_AI_SETUPS", snap)


def test_execute_ai_setups_safety_check_respects_db_alpaca_paper(db_ok, db_setting, monkeypatch):
    """The live-trading safety check in auto_trade_tasks.execute_ai_setups
    reads get_effective_bool("ALPACA_PAPER") — this proves a DB-stored
    ALPACA_PAPER=false is honored the same as the env var was."""
    from app.core.config import settings
    from app.core.system_settings import get_effective_bool
    monkeypatch.setattr(settings, "ALPACA_PAPER", True)
    snap = db_setting.snapshot("ALPACA_PAPER")
    db_setting.set("ALPACA_PAPER", "false")
    try:
        assert get_effective_bool("ALPACA_PAPER") is False
    finally:
        db_setting.restore("ALPACA_PAPER", snap)
