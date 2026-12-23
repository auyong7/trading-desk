"""GET /health/system — admin-only operational snapshot (api, celery, queues,
recent task activity, host memory, data freshness). Every external call is
mocked: no real DB, Redis, or Celery broker is touched."""
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app.core.deps import get_current_user_row


@pytest.fixture
def client():
    from app.main import app
    yield TestClient(app)
    app.dependency_overrides.clear()


def _as(user_is_admin: bool):
    from app.main import app
    app.dependency_overrides[get_current_user_row] = lambda: SimpleNamespace(
        email="a@x.com", is_admin=user_is_admin, is_active=True)


def _mock_healthy(mocker):
    mocker.patch("app.api.health._check_db", return_value=True)
    mocker.patch("app.api.health.redis_client.ping", return_value=True)
    mocker.patch("app.api.health.redis_client.llen", side_effect=lambda q: {"bulk": 3}.get(q, 0))
    mocker.patch("app.api.health.redis_client.scan_iter", return_value=iter([b"celery-task-meta-1", b"celery-task-meta-2"]))
    mocker.patch("app.api.health.redis_client.mget", return_value=[
        json.dumps({"status": "SUCCESS", "date_done": "2026-11-06T08:00:00+00:00"}),
        json.dumps({"status": "FAILURE", "date_done": "2026-11-06T07:00:00+00:00",
                    "result": {"exc_type": "HTTPError", "exc_message": ["401 Unauthorized"]}}),
    ])
    mocker.patch("app.api.health._get_data_health_stats", return_value={
        "symbols_tracked": 62, "last_ingestion": "2026-11-05T21:00:00+00:00",
        "feed_status": "down", "missing_candle_alerts": []})
    mocker.patch("app.api.health._symbols_on_latest_bar", return_value=58)
    inspect = MagicMock()
    inspect.ping.return_value = {"celery@w1": {"ok": "pong"}}
    inspect.active_queues.return_value = {"celery@w1": [{"name": "celery"}, {"name": "bulk"}]}
    inspect.active.return_value = {"celery@w1": [{"id": "t1"}, {"id": "t2"}]}
    mocker.patch("app.worker.celery_app.control.inspect", return_value=inspect)


def test_requires_authentication(client):
    assert client.get("/health/system").status_code == 401


def test_non_admin_is_forbidden(client):
    _as(False)
    assert client.get("/health/system").status_code == 403


def test_admin_gets_all_sections(client, mocker):
    _as(True)
    _mock_healthy(mocker)
    mocker.patch("app.api.health._read_meminfo", return_value={
        "mem_total_mb": 961, "mem_available_mb": 222, "swap_total_mb": 2047, "swap_used_mb": 596})
    body = client.get("/health/system").json()

    assert body["api"] == {"status": "ok", "db": "ok", "redis": "ok"}
    assert body["celery"]["online"] == 1
    worker = body["celery"]["workers"][0]
    assert worker["name"] == "celery@w1"
    assert worker["queues"] == ["celery", "bulk"]
    assert worker["active_tasks"] == 2
    assert body["queues"]["depth"]["bulk"] == 3 and body["queues"]["depth"]["celery"] == 0
    assert body["tasks"]["success"] == 1 and body["tasks"]["failure"] == 1
    assert body["tasks"]["last_finished"] == "2026-11-06T08:00:00+00:00"
    assert body["tasks"]["last_failure"]["exc_type"] == "HTTPError"
    assert body["host"]["mem_available_mb"] == 222
    assert body["data"]["symbols_tracked"] == 62
    assert body["data"]["symbols_latest_bar"] == 58
    assert "timestamp" in body


def test_no_workers_reported_as_zero_online(client, mocker):
    _as(True)
    _mock_healthy(mocker)
    inspect = MagicMock()
    inspect.ping.return_value = None  # celery returns None when nobody answers
    inspect.active_queues.return_value = None
    inspect.active.return_value = None
    mocker.patch("app.worker.celery_app.control.inspect", return_value=inspect)
    body = client.get("/health/system").json()
    assert body["celery"] == {"online": 0, "workers": []}


def test_one_failing_section_does_not_break_the_rest(client, mocker):
    _as(True)
    _mock_healthy(mocker)
    mocker.patch("app.worker.celery_app.control.inspect", side_effect=RuntimeError("broker down"))
    resp = client.get("/health/system")
    assert resp.status_code == 200
    body = resp.json()
    assert "broker down" in body["celery"]["error"]
    assert body["api"]["status"] == "ok"
    assert body["data"]["symbols_tracked"] == 62


def test_read_meminfo_parses_proc_format(tmp_path):
    from app.api.health import _read_meminfo
    f = tmp_path / "meminfo"
    f.write_text("MemTotal:        984000 kB\nMemAvailable:     228000 kB\n"
                 "SwapTotal:      2097152 kB\nSwapFree:       1486848 kB\n")
    assert _read_meminfo(str(f)) == {
        "mem_total_mb": 961, "mem_available_mb": 223, "swap_total_mb": 2048, "swap_used_mb": 596}


def test_reports_alert_channels(client, mocker):
    _as(user_is_admin=True)
    _mock_healthy(mocker)
    mocker.patch("app.api.health.alerting.channel_status",
                 return_value={"configured": ["email"], "verified": [], "last_test": None})
    assert client.get("/health/system").json()["alerts"]["configured"] == ["email"]


def test_admin_can_send_a_test_alert(client, mocker):
    _as(user_is_admin=True)
    sent = mocker.patch("app.api.health.alerting.send_test_alert",
                        return_value={"at": "2026-12-22T00:00:00+00:00", "channels": {"email": "ok"}})
    resp = client.post("/health/alerts/test")
    assert resp.status_code == 200 and resp.json()["channels"] == {"email": "ok"}
    sent.assert_called_once()


def test_other_users_cannot_send_a_test_alert(client, mocker):
    _as(user_is_admin=False)
    sent = mocker.patch("app.api.health.alerting.send_test_alert")
    assert client.post("/health/alerts/test").status_code == 403
    sent.assert_not_called()
