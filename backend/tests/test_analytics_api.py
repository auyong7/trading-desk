"""Tests for /analytics API endpoints — DB, Redis, and AI boundaries mocked."""
from datetime import datetime
from unittest.mock import MagicMock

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

_TRADE_ROW = (
    1, "AAPL", "momentum", "long", 10.0, datetime(2026, 6, 1, 10), 100.0, "b1",
    datetime(2026, 6, 3, 15), 110.0, "s1", 0.0, 100.0, 10.0, 500.0, 2, None,
    72.5, None, "bull", "large_cap", None, True, None,
    "market", "simple", "close", "manual",  # exit order
)


@pytest.fixture(autouse=True)
def _bypass_ai_rate_limit(mocker):
    """The conn fixture patches the shared sync_engine, which the limiter's
    DB-backed setting lookup also uses, so stub the whole limiter."""
    return mocker.patch("app.api.ai.enforce_ai_rate_limit")


def _trade_row(id_, realized_pnl, setup_id=None):
    return (
        id_, "AAPL", "momentum", "long", 10.0, datetime(2026, 6, 1, 10), 100.0, f"b{id_}",
        datetime(2026, 6, 3, 15), 110.0, f"s{id_}", 0.0, realized_pnl, 10.0, 500.0, 2, None,
        72.5, setup_id, "bull", "large_cap", None, True, None,
        "market", "simple", "close", "manual",  # exit order
    )


@pytest.fixture
def conn(mocker):
    conn = MagicMock()
    conn.__enter__ = MagicMock(return_value=conn)
    conn.__exit__ = MagicMock(return_value=False)
    conn.execute.return_value.fetchall.return_value = []
    mocker.patch("app.api.analytics.sync_engine.connect", return_value=conn)
    mocker.patch("app.api.analytics.sync_engine.begin", return_value=conn)
    mocker.patch("app.api.analytics.get_effective_bool", return_value=True)  # paper
    return conn


@pytest.fixture
def redis_mock(mocker):
    redis = MagicMock()
    redis.get.return_value = None
    mocker.patch("app.api.analytics.redis_client", redis)
    return redis


def test_trades_listing_shape(conn):
    conn.execute.return_value.fetchall.return_value = [_TRADE_ROW]
    resp = client.get("/analytics/trades")
    assert resp.status_code == 200
    body = resp.json()
    assert body["count"] == 1
    trade = body["trades"][0]
    assert trade["symbol"] == "AAPL"
    assert trade["realized_pnl"] == 100.0
    assert trade["exit_reason"] == "manual"
    assert trade["entry_date"].startswith("2026-06-01")


def test_sync_reports_created_and_total(conn, mocker):
    mocker.patch("app.api.analytics.sync_trades", return_value=3)
    conn.execute.return_value.scalar.return_value = 7
    resp = client.post("/analytics/sync")
    assert resp.status_code == 200
    assert resp.json() == {"created": 3, "total_trades": 7}


def test_summary_all_dimensions_and_bad_dimension(conn):
    conn.execute.return_value.fetchall.return_value = [_TRADE_ROW]
    resp = client.get("/analytics/summary")
    assert resp.status_code == 200
    body = resp.json()
    assert body["overall"]["num_trades"] == 1
    assert "strategy" in body["slices"] and "holding_bucket" in body["slices"]

    assert client.get("/analytics/summary?dimension=strategy").status_code == 200
    assert client.get("/analytics/summary?dimension=bogus").status_code == 400


def test_edge_report_note_below_minimum(conn):
    conn.execute.return_value.fetchall.return_value = [_TRADE_ROW]
    resp = client.get("/analytics/edge-report")
    assert resp.status_code == 200
    assert "at least" in resp.json()["note"]


def test_ai_strike_rate_splits_setup_trades_from_baseline(conn):
    conn.execute.return_value.fetchall.return_value = [
        _trade_row(1, 100.0, setup_id="ai:AAPL:2026-06-01"),  # AI win
        _trade_row(2, -50.0, setup_id="ai:AAPL:2026-06-02"),  # AI loss
        _trade_row(3, 20.0),                                  # baseline win, no setup_id
    ]
    resp = client.get("/analytics/ai-strike-rate")
    assert resp.status_code == 200
    body = resp.json()
    assert body["ai_setups"]["num_trades"] == 2
    assert body["ai_setups"]["win_rate_pct"] == 50.0
    assert body["baseline"]["num_trades"] == 1
    assert body["baseline"]["win_rate_pct"] == 100.0


def test_ai_strike_rate_empty_when_no_trades(conn):
    resp = client.get("/analytics/ai-strike-rate")
    assert resp.status_code == 200
    body = resp.json()
    assert body["ai_setups"]["num_trades"] == 0
    assert body["baseline"]["num_trades"] == 0


def test_wash_sales_and_year_report(conn):
    resp = client.get("/analytics/wash-sales")
    assert resp.status_code == 200
    assert resp.json() == {"violations": []}
    resp = client.get("/analytics/wash-sales?year=2026")
    assert resp.status_code == 200
    assert resp.json()["year"] == 2026


def test_tax_export_is_csv_attachment(conn):
    conn.execute.return_value.fetchall.return_value = [_TRADE_ROW]
    resp = client.get("/analytics/tax-export?year=2026")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/csv")
    assert "form8949_2026_not_for_filing.csv" in resp.headers["content-disposition"]
    assert resp.text.splitlines()[1].startswith("description,")
    assert "AAPL" in resp.text


def test_performance_endpoint_shape(conn):
    resp = client.get("/analytics/performance")
    assert resp.status_code == 200
    assert resp.json()["days"] == 0


def test_post_mortem_404_and_ai_disabled(conn, mocker):
    conn.execute.return_value.fetchone.return_value = None
    resp = client.post("/analytics/trades/99/post-mortem", json={})
    assert resp.status_code == 404

    conn.execute.return_value.fetchone.return_value = _TRADE_ROW
    mocker.patch("app.api.analytics.ai_enabled", return_value=False)
    resp = client.post("/analytics/trades/1/post-mortem", json={"notes": "late entry"})
    assert resp.status_code == 503


def test_post_mortem_persists_review(conn, mocker):
    conn.execute.return_value.fetchone.return_value = _TRADE_ROW
    mocker.patch("app.api.analytics.ai_enabled", return_value=True)
    analyst = MagicMock()
    analyst.trade_post_mortem.return_value = "1. Right...\n2. Wrong...\n3. Lesson..."
    mocker.patch("app.api.analytics.get_analyst", return_value=analyst)
    resp = client.post("/analytics/trades/1/post-mortem", json={"notes": "chased"})
    assert resp.status_code == 200
    assert resp.json()["post_mortem"].startswith("1. Right")
    # UPDATE trades ... executed inside the begin() context
    update_sqls = [str(c.args[0]) for c in conn.execute.call_args_list
                   if "UPDATE trades" in str(c.args[0])]
    assert update_sqls


def test_digest_served_from_cache(conn, redis_mock):
    redis_mock.get.return_value = '{"digest": "cached digest", "stats": {}}'
    resp = client.get("/analytics/digest")
    assert resp.status_code == 200
    body = resp.json()
    assert body["cached"] is True and body["digest"] == "cached digest"


def test_digest_without_trades(conn, redis_mock):
    resp = client.get("/analytics/digest")
    assert resp.status_code == 200
    assert resp.json()["digest"] is None


def test_digest_cache_miss_without_refresh_does_not_call_ai(conn, redis_mock, mocker):
    """The plain (non-refresh) GET must never call Claude, even with
    journaled trades present — only ?refresh=true may generate."""
    conn.execute.return_value.fetchall.return_value = [_TRADE_ROW]
    mocker.patch("app.api.analytics.ai_enabled", return_value=True)
    analyst = MagicMock()
    mocker.patch("app.api.analytics.get_analyst", return_value=analyst)
    resp = client.get("/analytics/digest")
    assert resp.status_code == 200
    body = resp.json()
    assert body["cached"] is False
    assert body["digest"] is None
    analyst.weekly_digest.assert_not_called()


def test_digest_refresh_without_trades_reports_detail(conn, redis_mock):
    resp = client.get("/analytics/digest?refresh=true")
    assert resp.status_code == 200
    assert resp.json()["digest"] is None
    assert "sync" in resp.json()["detail"]


def test_digest_refresh_generates_with_trades(conn, redis_mock, mocker):
    conn.execute.return_value.fetchall.return_value = [_TRADE_ROW]
    mocker.patch("app.api.analytics.ai_enabled", return_value=True)
    analyst = MagicMock()
    analyst.weekly_digest.return_value = "Solid week"
    mocker.patch("app.api.analytics.get_analyst", return_value=analyst)
    resp = client.get("/analytics/digest?refresh=true")
    assert resp.status_code == 200
    body = resp.json()
    assert body["cached"] is False
    assert body["digest"] == "Solid week"


def test_post_mortem_is_ai_rate_limited(conn, _bypass_ai_rate_limit, mocker):
    from fastapi import HTTPException
    conn.execute.return_value.fetchone.return_value = _TRADE_ROW
    _bypass_ai_rate_limit.side_effect = HTTPException(status_code=429, detail="limit")
    analyst = mocker.patch("app.api.analytics.get_analyst")
    resp = client.post("/analytics/trades/1/post-mortem", json={})
    assert resp.status_code == 429
    _bypass_ai_rate_limit.assert_called_once_with("test@example.com")
    analyst.assert_not_called()


def test_tax_reports_cover_only_the_current_mode(conn, mocker):
    """External audit JR-2: paper trades don't belong in a live tax report."""
    mocker.patch("app.api.analytics.get_effective_bool", return_value=False)
    for url in ("/analytics/wash-sales?year=2026", "/analytics/tax-export?year=2026"):
        assert client.get(url).status_code == 200
        sql, params = conn.execute.call_args.args
        assert "paper = :paper" in str(sql) and params["paper"] is False


def test_performance_covers_only_the_current_mode(conn, mocker):
    mocker.patch("app.api.analytics.get_effective_bool", return_value=False)
    client.get("/analytics/performance")
    sql, params = conn.execute.call_args.args
    assert "paper = :paper" in str(sql) and params["paper"] is False
