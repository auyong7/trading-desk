from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client():
    from app.core.auth import get_current_user
    from app.main import app
    app.dependency_overrides[get_current_user] = lambda: "health@example.com"
    yield TestClient(app)
    app.dependency_overrides.pop(get_current_user, None)


def test_health_returns_ok(client, mocker):
    mocker.patch("app.api.health.redis_client.ping", return_value=True)
    mocker.patch("app.api.health._check_db", return_value=True)
    resp = client.get("/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["redis"] == "ok"
    assert data["db"] == "ok"


def test_health_data_returns_structure(client, mocker):
    mocker.patch("app.api.health._get_data_health_stats", return_value={
        "symbols_tracked": 503,
        "last_ingestion": "2024-01-10T09:35:00Z",
        "feed_status": "live",
        "missing_candle_alerts": [],
    })
    resp = client.get("/health/data")
    assert resp.status_code == 200
    data = resp.json()
    assert "symbols_tracked" in data
    assert "feed_status" in data


def test_health_data_detects_candle_gaps(client, mocker):
    mocker.patch("app.api.health._check_db", return_value=True)
    mocker.patch("app.api.health.redis_client.ping", return_value=True)
    mocker.patch("app.api.health._get_data_health_stats", return_value={
        "symbols_tracked": 5,
        "last_ingestion": "2024-01-10T09:35:00Z",
        "feed_status": "live",
        "missing_candle_alerts": [{"symbol": "AAPL", "gap_minutes": 15.0}],
    })
    resp = client.get("/health/data")
    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data["missing_candle_alerts"], list)


def test_is_market_hours_weekend_returns_false():
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from app.api.health import _is_market_hours
    # Saturday at noon ET
    saturday = datetime(2024, 1, 6, 12, 0, 0, tzinfo=ZoneInfo("America/New_York"))
    with patch("app.api.health.datetime") as mock_dt:
        mock_dt.now.return_value = saturday
        assert _is_market_hours() is False


def test_is_market_hours_weekday_before_open_returns_false():
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from app.api.health import _is_market_hours
    # Monday 8 AM ET
    early = datetime(2024, 1, 8, 8, 0, 0, tzinfo=ZoneInfo("America/New_York"))
    with patch("app.api.health.datetime") as mock_dt:
        mock_dt.now.return_value = early
        assert _is_market_hours() is False


def test_is_market_hours_weekday_during_session_returns_true():
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from app.api.health import _is_market_hours
    # Monday 11 AM ET
    during = datetime(2024, 1, 8, 11, 0, 0, tzinfo=ZoneInfo("America/New_York"))
    with patch("app.api.health.datetime") as mock_dt:
        mock_dt.now.return_value = during
        assert _is_market_hours() is True


def test_startup_raises_when_production_and_registration_open(monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "REGISTRATION_ENABLED", True)
    from app.main import _guard_production_registration
    with pytest.raises(RuntimeError, match="REGISTRATION_ENABLED"):
        _guard_production_registration()


def _set_valid_production_settings(monkeypatch, settings):
    """A production deploy that satisfies every fail-closed startup check
    (registration closed, TLS terminated, hosts allowlisted, a real secret)."""
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "REGISTRATION_ENABLED", False)
    monkeypatch.setattr(settings, "TLS_TERMINATED", True)
    monkeypatch.setattr(settings, "PUBLIC_BASE_URL", "https://trading.example.com")
    monkeypatch.setattr(settings, "ALLOWED_HOSTS", "trading.example.com")
    monkeypatch.setattr(settings, "JWT_SECRET", "a" * 32)


def test_startup_passes_when_production_and_registration_closed(monkeypatch):
    from app.core.config import settings
    _set_valid_production_settings(monkeypatch, settings)
    from app.main import _guard_production_registration
    _guard_production_registration()  # must not raise


def test_startup_raises_when_tls_not_terminated(monkeypatch):
    from app.core.config import settings
    _set_valid_production_settings(monkeypatch, settings)
    monkeypatch.setattr(settings, "TLS_TERMINATED", False)
    from app.main import _guard_production_registration
    with pytest.raises(RuntimeError, match="TLS_TERMINATED"):
        _guard_production_registration()


def test_startup_raises_when_public_base_url_not_https(monkeypatch):
    from app.core.config import settings
    _set_valid_production_settings(monkeypatch, settings)
    monkeypatch.setattr(settings, "PUBLIC_BASE_URL", "http://trading.example.com")
    from app.main import _guard_production_registration
    with pytest.raises(RuntimeError, match="TLS_TERMINATED"):
        _guard_production_registration()


def test_startup_raises_when_allowed_hosts_missing(monkeypatch):
    from app.core.config import settings
    _set_valid_production_settings(monkeypatch, settings)
    monkeypatch.setattr(settings, "ALLOWED_HOSTS", "")
    from app.main import _guard_production_registration
    with pytest.raises(RuntimeError, match="ALLOWED_HOSTS"):
        _guard_production_registration()


def test_startup_raises_when_jwt_secret_too_short(monkeypatch):
    from app.core.config import settings
    _set_valid_production_settings(monkeypatch, settings)
    monkeypatch.setattr(settings, "JWT_SECRET", "short")
    from app.main import _guard_production_registration
    with pytest.raises(RuntimeError, match="JWT_SECRET"):
        _guard_production_registration()


def test_startup_raises_when_jwt_secret_is_a_known_placeholder(monkeypatch):
    from app.core.config import settings
    _set_valid_production_settings(monkeypatch, settings)
    # Every listed placeholder is short, so this also exercises the length
    # branch — the point is that a real deploy can't ship one of these values.
    monkeypatch.setattr(settings, "JWT_SECRET", "change-me")
    from app.main import _guard_production_registration
    with pytest.raises(RuntimeError, match="JWT_SECRET"):
        _guard_production_registration()


def test_startup_passes_when_dev_and_registration_open(monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "ENVIRONMENT", "development")
    monkeypatch.setattr(settings, "REGISTRATION_ENABLED", True)
    from app.main import _guard_production_registration
    _guard_production_registration()  # must not raise


def test_lifespan_blocks_startup_when_production_and_registration_open(monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "REGISTRATION_ENABLED", True)
    from app.main import app
    with pytest.raises(RuntimeError, match="REGISTRATION_ENABLED"):
        with TestClient(app):
            pass


def test_lifespan_restores_watchlist_priority_from_db(mocker):
    restore = mocker.patch("app.main.restore_priority_symbols_from_db")
    from app.main import app
    with TestClient(app):
        pass
    restore.assert_called_once()


def test_lifespan_reconciles_open_orders_when_broker_enabled(mocker):
    mocker.patch("app.main.restore_priority_symbols_from_db")
    mocker.patch("app.main.broker_enabled", return_value=True)
    broker = MagicMock()
    mocker.patch("execution.broker.AlpacaBroker", return_value=broker)
    reconcile = mocker.patch("execution.reconcile.reconcile_open_orders")
    from app.main import app
    with TestClient(app):
        pass
    reconcile.assert_called_once_with(broker)


def test_lifespan_skips_reconciliation_when_broker_disabled(mocker):
    mocker.patch("app.main.restore_priority_symbols_from_db")
    mocker.patch("app.main.broker_enabled", return_value=False)
    reconcile = mocker.patch("execution.reconcile.reconcile_open_orders")
    from app.main import app
    with TestClient(app):
        pass
    reconcile.assert_not_called()


def test_lifespan_logs_and_continues_when_reconciliation_fails(mocker):
    mocker.patch("app.main.restore_priority_symbols_from_db")
    mocker.patch("app.main.broker_enabled", return_value=True)
    mocker.patch("execution.broker.AlpacaBroker", side_effect=RuntimeError("boom"))
    from app.main import app
    with TestClient(app):
        pass  # must not raise


def test_data_health_feed_status_uses_scan_not_keys(mocker):
    from app.api.health import _get_data_health_stats
    mocker.patch("app.api.health._detect_candle_gaps", return_value=[])
    mocker.patch("app.api.health.sync_engine")
    redis = mocker.patch("app.api.health.redis_client")
    redis.scan_iter.return_value = iter([b"quote:AAPL"])
    assert _get_data_health_stats()["feed_status"] == "live"
    redis.keys.assert_not_called()
    redis.scan_iter.return_value = iter([])
    assert _get_data_health_stats()["feed_status"] == "down"


def test_weak_jwt_secret_warns_outside_production(monkeypatch, caplog):
    from app.core.config import settings
    from app.main import _guard_production_registration
    monkeypatch.setattr(settings, "ENVIRONMENT", "development")
    monkeypatch.setattr(settings, "REGISTRATION_ENABLED", False)
    monkeypatch.setattr(settings, "JWT_SECRET", "short")
    with caplog.at_level("WARNING"):
        _guard_production_registration()  # must not raise
    assert "JWT_SECRET" in caplog.text


def test_health_data_requires_auth_but_liveness_does_not(mocker):
    from app.main import app
    mocker.patch("app.api.health._get_data_health_stats", return_value={})
    mocker.patch("app.api.health._check_db", return_value=True)
    mocker.patch("app.api.health.redis_client.ping", return_value=True)
    anon = TestClient(app)
    assert anon.get("/health/data").status_code == 401
    assert anon.get("/health").status_code == 200


def test_candle_gap_failure_does_not_echo_exception_text(mocker):
    from app.api import health
    mocker.patch.object(health, "_is_market_hours", return_value=True)
    mocker.patch("ingest.ohlcv_store.watchlist_symbols_missing_5m",
                 side_effect=RuntimeError("could not connect to host timescaledb:5432"))
    assert health._detect_candle_gaps() == [{"error": "gap check failed"}]
