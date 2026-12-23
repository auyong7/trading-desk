"""Tests for /risk API endpoints — broker, Redis, and DB boundaries mocked."""
import json
from unittest.mock import MagicMock

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.core.auth import get_current_user
from app.main import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def _override_get_current_user():
    app.dependency_overrides[get_current_user] = lambda: "test@example.com"
    yield
    app.dependency_overrides.pop(get_current_user, None)


@pytest.fixture(autouse=True)
def _bypass_ai_rate_limit(mocker):
    mocker.patch("app.api.ai.consume_rate_limit", return_value=True)
    mocker.patch("app.api.ai.consume_daily_limit", return_value=True)


@pytest.fixture
def redis_mock(mocker):
    redis = MagicMock()
    redis.get.return_value = None
    mocker.patch("app.api.risk.redis_client", redis)
    return redis


def test_metrics_unconfigured_broker(redis_mock, mocker):
    mocker.patch("app.api.risk.broker_enabled", return_value=False)
    resp = client.get("/risk/metrics")
    assert resp.status_code == 200
    body = resp.json()
    assert body["broker"] == "unconfigured"
    assert body["thresholds"]["var_95_pct"] == 3.0


def test_metrics_served_from_cache(redis_mock):
    redis_mock.get.return_value = json.dumps({"equity": 5.0, "metrics": {}, "halted": None})
    resp = client.get("/risk/metrics")
    assert resp.status_code == 200
    assert resp.json()["cached"] is True


def test_history_shape(mocker):
    conn = MagicMock()
    conn.__enter__ = MagicMock(return_value=conn)
    conn.__exit__ = MagicMock(return_value=False)
    conn.execute.return_value.fetchall.return_value = []
    # A bare MagicMock's in_transaction() is truthy by default, which makes
    # the ORM Session (used internally by broker_enabled()'s settings
    # lookup) think this fresh connection already has a leaked transaction
    # open, emitting a spurious SAWarning — tell it what a real fresh
    # connection would say.
    conn.in_transaction.return_value = False
    mocker.patch("app.api.risk.sync_engine.connect", return_value=conn)
    mocker.patch("app.api.risk.get_effective_bool", return_value=True)  # paper
    resp = client.get("/risk/history?days=30")
    assert resp.status_code == 200
    assert resp.json() == {"days": 30, "count": 0, "points": []}


def test_history_falls_back_to_hourly_buckets_under_two_days(mocker):
    from datetime import datetime, timezone

    def _row(hour):
        return (datetime(2026, 11, 10, hour, tzinfo=timezone.utc), 100.0 + hour, 450.0)

    daily = [_row(0)]  # <2 daily rows -> chart can't draw a line
    hourly = [_row(9), _row(10), _row(11)]
    conn = MagicMock()
    conn.__enter__ = MagicMock(return_value=conn)
    conn.__exit__ = MagicMock(return_value=False)
    conn.in_transaction.return_value = False
    conn.execute.return_value.fetchall.side_effect = [daily, hourly]
    mocker.patch("app.api.risk.sync_engine.connect", return_value=conn)
    mocker.patch("app.api.risk.get_effective_bool", return_value=True)  # paper

    resp = client.get("/risk/history?days=30")

    assert resp.status_code == 200
    body = resp.json()
    assert body["count"] == 3
    assert [p["equity"] for p in body["points"]] == [109.0, 110.0, 111.0]
    # The bucket unit is f-string-interpolated into the SQL: only these two are allowed.
    sql = [s for s in (str(c.args[0]) for c in conn.execute.call_args_list)
           if "equity_snapshots" in s]
    assert len(sql) == 2
    assert "date_trunc('day', time)" in sql[0]
    assert "date_trunc('hour', time)" in sql[1]


@pytest.mark.parametrize("unit", ["minute", "week", "Day", "day ", "", "day', time); --"])
def test_bucketed_rejects_units_other_than_day_or_hour(unit):
    from app.api.risk import _bucketed
    conn = MagicMock()
    with pytest.raises(KeyError):
        _bucketed(conn, unit, 30)
    conn.execute.assert_not_called()


# ─── /risk/history bucketing against real equity_snapshots rows ──────────────
# Runs on the conftest scratch DB (`<db>_test`); the fixture refuses to touch
# anything else before it deletes rows.

@pytest.fixture
def equity_snapshots_table(db_ok, mocker):
    from sqlalchemy import text

    from app.core.database import sync_engine
    assert sync_engine.url.database.endswith("_test"), "refusing to touch a non-scratch DB"
    mocker.patch("app.api.risk.broker_enabled", return_value=False)  # no catch-up write

    def clear():
        with sync_engine.begin() as conn:
            conn.execute(text("DELETE FROM equity_snapshots"))

    clear()
    yield sync_engine
    clear()


def _seed(engine, offsets):
    """offsets: (days_back, hour_of_day) pairs relative to today's midnight."""
    from sqlalchemy import text
    with engine.begin() as conn:
        for i, (days_back, hour) in enumerate(offsets):
            conn.execute(text("""
                INSERT INTO equity_snapshots (time, equity, spy_close)
                VALUES (date_trunc('day', NOW()) - make_interval(days => :d)
                        + make_interval(hours => :h), :eq, 450)
            """), {"d": days_back, "h": hour, "eq": 100 + i})


def test_history_hourly_points_when_under_two_days_of_snapshots(equity_snapshots_table):
    # Four snapshots, all on yesterday's calendar day: one day bucket, so the
    # chart would get a single point without the hourly fallback.
    _seed(equity_snapshots_table, [(1, 1), (1, 2), (1, 3), (1, 4)])

    body = client.get("/risk/history?days=30").json()

    assert body["count"] == 4
    assert [p["equity"] for p in body["points"]] == [100.0, 101.0, 102.0, 103.0]


def test_history_shows_only_the_current_mode(equity_snapshots_table, mocker):
    """External audit JR-2: paper and live equity must not share a curve."""
    from sqlalchemy import text
    _seed(equity_snapshots_table, [(1, 1), (1, 2)])
    with equity_snapshots_table.begin() as conn:
        conn.execute(text("UPDATE equity_snapshots SET paper = false WHERE equity = 101"))
    for paper, expected in ((True, [100.0]), (False, [101.0])):
        mocker.patch("app.api.risk.get_effective_bool", return_value=paper)
        points = client.get("/risk/history?days=30").json()["points"]
        assert [p["equity"] for p in points] == expected


def test_history_keeps_daily_buckets_with_two_or_more_days(equity_snapshots_table):
    # Two snapshots on each of three days; the later one in each day must win.
    _seed(equity_snapshots_table,
          [(3, 1), (3, 5), (2, 1), (2, 5), (1, 1), (1, 5)])

    body = client.get("/risk/history?days=30").json()

    assert body["count"] == 3
    assert [p["equity"] for p in body["points"]] == [101.0, 103.0, 105.0]


def test_greeks_zero_without_options():
    resp = client.get("/risk/greeks")
    assert resp.status_code == 200
    body = resp.json()
    assert body["delta"] == 0.0
    assert "note" in body


def test_scenarios_listing():
    resp = client.get("/risk/stress-test/scenarios")
    assert resp.status_code == 200
    names = {s["name"] for s in resp.json()["scenarios"]}
    assert "2020_covid_crash" in names and len(names) == 4


def test_stress_test_with_body_positions(mocker):
    mocker.patch("app.api.risk._returns_frame", return_value=pd.DataFrame())
    resp = client.post("/risk/stress-test", json={
        "scenario": "2020_covid_crash",
        "positions": [{"symbol": "AAPL", "market_value": 10_000}],
    })
    assert resp.status_code == 200
    body = resp.json()
    # beta defaults to 1.0 without history: -34% of 10k
    assert body["portfolio_pnl"] == pytest.approx(-3400.0)
    assert body["positions"][0]["symbol"] == "AAPL"


def test_stress_test_requires_scenario_or_shock():
    resp = client.post("/risk/stress-test", json={
        "positions": [{"symbol": "AAPL", "market_value": 1000}]})
    assert resp.status_code == 400


def test_stress_test_unknown_scenario(mocker):
    mocker.patch("app.api.risk._returns_frame", return_value=pd.DataFrame())
    resp = client.post("/risk/stress-test", json={
        "scenario": "1929", "positions": [{"symbol": "A", "market_value": 1}]})
    assert resp.status_code == 400


def test_stress_test_no_positions_no_broker(mocker):
    mocker.patch("app.api.risk.broker_enabled", return_value=False)
    resp = client.post("/risk/stress-test", json={"scenario": "2020_covid_crash"})
    assert resp.status_code == 503


def test_hedge_requires_ai(mocker):
    mocker.patch("app.api.risk.ai_enabled", return_value=False)
    resp = client.post("/risk/hedge-recommendations", json={
        "positions": [{"symbol": "AAPL", "market_value": 1000}]})
    assert resp.status_code == 503


def test_hedge_with_mocked_analyst(redis_mock, mocker):
    mocker.patch("app.api.risk.ai_enabled", return_value=True)
    mocker.patch("app.api.risk.broker_enabled", return_value=False)
    analyst = MagicMock()
    analyst.recommend_hedges.return_value = "Buy SPY puts."
    mocker.patch("app.api.risk.get_analyst", return_value=analyst)
    resp = client.post("/risk/hedge-recommendations", json={
        "positions": [{"symbol": "AAPL", "market_value": 1000}]})
    assert resp.status_code == 200
    assert resp.json()["recommendation"] == "Buy SPY puts."


def test_hedge_is_ai_rate_limited(mocker):
    mocker.patch("app.api.ai.consume_rate_limit", return_value=False)
    analyst = mocker.patch("app.api.risk.get_analyst")
    resp = client.post("/risk/hedge-recommendations", json={
        "positions": [{"symbol": "AAPL", "market_value": 1000}]})
    assert resp.status_code == 429
    analyst.assert_not_called()
