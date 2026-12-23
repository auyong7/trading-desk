"""
Tests for /backtest API endpoints. Auth bypassed via dependency override;
the data layer is mocked — no live DB required.
"""
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.core.auth import get_current_user
from app.main import app
from backtest.service import (
    RunRequest,
    WalkForwardRequest,
    execute_run,
    execute_walk_forward,
)
from tests.backtest_fixtures import trending_frame

client = TestClient(app)


@pytest.fixture(autouse=True)
def _override_get_current_user():
    app.dependency_overrides[get_current_user] = lambda: "test@example.com"
    yield
    app.dependency_overrides.pop(get_current_user, None)


@pytest.fixture
def frames(mocker):
    """Mock load_ohlcv with a deterministic trending frame (and SPY benchmark)."""
    data = {"AAPL": trending_frame(300, seed=11), "SPY": trending_frame(300, seed=12)}

    def fake_load(symbols, start, end, timeframe="1d"):
        return {s: data[s] for s in symbols if s in data}

    mocker.patch("backtest.service.load_ohlcv", side_effect=fake_load)
    return data


def test_list_strategies():
    resp = client.get("/backtest/strategies")
    assert resp.status_code == 200
    body = resp.json()
    names = {s["name"] for s in body["strategies"]}
    assert body["count"] == len(names) == 8
    assert not names & {"post_earnings_breakout", "pre_earnings_runup"}  # withdrawn
    assert "ema_crossover" in names and "score_threshold" in names


def test_run_unknown_strategy_400(frames):
    resp = client.post("/backtest/run", json={
        "strategy": "nope", "symbols": ["AAPL"],
        "start": "2024-01-01", "end": "2025-01-01"})
    assert resp.status_code == 400


def test_withdrawn_strategy_is_refused_with_the_reason():
    body = {"strategy": "pre_earnings_runup", "symbols": ["AAPL"],
            "start": "2024-01-01", "end": "2025-01-01"}
    for path in ("run", "jobs", "walk-forward"):
        resp = client.post(f"/backtest/{path}", json=body)
        assert resp.status_code == 400
        assert "announcement dates" in resp.json()["detail"]


def test_run_bad_date_range_400(frames):
    resp = client.post("/backtest/run", json={
        "strategy": "ema_crossover", "symbols": ["AAPL"],
        "start": "2025-01-01", "end": "2024-01-01"})
    assert resp.status_code == 400


# ─── /backtest/run and /backtest/walk-forward now queue (P1-6): the endpoint
# tests below only check that they enqueue like /backtest/jobs; the actual
# execution pipeline (execute_run / execute_walk_forward) that used to run
# synchronously in-request now runs on the worker and is tested directly.

def test_run_enqueues_like_jobs_endpoint(frames, mocker):
    redis = MagicMock()
    redis.smembers.return_value = set()
    redis.scard.return_value = 1
    mocker.patch("app.core.redis_client.redis_client", redis)
    delay = mocker.patch("app.tasks.backtest_tasks.run_backtest_job.delay")
    resp = client.post("/backtest/run", json={
        "strategy": "ema_crossover", "symbols": ["AAPL"],
        "start": "2024-01-01", "end": "2025-01-01"})
    assert resp.status_code == 202
    assert resp.json()["status"] == "queued"
    delay.assert_called_once()


def test_walk_forward_enqueues(frames, mocker):
    redis = MagicMock()
    redis.smembers.return_value = set()
    redis.scard.return_value = 1
    mocker.patch("app.core.redis_client.redis_client", redis)
    delay = mocker.patch("app.tasks.backtest_tasks.run_backtest_job.delay")
    resp = client.post("/backtest/walk-forward", json={
        "strategy": "ema_crossover", "symbols": ["AAPL"],
        "start": "2024-01-01", "end": "2025-06-01",
        "train_days": 100, "test_days": 50})
    assert resp.status_code == 202
    assert resp.json()["status"] == "queued"
    payload, job_id = delay.call_args.args
    assert payload["kind"] == "walk_forward"
    assert payload["owner"] == "test@example.com"
    assert job_id == resp.json()["job_id"]


def test_execute_run_no_data_404(frames):
    req = RunRequest(strategy="ema_crossover", symbols=["ZZZZ"],
                     start="2024-01-01", end="2025-01-01")
    with pytest.raises(HTTPException) as exc:
        execute_run(req)
    assert exc.value.status_code == 404


def test_execute_run_requires_symbols_or_universe(frames):
    req = RunRequest(strategy="ema_crossover", start="2024-01-01", end="2025-01-01")
    with pytest.raises(HTTPException) as exc:
        execute_run(req)
    assert exc.value.status_code == 400


def test_execute_run_returns_full_dashboard_payload(frames):
    req = RunRequest(strategy="rsi_extremes", symbols=["AAPL"],
                     start="2024-01-01", end="2025-06-01", monte_carlo=True)
    body = execute_run(req)
    for key in ["metrics", "approval", "equity_curve", "drawdown_curve", "trades",
                "monte_carlo", "config", "symbols_tested"]:
        assert key in body, key
    assert body["symbols_tested"] == ["AAPL"]
    assert body["metrics"]["benchmark_return_pct"] is not None  # SPY loaded
    assert {"check", "passed"} <= set(body["approval"]["checks"][0])
    assert len(body["equity_curve"]) <= 500
    point = body["equity_curve"][0]
    assert "date" in point and "value" in point


def test_execute_run_with_universe_auto(frames, mocker):
    mocker.patch("backtest.service.liquid_universe", return_value=["AAPL"])
    req = RunRequest(strategy="ema_crossover", universe_auto=True,
                     start="2024-01-01", end="2025-06-01")
    body = execute_run(req)
    assert body["symbols_tested"] == ["AAPL"]


def test_universe_auto_without_price_history_says_so(frames, mocker):
    mocker.patch("backtest.service.liquid_universe", return_value=[])
    req = RunRequest(strategy="ema_crossover", universe_auto=True,
                     start="2024-01-01", end="2025-06-01")
    with pytest.raises(HTTPException) as exc:
        execute_run(req)
    assert exc.value.status_code == 404
    assert "30 days before 2024-01-01" in exc.value.detail


def test_execute_run_config_override_applied(frames):
    req = RunRequest(strategy="ema_crossover", symbols=["AAPL"],
                     start="2024-01-01", end="2025-06-01",
                     config={"initial_capital": 50_000, "use_tier_slippage": False})
    body = execute_run(req)
    assert body["config"]["initial_capital"] == 50_000


def test_execute_walk_forward(frames):
    req = WalkForwardRequest(strategy="ema_crossover", symbols=["AAPL"],
                             start="2024-01-01", end="2025-06-01",
                             train_days=100, test_days=50)
    body = execute_walk_forward(req)
    assert body["strategy"] == "ema_crossover"
    assert len(body["windows"]) >= 1
    assert body["oos_metrics"] is not None
    assert "oos_approval" in body


# ─── async backtest jobs (audit roadmap P2-15) ───────────────────────────────

def test_submit_job_enqueues_and_returns_id(mocker):
    redis = MagicMock()
    redis.smembers.return_value = set()
    redis.scard.return_value = 1
    mocker.patch("app.core.redis_client.redis_client", redis)
    delay = mocker.patch("app.tasks.backtest_tasks.run_backtest_job.delay")
    resp = client.post("/backtest/jobs", json={
        "strategy": "ema_crossover", "symbols": ["AAPL"],
        "start": "2024-01-01", "end": "2025-01-01"})
    assert resp.status_code == 202
    job_id = resp.json()["job_id"]
    assert resp.json()["status"] == "queued"
    payload, passed_id = delay.call_args.args
    assert passed_id == job_id
    assert payload["strategy"] == "ema_crossover"
    assert payload["owner"] == "test@example.com"


def test_submit_job_validates_before_enqueue(mocker):
    delay = mocker.patch("app.tasks.backtest_tasks.run_backtest_job.delay")
    resp = client.post("/backtest/jobs", json={
        "strategy": "not_a_strategy", "symbols": ["AAPL"],
        "start": "2024-01-01", "end": "2025-01-01"})
    assert resp.status_code == 400
    delay.assert_not_called()


def test_job_status_states(mocker):
    import json as _json
    redis = MagicMock()
    mocker.patch("app.core.redis_client.redis_client", redis)
    redis.get.return_value = _json.dumps(
        {"status": "done", "result": {"metrics": {}}, "owner": "test@example.com"})
    resp = client.get("/backtest/jobs/abc123")
    assert resp.status_code == 200
    assert resp.json()["status"] == "done"

    redis.get.return_value = None
    assert client.get("/backtest/jobs/gone").status_code == 404


def test_job_status_404s_for_a_different_owner(mocker):
    """Existence isn't revealed to a non-owner — same 404 as an unknown id
    (audit 2026-09-25 M-12)."""
    import json as _json
    redis = MagicMock()
    mocker.patch("app.core.redis_client.redis_client", redis)
    redis.get.return_value = _json.dumps(
        {"status": "done", "result": {"metrics": {}}, "owner": "someone-else@example.com"})
    resp = client.get("/backtest/jobs/abc123")
    assert resp.status_code == 404


def test_job_status_404s_for_a_legacy_job_with_no_owner(mocker):
    """A job doc written before this field existed (or a race where the
    Celery task's first `running` write lands before ownership is known)
    must not be treated as ownerless-therefore-public."""
    import json as _json
    redis = MagicMock()
    mocker.patch("app.core.redis_client.redis_client", redis)
    redis.get.return_value = _json.dumps({"status": "queued"})
    resp = client.get("/backtest/jobs/abc123")
    assert resp.status_code == 404


def test_job_task_records_error_state(mocker):
    from app.tasks.backtest_tasks import run_backtest_job
    states = {}
    mocker.patch("app.tasks.backtest_tasks._set_state",
                 side_effect=lambda jid, doc: states.update({jid: doc}))
    mocker.patch("backtest.service.execute_run",
                 side_effect=RuntimeError("engine exploded"))
    with pytest.raises(RuntimeError):
        run_backtest_job({"strategy": "ema_crossover", "symbols": ["AAPL"],
                          "start": "2024-01-01", "end": "2025-01-01"}, "job-x")
    assert states["job-x"]["status"] == "error"
    assert "engine exploded" in states["job-x"]["detail"]


def test_job_task_never_stuck_queued_on_early_failure(mocker):
    """A failure before the engine even runs (bad payload, import error) must
    still move the job to running → error — never leave it 'queued' forever."""
    from app.tasks.backtest_tasks import run_backtest_job
    states = []
    mocker.patch("app.tasks.backtest_tasks._set_state",
                 side_effect=lambda jid, doc: states.append(doc))
    with pytest.raises(Exception):
        run_backtest_job({"strategy": "x"}, "job-z")  # missing start/end
    assert states[0]["status"] == "running"
    assert states[-1]["status"] == "error"


def test_job_task_records_done_state(mocker):
    from app.tasks.backtest_tasks import run_backtest_job
    states = {}
    mocker.patch("app.tasks.backtest_tasks._set_state",
                 side_effect=lambda jid, doc: states.update({jid: doc}))
    mocker.patch("backtest.service.execute_run", return_value={"metrics": {"ok": 1}})
    run_backtest_job({"strategy": "ema_crossover", "symbols": ["AAPL"],
                      "start": "2024-01-01", "end": "2025-01-01"}, "job-y")
    assert states["job-y"]["status"] == "done"
    assert states["job-y"]["result"]["metrics"]["ok"] == 1


def test_job_task_carries_owner_through_every_state(mocker):
    """owner rides in the Celery payload (not just the request's initial
    queued write) so a later job_status lookup can still gate on it."""
    from app.tasks.backtest_tasks import run_backtest_job
    states = []
    mocker.patch("app.tasks.backtest_tasks._set_state",
                 side_effect=lambda jid, doc: states.append(doc))
    mocker.patch("backtest.service.execute_run", return_value={"metrics": {"ok": 1}})
    run_backtest_job({"strategy": "ema_crossover", "symbols": ["AAPL"],
                      "start": "2024-01-01", "end": "2025-01-01",
                      "owner": "test@example.com"}, "job-owned")
    assert [doc["owner"] for doc in states] == ["test@example.com", "test@example.com"]
