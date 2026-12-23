"""Multi-timeframe score aggregation (§5.4 / audit roadmap P1-6)."""
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from analysis.mtf import WEIGHTS, compute_mtf, resample_ohlcv
from app.core.auth import get_current_user
from app.main import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def _override_get_current_user():
    app.dependency_overrides[get_current_user] = lambda: "test@example.com"
    yield
    app.dependency_overrides.pop(get_current_user, None)


def _daily(n: int = 800, trend: str = "up") -> pd.DataFrame:
    np.random.seed(7)
    t0 = datetime(2022, 1, 3, tzinfo=timezone.utc)
    rows = []
    for i in range(n):
        drift = i * 0.4 if trend == "up" else (n - i) * 0.4
        close = 100.0 + drift + np.random.uniform(-0.3, 0.3)
        rows.append({"time": t0 + timedelta(days=i), "open": close - 0.2,
                     "high": close + 0.5, "low": close - 0.5,
                     "close": close, "volume": 1_000_000})
    return pd.DataFrame(rows)


def test_resample_weekly_reduces_bar_count():
    daily = _daily(140)
    weekly = resample_ohlcv(daily, "W-FRI")
    assert 15 <= len(weekly) <= 25
    assert weekly["high"].max() == daily["high"].max()
    assert weekly["volume"].sum() == daily["volume"].sum()


def test_mtf_uptrend_is_aligned_bull():
    result = compute_mtf(_daily(800, "up"))
    assert set(result["by_timeframe"]) == {"1D", "1W", "1M"}  # no hourly data
    assert result["composite"] > 60
    assert result["alignment"] == "aligned_bull"


def test_mtf_downtrend_is_aligned_bear():
    result = compute_mtf(_daily(800, "down"))
    assert result["composite"] < 40
    assert result["alignment"] == "aligned_bear"


def test_mtf_short_history_drops_monthly_and_redistributes():
    result = compute_mtf(_daily(300, "up"))   # ~14 months: 1M frame too short
    assert "1M" not in result["by_timeframe"]
    assert {"1D", "1W"} <= set(result["by_timeframe"])
    assert result["composite"] > 50


def test_mtf_empty_frame_neutral():
    result = compute_mtf(pd.DataFrame(columns=["time", "open", "high", "low",
                                               "close", "volume"]))
    assert result == {"composite": 50.0, "by_timeframe": {}, "alignment": "mixed"}


def test_weights_cover_plan_timeframes():
    assert WEIGHTS == {"1M": 0.30, "1W": 0.30, "1D": 0.25, "4H": 0.15}


# ─── API surface ─────────────────────────────────────────────────────────────

def test_mtf_endpoint_serves_cache(mocker):
    doc = {"by_timeframe": {"1D": 72.0, "1W": 68.0}, "alignment": "aligned_bull"}
    mocker.patch("app.api.data.screener.redis_client",
                 MagicMock(get=MagicMock(return_value=json.dumps(doc))))
    resp = client.get("/data/mtf/nvda")
    assert resp.status_code == 200
    assert resp.json()["symbol"] == "NVDA"
    assert resp.json()["alignment"] == "aligned_bull"


def test_mtf_endpoint_404_when_uncached(mocker):
    mocker.patch("app.api.data.screener.redis_client",
                 MagicMock(get=MagicMock(return_value=None)))
    assert client.get("/data/mtf/ZZZZ").status_code == 404
