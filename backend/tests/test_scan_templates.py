"""Pre-built scan templates (§5.6 / audit roadmap P1-10)."""
import json
from datetime import date, timedelta
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from analysis import scanner
from app.core.auth import get_current_user
from app.main import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def _override_get_current_user():
    app.dependency_overrides[get_current_user] = lambda: "test@example.com"
    yield
    app.dependency_overrides.pop(get_current_user, None)


def test_five_templates_defined():
    assert set(scanner.TEMPLATES) == {
        "high_score_momentum", "oversold_quality", "options_flow_surge",
        "earnings_momentum", "sector_leader",
    }
    for spec in scanner.TEMPLATES.values():
        assert spec["name"] and spec["description"] and callable(spec["run"])


def test_high_score_momentum_filters_on_score_and_volume(mocker):
    scores = {"AAA": 80.0, "BBB": 90.0, "CCC": 70.0}
    mocker.patch("analysis.scanner._volume_ratios",
                 side_effect=lambda conn, symbols: {"AAA": 2.0, "BBB": 1.0})
    results = scanner._high_score_momentum(MagicMock(), scores)
    assert [r["symbol"] for r in results] == ["AAA"]  # BBB fails volume, CCC score
    assert results[0]["volume_ratio"] == 2.0


def test_oversold_quality_needs_low_rsi(mocker):
    scores = {"AAA": 65.0, "BBB": 65.0, "CCC": 40.0}
    mocker.patch("analysis.scanner._rsi14_batch",
                 side_effect=lambda conn, symbols: {"AAA": 30.0, "BBB": 50.0})
    results = scanner._oversold_quality(MagicMock(), scores)
    assert [r["symbol"] for r in results] == ["AAA"]


def test_earnings_momentum_uses_calendar(mocker):
    redis = MagicMock()
    in_3_days = (date.today() + timedelta(days=3)).isoformat()
    redis.hmget.side_effect = lambda key, syms: [in_3_days if sym == "AAA" else None for sym in syms]
    mocker.patch("analysis.scanner.redis_client", redis)
    results = scanner._earnings_momentum(MagicMock(), {"AAA": 70.0, "BBB": 70.0})
    assert [r["symbol"] for r in results] == ["AAA"]
    assert results[0]["earnings_in_days"] == 3


def test_sector_leader_takes_top_decile_per_sector(mocker):
    scores = {f"S{i}": 50.0 + i for i in range(12)}       # S11 best
    scores["LONELY"] = 99.0                                # sector with < 3 members
    sectors = {sym: "Information Technology" for sym in scores if sym != "LONELY"}
    sectors["LONELY"] = "Energy"
    mocker.patch("ingest.sectors.get_sectors", return_value=sectors)
    results = scanner._sector_leader(MagicMock(), scores)
    assert [r["symbol"] for r in results] == ["S11"]      # 12 // 10 = 1 leader
    assert results[0]["sector"] == "Information Technology"


def test_run_and_cache_scan_roundtrip(mocker, db_ok):
    store = {}
    redis = MagicMock()
    redis.setex.side_effect = lambda k, ttl, v: store.__setitem__(k, v)
    redis.get.side_effect = lambda k: store.get(k)
    mocker.patch("analysis.scanner.redis_client", redis)
    mocker.patch("analysis.scanner.cached_scores", return_value={})
    doc = scanner.run_and_cache_scan("high_score_momentum")
    assert doc["count"] == 0 and doc["template"] == "high_score_momentum"
    assert scanner.get_cached_scan("high_score_momentum")["count"] == 0


# ─── API surface ─────────────────────────────────────────────────────────────

def test_scan_templates_endpoint_lists_five():
    resp = client.get("/data/scan-templates")
    assert resp.status_code == 200
    assert len(resp.json()["templates"]) == 5


def test_scan_endpoint_unknown_template_404():
    resp = client.get("/data/scan", params={"template": "nope"})
    assert resp.status_code == 404


def test_scan_endpoint_serves_cache(mocker):
    cached = {"template": "sector_leader", "count": 1,
              "results": [{"symbol": "AAPL", "score": 88.0}]}
    mocker.patch("analysis.scanner.redis_client",
                 MagicMock(get=MagicMock(return_value=json.dumps(cached))))
    resp = client.get("/data/scan", params={"template": "sector_leader"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["cached"] is True
    assert body["results"][0]["symbol"] == "AAPL"
