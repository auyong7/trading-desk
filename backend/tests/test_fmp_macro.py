from datetime import date

import pytest

from ingest.fmp_macro import fetch_treasury_rates, fetch_vix_quote


def _mock_response(mocker, payload):
    resp = mocker.MagicMock()
    resp.status_code = 200
    resp.json.return_value = payload
    resp.raise_for_status = mocker.MagicMock()
    return resp


def _mock_client(mocker, payload):
    mock_client = mocker.AsyncMock()
    mock_client.get = mocker.AsyncMock(return_value=_mock_response(mocker, payload))
    mock_client.__aenter__ = mocker.AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = mocker.AsyncMock(return_value=False)
    mocker.patch("ingest.fmp_macro.httpx.AsyncClient", return_value=mock_client)
    return mock_client


@pytest.mark.asyncio
async def test_fetch_vix_quote_returns_none_without_key(mocker):
    mocker.patch("ingest.fmp_macro.settings.FMP_API_KEY", "")
    assert await fetch_vix_quote() is None


@pytest.mark.asyncio
async def test_fetch_vix_quote_returns_none_when_budget_exhausted(mocker, caplog):
    mocker.patch("ingest.fmp_macro.settings.FMP_API_KEY", "fake-key")
    mocker.patch("ingest.fmp_macro.get_daily_call_count", return_value=240)
    record = mocker.patch("ingest.fmp_macro.record_daily_api_call")
    with caplog.at_level("WARNING"):
        assert await fetch_vix_quote() is None
    record.assert_not_called()
    assert "budget exhausted" in caplog.text


@pytest.mark.asyncio
async def test_fetch_vix_quote_parses_price_and_et_date(mocker):
    mocker.patch("ingest.fmp_macro.settings.FMP_API_KEY", "fake-key")
    mocker.patch("ingest.fmp_macro.settings.TZ", "America/New_York")
    mocker.patch("ingest.fmp_macro.get_daily_call_count", return_value=0)
    mocker.patch("ingest.fmp_macro.record_daily_api_call")
    # 1789141351 UTC == 2026-09-11 11:42:31 America/New_York
    _mock_client(mocker, [{"symbol": "^VIX", "price": 15.75, "timestamp": 1789141351}])

    row = await fetch_vix_quote()
    assert row == {"date": "2026-09-11", "series_id": "VIXCLS", "value": 15.75}


@pytest.mark.asyncio
async def test_fetch_vix_quote_returns_none_on_empty_response(mocker):
    mocker.patch("ingest.fmp_macro.settings.FMP_API_KEY", "fake-key")
    mocker.patch("ingest.fmp_macro.get_daily_call_count", return_value=0)
    mocker.patch("ingest.fmp_macro.record_daily_api_call")
    _mock_client(mocker, [])
    assert await fetch_vix_quote() is None


@pytest.mark.asyncio
async def test_fetch_treasury_rates_returns_empty_without_key(mocker):
    mocker.patch("ingest.fmp_macro.settings.FMP_API_KEY", "")
    assert await fetch_treasury_rates(observation_start=date(2026, 9, 1)) == []


@pytest.mark.asyncio
async def test_fetch_treasury_rates_maps_yield_fields_to_series_ids(mocker):
    mocker.patch("ingest.fmp_macro.settings.FMP_API_KEY", "fake-key")
    mocker.patch("ingest.fmp_macro.get_daily_call_count", return_value=0)
    mocker.patch("ingest.fmp_macro.record_daily_api_call")
    _mock_client(mocker, [
        {"date": "2026-09-10", "month1": 3.91, "year2": 4.56, "year10": 4.95, "year30": 5.37},
        {"date": "2026-09-09", "year2": 4.43, "year10": 4.83, "year30": 5.28},
    ])

    rows = await fetch_treasury_rates(observation_start=date(2026, 9, 1))
    assert {"date": "2026-09-10", "series_id": "DGS2", "value": 4.56} in rows
    assert {"date": "2026-09-10", "series_id": "DGS10", "value": 4.95} in rows
    assert {"date": "2026-09-10", "series_id": "DGS30", "value": 5.37} in rows
    assert {"date": "2026-09-09", "series_id": "DGS2", "value": 4.43} in rows
    assert len(rows) == 6  # 2 rows x 3 yield fields; month1 isn't one of DGS2/10/30


@pytest.mark.asyncio
async def test_fetch_treasury_rates_skips_missing_fields(mocker):
    mocker.patch("ingest.fmp_macro.settings.FMP_API_KEY", "fake-key")
    mocker.patch("ingest.fmp_macro.get_daily_call_count", return_value=0)
    mocker.patch("ingest.fmp_macro.record_daily_api_call")
    _mock_client(mocker, [{"date": "2026-09-10", "year2": 4.56}])  # year10/year30 absent

    rows = await fetch_treasury_rates(observation_start=date(2026, 9, 1))
    assert rows == [{"date": "2026-09-10", "series_id": "DGS2", "value": 4.56}]
