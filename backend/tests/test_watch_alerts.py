"""Watchlist price/score alerts (§9.1 module 2 / audit roadmap P2-13)."""
import json
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.auth import get_current_user
from app.main import app
from app.services.watch_alerts import _condition_met, evaluate_alerts, latest_price

client = TestClient(app)


@pytest.fixture(autouse=True)
def _override_get_current_user():
    app.dependency_overrides[get_current_user] = lambda: "test@example.com"
    yield
    app.dependency_overrides.pop(get_current_user, None)


# ─── condition + price sourcing ──────────────────────────────────────────────

@pytest.mark.parametrize("kind,value,threshold,expected", [
    ("price_above", 101.0, 100.0, True),
    ("price_above", 99.0, 100.0, False),
    ("price_below", 99.0, 100.0, True),
    ("score_above", 80.0, 75.0, True),
    ("score_below", 40.0, 35.0, False),
    ("bogus_kind", 1.0, 1.0, False),
])
def test_condition_met(kind, value, threshold, expected):
    assert _condition_met(kind, value, threshold) is expected


def test_latest_price_prefers_live_quote(mocker):
    mocker.patch("app.services.watch_alerts.redis_client",
                 MagicMock(get=MagicMock(return_value=json.dumps(
                     {"bid": 99.0, "ask": 101.0}))))
    assert latest_price(MagicMock(), "AAPL") == 100.0


def test_latest_price_falls_back_to_close(mocker):
    mocker.patch("app.services.watch_alerts.redis_client",
                 MagicMock(get=MagicMock(return_value=None)))
    conn = MagicMock()
    conn.execute.return_value.fetchone.return_value = (123.45,)
    assert latest_price(conn, "AAPL") == 123.45


# ─── end-to-end vs live DB ───────────────────────────────────────────────────

@pytest.fixture
def clean_alerts(db_ok):
    from app.core.database import sync_engine
    with sync_engine.begin() as conn:
        conn.execute(text("DELETE FROM watch_alerts WHERE user_email = 'test@example.com'"))
    yield sync_engine
    with sync_engine.begin() as conn:
        conn.execute(text("DELETE FROM watch_alerts WHERE user_email = 'test@example.com'"))


def test_alert_crud_roundtrip(clean_alerts):
    created = client.post("/data/alerts", json={
        "symbol": "nvda", "kind": "score_above", "threshold": 80})
    assert created.status_code == 201
    alert_id = created.json()["id"]
    assert created.json()["symbol"] == "NVDA"

    listed = client.get("/data/alerts").json()
    assert listed["count"] == 1
    assert listed["alerts"][0]["active"] is True

    assert client.delete(f"/data/alerts/{alert_id}").status_code == 200
    assert client.get("/data/alerts").json()["count"] == 0
    assert client.delete(f"/data/alerts/{alert_id}").status_code == 404


def test_alert_rejects_bad_kind(clean_alerts):
    resp = client.post("/data/alerts", json={
        "symbol": "NVDA", "kind": "sideways", "threshold": 1})
    assert resp.status_code == 422


def test_evaluate_triggers_once_and_deactivates(clean_alerts, mocker):
    engine = clean_alerts
    client.post("/data/alerts", json={
        "symbol": "TSTWA", "kind": "score_above", "threshold": 75})
    client.post("/data/alerts", json={
        "symbol": "TSTWB", "kind": "score_above", "threshold": 90})

    mocker.patch("app.services.watch_alerts.latest_score",
                 side_effect=lambda s: {"TSTWA": 80.0, "TSTWB": 85.0}.get(s))
    alert = mocker.patch("app.services.watch_alerts.send_alert")

    with engine.begin() as conn:
        assert evaluate_alerts(conn) == 1        # only TSTWA crosses
    alert.assert_called_once()
    assert "TSTWA" in alert.call_args.args[0]

    listed = client.get("/data/alerts").json()["alerts"]
    by_symbol = {a["symbol"]: a for a in listed}
    assert by_symbol["TSTWA"]["active"] is False
    assert by_symbol["TSTWA"]["triggered_value"] == 80.0
    assert by_symbol["TSTWB"]["active"] is True

    # second pass: the triggered alert stays quiet (one-shot)
    with engine.begin() as conn:
        assert evaluate_alerts(conn) == 0
