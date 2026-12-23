from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import text

from ingest.fmp_ratios import (
    _to_decimal,
    delete_stale_fmp_ratios_cache,
    fetch_fmp_ratios,
    ingest_fmp_ratios,
)


def test_to_decimal_none():
    assert _to_decimal(None) is None


def test_to_decimal_rounds_to_4_places():
    assert _to_decimal(36.526255707762566) == Decimal("36.5263")


def test_to_decimal_invalid_returns_none():
    assert _to_decimal("not-a-number") is None


@pytest.mark.asyncio
async def test_fetch_fmp_ratios_returns_none_without_key(mocker):
    mocker.patch("ingest.fmp_ratios.settings.FMP_API_KEY", "")
    assert await fetch_fmp_ratios("AAPL") is None


@pytest.mark.asyncio
async def test_fetch_fmp_ratios_returns_none_when_budget_exhausted(mocker, caplog):
    mocker.patch("ingest.fmp_ratios.settings.FMP_API_KEY", "fake-key")
    mocker.patch("ingest.fmp_ratios.get_daily_call_count", return_value=239)
    record = mocker.patch("ingest.fmp_ratios.record_daily_api_call")
    with caplog.at_level("WARNING"):
        assert await fetch_fmp_ratios("AAPL") is None
    record.assert_not_called()  # budget check happens before any call is spent
    assert "budget exhausted" in caplog.text
    assert "AAPL" in caplog.text


def _mock_response(mocker, payload):
    resp = mocker.MagicMock()
    resp.status_code = 200
    resp.json.return_value = payload
    resp.raise_for_status = mocker.MagicMock()
    return resp


@pytest.mark.asyncio
async def test_fetch_fmp_ratios_parses_and_skips_unreported_quarter(mocker):
    """earnings is sorted newest-first and can lead with a future,
    not-yet-reported quarter (epsActual null) — the first entry that
    actually has an epsActual is the one that should feed eps_beat_pct."""
    mocker.patch("ingest.fmp_ratios.settings.FMP_API_KEY", "fake-key")
    mocker.patch("ingest.fmp_ratios.get_daily_call_count", return_value=0)
    mocker.patch("ingest.fmp_ratios.record_daily_api_call")

    responses = {
        "ratios-ttm": [{"priceToEarningsRatioTTM": 36.526255707762566}],
        "key-metrics-ttm": [{"evToEBITDATTM": 28.158281989720212}],
        "earnings": [
            {"date": "2026-10-29", "epsActual": None, "epsEstimated": 1.98},
            {"date": "2026-07-30", "epsActual": 2.02, "epsEstimated": 1.89},
        ],
    }

    async def fake_get(url, params):
        endpoint = url.rsplit("/", 1)[-1]
        return _mock_response(mocker, responses[endpoint])

    mock_client = mocker.AsyncMock()
    mock_client.get = mocker.AsyncMock(side_effect=fake_get)
    mock_client.__aenter__ = mocker.AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = mocker.AsyncMock(return_value=False)
    mocker.patch("ingest.fmp_ratios.httpx.AsyncClient", return_value=mock_client)

    data = await fetch_fmp_ratios("AAPL")
    assert data["pe_ratio"] == Decimal("36.5263")
    assert data["ev_ebitda"] == Decimal("28.1583")
    assert data["eps_actual"] == Decimal("2.02")
    assert data["eps_estimate"] == Decimal("1.89")
    assert data["eps_beat_pct"] == Decimal("6.8783")  # (2.02 - 1.89) / 1.89 * 100
    assert data["report_date"] == date(2026, 7, 30)


@pytest.mark.asyncio
async def test_fetch_fmp_ratios_no_reported_quarter_leaves_eps_fields_none(mocker):
    mocker.patch("ingest.fmp_ratios.settings.FMP_API_KEY", "fake-key")
    mocker.patch("ingest.fmp_ratios.get_daily_call_count", return_value=0)
    mocker.patch("ingest.fmp_ratios.record_daily_api_call")

    responses = {
        "ratios-ttm": [{"priceToEarningsRatioTTM": 10.0}],
        "key-metrics-ttm": [{"evToEBITDATTM": 5.0}],
        "earnings": [{"date": "2026-10-29", "epsActual": None, "epsEstimated": 1.98}],
    }

    async def fake_get(url, params):
        return _mock_response(mocker, responses[url.rsplit("/", 1)[-1]])

    mock_client = mocker.AsyncMock()
    mock_client.get = mocker.AsyncMock(side_effect=fake_get)
    mock_client.__aenter__ = mocker.AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = mocker.AsyncMock(return_value=False)
    mocker.patch("ingest.fmp_ratios.httpx.AsyncClient", return_value=mock_client)

    data = await fetch_fmp_ratios("AAPL")
    assert data["eps_actual"] is None
    assert data["eps_beat_pct"] is None
    assert data["pe_ratio"] == Decimal("10")


@pytest.mark.asyncio
async def test_ingest_fmp_ratios_returns_cached_row_without_fetching(mocker):
    cached = {"pe_ratio": Decimal("1"), "ev_ebitda": None, "eps_actual": None,
              "eps_estimate": None, "eps_beat_pct": None, "report_date": None}
    mocker.patch("ingest.fmp_ratios.get_cached_fmp_ratios", return_value=cached)
    fetch = mocker.patch("ingest.fmp_ratios.fetch_fmp_ratios")

    mock_session = mocker.AsyncMock()
    result = await ingest_fmp_ratios("AAPL", mock_session)

    assert result == cached
    fetch.assert_not_called()
    mock_session.execute.assert_not_called()


@pytest.mark.asyncio
async def test_ingest_fmp_ratios_fetches_and_caches_on_miss(mocker):
    mocker.patch("ingest.fmp_ratios.get_cached_fmp_ratios", return_value=None)
    fresh = {"pe_ratio": Decimal("2"), "ev_ebitda": Decimal("3"), "eps_actual": None,
             "eps_estimate": None, "eps_beat_pct": None, "report_date": None}
    mocker.patch("ingest.fmp_ratios.fetch_fmp_ratios", return_value=fresh)

    mock_session = mocker.AsyncMock()
    result = await ingest_fmp_ratios("aapl", mock_session)

    assert result == fresh
    mock_session.execute.assert_awaited_once()
    mock_session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_ingest_fmp_ratios_returns_none_on_fetch_failure(mocker):
    mocker.patch("ingest.fmp_ratios.get_cached_fmp_ratios", return_value=None)
    mocker.patch("ingest.fmp_ratios.fetch_fmp_ratios", return_value=None)

    mock_session = mocker.AsyncMock()
    assert await ingest_fmp_ratios("AAPL", mock_session) is None
    mock_session.execute.assert_not_called()


@pytest.mark.asyncio
async def test_delete_stale_fmp_ratios_cache_deletes_and_commits(mocker):
    """The table is only ever looked up with day == today (get_cached_fmp_ratios,
    app/api/data.py's get_fundamentals) — nothing older is retention-worthy, so
    this is the only thing standing between the table and unbounded growth."""
    mock_result = mocker.MagicMock()
    mock_result.rowcount = 42
    mock_session = mocker.AsyncMock()
    mock_session.execute = mocker.AsyncMock(return_value=mock_result)

    deleted = await delete_stale_fmp_ratios_cache(mock_session)

    assert deleted == 42
    mock_session.execute.assert_awaited_once()
    mock_session.commit.assert_awaited_once()


def test_delete_stale_fmp_ratios_cache_deletes_old_rows_keeps_same_day(db_ok):
    """Against a real DB: a row more than 7 days old is deleted, a same-day
    row survives."""
    import asyncio

    from app.core.database import AsyncSessionLocal, sync_engine

    stale_day = date.today() - timedelta(days=10)
    today = date.today()

    with sync_engine.begin() as conn:
        conn.execute(text("DELETE FROM fmp_ratios_cache WHERE symbol = 'TSTFR'"))
        conn.execute(text(
            "INSERT INTO fmp_ratios_cache (symbol, day, fetched_at) "
            "VALUES ('TSTFR', :day, now())"
        ), {"day": stale_day})
        conn.execute(text(
            "INSERT INTO fmp_ratios_cache (symbol, day, fetched_at) "
            "VALUES ('TSTFR', :day, now())"
        ), {"day": today})

    try:
        async def _run():
            async with AsyncSessionLocal() as session:
                return await delete_stale_fmp_ratios_cache(session)

        asyncio.run(_run())

        with sync_engine.begin() as conn:
            remaining = conn.execute(text(
                "SELECT day FROM fmp_ratios_cache WHERE symbol = 'TSTFR'"
            )).fetchall()

        assert [row.day for row in remaining] == [today]
    finally:
        with sync_engine.begin() as conn:
            conn.execute(text("DELETE FROM fmp_ratios_cache WHERE symbol = 'TSTFR'"))
