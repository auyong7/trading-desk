"""Sector metadata ingest (audit roadmap P1-5): SIC mapping, upsert/query,
refresh loop, and the risk-metrics sector rollup."""
from unittest.mock import patch

import pytest
from sqlalchemy import text

from ingest.sectors import (
    fetch_fmp_ticker_details,
    fetch_sec_ticker_details,
    fetch_ticker_details,
    get_names,
    get_sectors,
    refresh_sector_metadata,
    sic_to_sector,
    upsert_symbol_metadata,
)


def _mock_httpx_client(mocker, json_body):
    mock_resp = mocker.MagicMock()
    mock_resp.raise_for_status = mocker.MagicMock()
    mock_resp.json.return_value = json_body
    mock_client = mocker.AsyncMock()
    mock_client.get = mocker.AsyncMock(return_value=mock_resp)
    mock_client.__aenter__ = mocker.AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = mocker.AsyncMock(return_value=False)
    return mock_client


# ─── SIC → sector mapping ────────────────────────────────────────────────────

@pytest.mark.parametrize("sic,expected", [
    ("7372", "Information Technology"),   # prepackaged software
    (3674, "Information Technology"),     # semiconductors
    ("2836", "Health Care"),              # biological products
    ("6022", "Financials"),               # state commercial banks
    ("6798", "Real Estate"),              # REITs
    ("1311", "Energy"),                   # crude petroleum & natural gas
    ("2844", "Consumer Staples"),         # toilet preparations
    ("5812", "Consumer Discretionary"),   # eating places
    ("4911", "Utilities"),                # electric services
    ("4813", "Communication Services"),   # telephone
    ("3711", "Consumer Discretionary"),   # motor vehicles
    ("3721", "Consumer Discretionary"),   # aircraft (3700-3799 range)
    ("1531", "Industrials"),              # operative builders
])
def test_sic_to_sector_known_codes(sic, expected):
    assert sic_to_sector(sic) == expected


def test_sic_to_sector_handles_bad_input():
    assert sic_to_sector(None) is None
    assert sic_to_sector("") is None
    assert sic_to_sector("not-a-code") is None
    assert sic_to_sector(9999) is None  # unmapped range


# ─── SEC-first ticker details, FMP fallback (never Polygon) ─────────────────

async def test_fetch_sec_ticker_details_success(mocker):
    mocker.patch("ingest.sectors.get_cik_and_name", return_value=("0000320193", "Apple Inc."))
    mocker.patch("ingest.sectors.httpx.AsyncClient", return_value=_mock_httpx_client(
        mocker, {"sic": "7372", "name": "Apple Inc.", "exchanges": ["Nasdaq"]}))

    detail = await fetch_sec_ticker_details("AAPL")
    assert detail == {
        "symbol": "AAPL", "name": "Apple Inc.",
        "sic_code": "7372", "sector": "Information Technology", "exchange": "Nasdaq",
    }


async def test_fetch_sec_ticker_details_no_exchanges_returns_none_exchange(mocker):
    mocker.patch("ingest.sectors.get_cik_and_name", return_value=("0000320193", "Apple Inc."))
    mocker.patch("ingest.sectors.httpx.AsyncClient", return_value=_mock_httpx_client(
        mocker, {"sic": "7372", "name": "Apple Inc.", "exchanges": []}))

    detail = await fetch_sec_ticker_details("AAPL")
    assert detail["exchange"] is None


async def test_fetch_sec_ticker_details_no_cik_returns_none(mocker):
    mocker.patch("ingest.sectors.get_cik_and_name", return_value=(None, None))
    httpx_client = mocker.patch("ingest.sectors.httpx.AsyncClient")

    assert await fetch_sec_ticker_details("ZZZZ") is None
    httpx_client.assert_not_called()  # no wasted SEC submissions call without a CIK


async def test_fetch_fmp_ticker_details_success_normalizes_sector(mocker):
    mocker.patch("ingest.sectors.settings.FMP_API_KEY", "fake-key")
    mocker.patch("ingest.sectors.get_daily_call_count", return_value=0)
    record = mocker.patch("ingest.sectors.record_daily_api_call")
    mocker.patch("ingest.sectors.httpx.AsyncClient", return_value=_mock_httpx_client(
        mocker, [{"companyName": "Z Corp", "sector": "Consumer Cyclical", "exchange": "NASDAQ"}]))

    detail = await fetch_fmp_ticker_details("ZZZZ")
    assert detail == {
        "symbol": "ZZZZ", "name": "Z Corp",
        "sic_code": None, "sector": "Consumer Discretionary",  # normalized from FMP's own taxonomy
        "exchange": "NASDAQ",
    }
    record.assert_called_once_with("fmp")


async def test_fetch_fmp_ticker_details_no_api_key_returns_none(mocker):
    mocker.patch("ingest.sectors.settings.FMP_API_KEY", "")
    httpx_client = mocker.patch("ingest.sectors.httpx.AsyncClient")

    assert await fetch_fmp_ticker_details("ZZZZ") is None
    httpx_client.assert_not_called()


async def test_fetch_fmp_ticker_details_daily_budget_exhausted_returns_none(mocker):
    mocker.patch("ingest.sectors.settings.FMP_API_KEY", "fake-key")
    mocker.patch("ingest.sectors.get_daily_call_count", return_value=240)
    httpx_client = mocker.patch("ingest.sectors.httpx.AsyncClient")

    assert await fetch_fmp_ticker_details("ZZZZ") is None
    httpx_client.assert_not_called()


async def test_fetch_fmp_ticker_details_no_match_returns_none(mocker):
    mocker.patch("ingest.sectors.settings.FMP_API_KEY", "fake-key")
    mocker.patch("ingest.sectors.get_daily_call_count", return_value=0)
    mocker.patch("ingest.sectors.record_daily_api_call")
    mocker.patch("ingest.sectors.httpx.AsyncClient", return_value=_mock_httpx_client(mocker, []))

    assert await fetch_fmp_ticker_details("ZZZZ") is None


async def test_fetch_ticker_details_prefers_sec_over_fmp(mocker):
    sec_detail = {"symbol": "AAPL", "name": "Apple Inc.", "sic_code": "7372",
                  "sector": "Information Technology"}
    mocker.patch("ingest.sectors.fetch_sec_ticker_details", return_value=sec_detail)
    fmp = mocker.patch("ingest.sectors.fetch_fmp_ticker_details")

    assert await fetch_ticker_details("AAPL") == sec_detail
    fmp.assert_not_called()


async def test_fetch_ticker_details_falls_back_to_fmp_when_sec_has_no_cik(mocker):
    mocker.patch("ingest.sectors.fetch_sec_ticker_details", return_value=None)
    fmp_detail = {"symbol": "ZZZZ", "name": "Z Corp", "sic_code": None, "sector": "Materials"}
    fmp = mocker.patch("ingest.sectors.fetch_fmp_ticker_details", return_value=fmp_detail)

    assert await fetch_ticker_details("ZZZZ") == fmp_detail
    fmp.assert_called_once_with("ZZZZ")


async def test_fetch_ticker_details_falls_back_to_fmp_when_sec_lookup_fails(mocker):
    mocker.patch("ingest.sectors.fetch_sec_ticker_details", side_effect=RuntimeError("SEC 429"))
    fmp_detail = {"symbol": "AAPL", "name": "Apple Inc.", "sic_code": None, "sector": "Information Technology"}
    fmp = mocker.patch("ingest.sectors.fetch_fmp_ticker_details", return_value=fmp_detail)

    assert await fetch_ticker_details("AAPL") == fmp_detail
    fmp.assert_called_once_with("AAPL")


async def test_fetch_ticker_details_raises_when_no_source_has_data(mocker):
    mocker.patch("ingest.sectors.fetch_sec_ticker_details", return_value=None)
    mocker.patch("ingest.sectors.fetch_fmp_ticker_details", return_value=None)

    with pytest.raises(LookupError):
        await fetch_ticker_details("ZZZZ")


# ─── DB round-trip ───────────────────────────────────────────────────────────

@pytest.fixture
def clean_metadata(db_ok):
    from app.core.database import sync_engine
    with sync_engine.begin() as conn:
        conn.execute(text("DELETE FROM symbol_metadata WHERE symbol LIKE 'TST%'"))
    yield sync_engine
    with sync_engine.begin() as conn:
        conn.execute(text("DELETE FROM symbol_metadata WHERE symbol LIKE 'TST%'"))


def test_upsert_and_get_sectors(clean_metadata):
    engine = clean_metadata
    with engine.begin() as conn:
        upsert_symbol_metadata(conn, {"symbol": "TSTA", "name": "Test A",
                                      "sector": "Energy", "sic_code": "1311"})
        upsert_symbol_metadata(conn, {"symbol": "TSTB", "name": "Test B",
                                      "sector": None, "sic_code": None})
    with engine.connect() as conn:
        sectors = get_sectors(conn, ["TSTA", "TSTB", "TSTC"])
    assert sectors == {"TSTA": "Energy"}  # null-sector and unknown rows excluded

    # upsert overwrites on conflict
    with engine.begin() as conn:
        upsert_symbol_metadata(conn, {"symbol": "TSTA", "name": "Test A",
                                      "sector": "Materials", "sic_code": "1040"})
    with engine.connect() as conn:
        assert get_sectors(conn, ["TSTA"]) == {"TSTA": "Materials"}


def test_upsert_and_get_names(clean_metadata):
    engine = clean_metadata
    with engine.begin() as conn:
        upsert_symbol_metadata(conn, {"symbol": "TSTA", "name": "Test A",
                                      "sector": "Energy", "sic_code": "1311"})
    with engine.connect() as conn:
        # TSTC has no row at all — excluded same as an unknown sector
        assert get_names(conn, ["TSTA", "TSTC"]) == {"TSTA": "Test A"}


async def test_refresh_skips_per_symbol_failures(clean_metadata):
    engine = clean_metadata

    async def fake_fetch(symbol, max_wait_seconds=70):
        if symbol == "TSTBAD":
            raise RuntimeError("polygon 404")
        return {"symbol": symbol, "name": "n", "sector": "Energy", "sic_code": "1311"}

    with patch("ingest.sectors.fetch_ticker_details", side_effect=fake_fetch):
        with engine.begin() as conn:
            updated = await refresh_sector_metadata(conn, ["TSTA", "TSTBAD", "TSTB"])
    assert updated == 2
    with engine.connect() as conn:
        assert set(get_sectors(conn, ["TSTA", "TSTB"])) == {"TSTA", "TSTB"}


# ─── risk metrics rollup ─────────────────────────────────────────────────────

def test_sector_concentration_rollup():
    from risk.metrics import sector_concentration
    positions = [
        {"symbol": "AAPL", "market_value": 30_000.0},
        {"symbol": "MSFT", "market_value": 25_000.0},
        {"symbol": "XOM", "market_value": 45_000.0},
    ]
    sectors = {"AAPL": "Information Technology", "MSFT": "Information Technology",
               "XOM": "Energy"}
    pct, top = sector_concentration(positions, sectors)
    assert pct == 55.0
    assert top == "Information Technology"


def test_sector_concentration_unmapped_excluded():
    from risk.metrics import sector_concentration
    positions = [{"symbol": "ZZZZ", "market_value": 100.0}]
    assert sector_concentration(positions, {}) == (0.0, "none")


def test_sector_concentration_partial_mapping_and_equity_denominator():
    from risk.metrics import sector_concentration
    positions = [{"symbol": "AAPL", "market_value": 30_000.0},
                 {"symbol": "ZZZZ", "market_value": 70_000.0}]
    sectors = {"AAPL": "Information Technology"}
    # unmapped 70k excluded from the rollup; denominator = equity when passed
    assert sector_concentration(positions, sectors, total_value=120_000.0) == \
        (25.0, "Information Technology")


def test_sector_concentration_empty_book():
    from risk.metrics import sector_concentration
    assert sector_concentration([], {}) == (0.0, "none")
