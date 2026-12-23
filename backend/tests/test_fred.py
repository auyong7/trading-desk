import json
from datetime import date

import pytest


@pytest.fixture
def fred_fixture():
    with open("tests/fixtures/fred_series_DGS10.json") as f:
        return json.load(f)


@pytest.mark.asyncio
async def test_fetch_series_normalizes_and_filters_missing(fred_fixture, mocker):
    from ingest.fred import fetch_series
    mocker.patch("ingest.fred._call_fred_api", return_value=fred_fixture)
    results = await fetch_series("DGS10", observation_start=date(2024, 1, 1))
    # "." values are excluded
    assert all(r["value"] is not None for r in results)
    assert len(results) == 3  # 4 observations, 1 missing
    assert results[0]["series_id"] == "DGS10"
    assert results[0]["value"] == 3.97


def test_macro_series_contains_key_rates():
    from ingest.fred import MACRO_SERIES
    assert "10y_treasury" in MACRO_SERIES
    assert "fed_funds_rate" in MACRO_SERIES
    assert "cpi" in MACRO_SERIES


@pytest.mark.asyncio
async def test_ingest_macro_series_writes_one_row_per_observation(fred_fixture, mocker):
    from ingest.fred import ingest_macro_series
    mocker.patch("ingest.fred._call_fred_api", return_value=fred_fixture)
    mock_session = mocker.AsyncMock()
    mock_session.execute.return_value.rowcount = 3

    written = await ingest_macro_series(["DGS10"], mock_session, observation_start=date(2024, 1, 1))

    assert written == 3
    mock_session.commit.assert_awaited_once()
    call = mock_session.execute.call_args[0][0]
    inserted = call.compile().params
    # Numbered VALUES params: symbol/report_date/period/eps repeat per row.
    assert any(v == "DGS10" for v in inserted.values())


@pytest.mark.asyncio
async def test_ingest_macro_series_skips_series_that_fail(mocker):
    from ingest.fred import ingest_macro_series
    mocker.patch("ingest.fred.fetch_series", side_effect=[
        RuntimeError("FRED down"),
        [{"date": "2024-01-02", "series_id": "DGS2", "value": 4.5}],
    ])
    mock_session = mocker.AsyncMock()
    mock_session.execute.return_value.rowcount = 1

    written = await ingest_macro_series(["BADSERIES", "DGS2"], mock_session,
                                         observation_start=date(2024, 1, 1))
    assert written == 1


@pytest.mark.asyncio
async def test_ingest_macro_series_redacts_api_key_from_errors(mocker, caplog):
    from ingest.fred import ingest_macro_series

    secret = "fred-super-secret"
    mocker.patch(
        "ingest.fred.fetch_series",
        side_effect=RuntimeError(
            f"Client error '401' for url 'https://api.stlouisfed.org/fred?api_key={secret}'"
        ),
    )
    mock_session = mocker.AsyncMock()

    with caplog.at_level("WARNING"):
        await ingest_macro_series(["DGS10"], mock_session, observation_start=date(2024, 1, 1))

    assert secret not in caplog.text
    assert "api_key=<redacted>" in caplog.text


@pytest.mark.asyncio
async def test_ingest_macro_series_noop_when_nothing_fetched(mocker):
    from ingest.fred import ingest_macro_series
    mocker.patch("ingest.fred.fetch_series", return_value=[])
    mock_session = mocker.AsyncMock()
    assert await ingest_macro_series(["DGS10"], mock_session, observation_start=date(2024, 1, 1)) == 0
    mock_session.execute.assert_not_called()
