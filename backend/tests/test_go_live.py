"""The switch to live trading is gated on the server (external audit CO-1)."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.deps import get_current_admin_user
from app.main import app

client = TestClient(app)
URL = "/settings/system/go-live"
BODY = {"api_key": "LIVEKEY", "secret_key": "LIVESECRET", "code": "123456",
        "reason": "Paper period finished, starting at 25% size"}


@pytest.fixture
def world(db_ok, mocker, db_setting):
    """Everything a go-live needs, all passing; each test breaks one part."""
    keys = ("ALPACA_PAPER", "ALPACA_API_KEY", "ALPACA_SECRET_KEY")
    saved = {k: db_setting.snapshot(k) for k in keys}
    db_setting.set("ALPACA_PAPER", "true")
    db_setting.set("ALPACA_API_KEY", "PAPERKEY")
    db_setting.set("ALPACA_SECRET_KEY", "PAPERSECRET")

    accounts = {True: SimpleNamespace(positions=[], orders=[], error=None),
                False: SimpleNamespace(positions=[], orders=[], error=None)}
    created = []

    class Client:
        def __init__(self, key, secret, paper):
            created.append((key, secret, paper))
            self._session = SimpleNamespace(mount=lambda *a: None)
            self._state = accounts[paper]

        def get_account(self):
            if self._state.error:
                raise self._state.error
            return object()

        def get_all_positions(self):
            return self._state.positions

        def get_orders(self, _request=None, **_kw):
            return self._state.orders
    mocker.patch("alpaca.trading.client.TradingClient", Client)

    admin = SimpleNamespace(id=1, email="admin@example.com", is_admin=True, totp_enabled=True,
                            totp_secret_encrypted="enc")
    app.dependency_overrides[get_current_admin_user] = lambda: admin
    mocker.patch("app.api.system_settings.consume_rate_limit", return_value=True)
    mocker.patch("app.api.system_settings.decrypt", side_effect=lambda v: (
        "SECRET" if v == "enc" else __import__("app.core.encryption", fromlist=["x"]).decrypt(v)))
    verify = mocker.patch("app.api.system_settings.totp.verify_code",
                          side_effect=lambda s, c: c == "123456")
    alert = mocker.patch("app.api.system_settings.send_alert")
    halted = mocker.patch("execution.go_live.circuit_breaker.is_halted", return_value=None)
    evidence = mocker.patch("execution.go_live.paper_evidence", return_value={
        "market_days": 60, "closed_trades": 20, "return_pct": 4.0, "max_drawdown_pct": 5.0})
    channels = mocker.patch("execution.go_live.verified_channels", return_value=["webhook"])
    yield SimpleNamespace(accounts=accounts, admin=admin, verify=verify, alert=alert,
                          halted=halted, evidence=evidence, created=created, channels=channels)
    app.dependency_overrides.pop(get_current_admin_user, None)
    for key, value in saved.items():
        db_setting.restore(key, value)


def _effective(key):
    from app.core.system_settings import get_effective_setting, invalidate_effective_setting_cache
    invalidate_effective_setting_cache()
    return get_effective_setting(key)


def _refused(resp, status):
    assert resp.status_code == status, resp.text
    assert _effective("ALPACA_PAPER") == "true"
    assert _effective("ALPACA_API_KEY") == "PAPERKEY"


def test_go_live_saves_mode_and_live_keys_together(world):
    resp = client.post(URL, json=BODY)
    assert resp.status_code == 200, resp.text
    assert _effective("ALPACA_PAPER") == "false"
    assert (_effective("ALPACA_API_KEY"), _effective("ALPACA_SECRET_KEY")) == ("LIVEKEY", "LIVESECRET")
    assert ("LIVEKEY", "LIVESECRET", False) in world.created  # checked as a live account
    message = world.alert.call_args.args[0]
    assert "LIVE" in message and BODY["reason"] in message and "admin@example.com" in message
    assert world.alert.call_args.kwargs["level"] == "critical"
    assert "LIVEKEY" not in resp.text


@pytest.mark.parametrize("evidence", [
    {"market_days": 59}, {"closed_trades": 19}, {"max_drawdown_pct": 15.0}, {"return_pct": 0.0}])
def test_go_live_refused_on_weak_paper_evidence(world, evidence):
    world.evidence.return_value = {**world.evidence.return_value, **evidence}
    _refused(client.post(URL, json=BODY), 409)


def test_go_live_refused_while_halted(world):
    world.halted.return_value = "daily loss"
    _refused(client.post(URL, json=BODY), 409)


def test_go_live_refused_without_a_tested_alert_channel(world):
    world.channels.return_value = []
    _refused(client.post(URL, json=BODY), 409)


@pytest.mark.parametrize("paper", [True, False])
@pytest.mark.parametrize("field", ["positions", "orders"])
def test_go_live_refused_unless_both_books_are_flat(world, paper, field):
    setattr(world.accounts[paper], field, [object()])
    _refused(client.post(URL, json=BODY), 409)


def test_go_live_refused_when_live_keys_do_not_work(world):
    world.accounts[False].error = RuntimeError("unauthorized LIVESECRET")
    resp = client.post(URL, json=BODY)
    _refused(resp, 409)
    assert "LIVESECRET" not in resp.text


def test_go_live_needs_a_valid_code(world):
    _refused(client.post(URL, json={**BODY, "code": "000000"}), 400)


def test_go_live_needs_2fa_enrolled(world):
    world.admin.totp_enabled = False
    _refused(client.post(URL, json=BODY), 400)


@pytest.mark.parametrize("reason", ["", "          ", "ok"])
def test_go_live_needs_a_typed_reason(world, reason):
    _refused(client.post(URL, json={**BODY, "reason": reason}), 422)


def test_go_live_code_attempts_are_rate_limited(world, mocker):
    mocker.patch("app.api.system_settings.consume_rate_limit", return_value=False)
    _refused(client.post(URL, json=BODY), 429)


@pytest.mark.parametrize("value", ["false", "0", "no", "OFF", " False\n"])
def test_plain_setting_update_cannot_switch_to_live(world, value):
    _refused(client.put("/settings/system/ALPACA_PAPER", json={"value": value}), 409)


def test_reset_cannot_fall_back_to_a_live_environment_default(world, monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "ALPACA_PAPER", False)
    _refused(client.delete("/settings/system/ALPACA_PAPER"), 409)


def test_no_settings_route_bypasses_the_gate(world, mocker, monkeypatch, db_setting):
    """Every write the settings API offers, with the gate failing and an
    environment that would default to live."""
    from app.core.config import settings
    from app.core.system_settings import SETTING_KEYS
    monkeypatch.setattr(settings, "ALPACA_PAPER", False)
    for check in ("_validate_anthropic_key", "_validate_openai_key", "_validate_ai_model"):
        mocker.patch(f"app.api.system_settings.{check}")  # would call the provider
    world.evidence.return_value = {**world.evidence.return_value, "market_days": 0}
    saved = {k: db_setting.snapshot(k) for k in SETTING_KEYS}
    try:
        for key in SETTING_KEYS:
            for send in (lambda: client.put(f"/settings/system/{key}", json={"value": "false"}),
                         lambda: client.delete(f"/settings/system/{key}")):
                resp = send()
                assert _effective("ALPACA_PAPER") == "true", f"{resp.request.method} {key}"
        forced = {**BODY, "force": True, "ready": True, "checks": []}
        assert client.post(URL, json=forced).status_code == 409
        assert _effective("ALPACA_PAPER") == "true"
    finally:
        for key, value in saved.items():
            db_setting.restore(key, value)


@pytest.mark.parametrize("method,kwargs", [("PUT", {"json": {"value": "false"}}), ("DELETE", {})])
def test_gate_ignores_a_stale_cached_mode(world, monkeypatch, method, kwargs):
    """Another API worker has just switched back to paper; this one still has
    the old live mode cached."""
    import time

    from app.core import system_settings
    from app.core.config import settings
    monkeypatch.setattr(settings, "ALPACA_PAPER", False)
    system_settings._cache["ALPACA_PAPER"] = (time.monotonic(), "false")
    _refused(client.request(method, "/settings/system/ALPACA_PAPER", **kwargs), 409)


def test_switching_back_to_paper_is_never_blocked(world, db_setting):
    db_setting.set("ALPACA_PAPER", "false")
    world.evidence.return_value = {**world.evidence.return_value, "market_days": 0}
    assert client.put("/settings/system/ALPACA_PAPER", json={"value": "true"}).status_code == 200


def test_readiness_lists_every_check_without_switching(world):
    world.evidence.return_value = {**world.evidence.return_value, "market_days": 3}
    body = client.get(URL).json()
    assert body["ready"] is False
    assert [c["passed"] for c in body["checks"]].count(False) == 1
    assert "3" in next(c["detail"] for c in body["checks"] if not c["passed"])
    assert _effective("ALPACA_PAPER") == "true"


def test_paper_evidence_counts_only_recent_paper_market_days(db_ok):
    from app.core.database import sync_engine
    from execution.go_live import paper_evidence
    day0 = datetime(2099, 1, 5, 18, tzinfo=timezone.utc)  # a Monday no real row can reach
    with sync_engine.connect() as conn:
        trans = conn.begin()
        rows = [(day0 - timedelta(days=5), 50.0, True),      # before the evidence period
                (day0, 100.0, True), (day0 + timedelta(minutes=5), 110.0, True),
                (day0 + timedelta(days=1), 99.0, True),
                (day0 + timedelta(days=1), 5.0, False),      # live
                (day0 + timedelta(days=2), 121.0, True),
                (day0 + timedelta(days=5), 50.0, True)]      # Saturday
        for at, equity, paper in rows:
            conn.execute(text("INSERT INTO equity_snapshots (time, equity, paper) VALUES (:t, :e, :p)"),
                         {"t": at, "e": equity, "p": paper})
        result = paper_evidence(conn, since=day0.date())
        trans.rollback()
    assert result == {"market_days": 3, "closed_trades": 0,
                      "return_pct": 10.0, "max_drawdown_pct": 10.0}
