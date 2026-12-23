import json
from datetime import date

import pytest

from ingest import fundamentals
from ingest.fundamentals import (
    extract_fundamentals,
    fetch_fundamentals,
    get_cik,
    get_cik_and_name,
    ingest_fundamentals,
)


@pytest.fixture(autouse=True)
def _reset_ticker_map_cache():
    """The on-disk ticker map keeps an in-process cache (module globals) —
    isolate each test from whatever a prior test left behind."""
    fundamentals._ticker_map_cache = None
    fundamentals._ticker_map_cache_mtime = None
    yield
    fundamentals._ticker_map_cache = None
    fundamentals._ticker_map_cache_mtime = None


def _write_ticker_map_file(path, entries):
    """entries: {ticker: (cik_str_int, title)}, in SEC's raw file shape."""
    path.write_text(json.dumps({
        str(i): {"cik_str": cik, "ticker": ticker, "title": title}
        for i, (ticker, (cik, title)) in enumerate(entries.items())
    }))


def _entry(start, end, val, fp, form="10-Q", filed="2024-01-01"):
    return {"start": start, "end": end, "val": val, "fp": fp, "form": form, "filed": filed}


def _instant(end, val, filed="2024-01-01"):
    return {"end": end, "val": val, "filed": filed}


def _company_facts():
    return {
        "facts": {
            "us-gaap": {
                "Revenues": {"units": {"USD": [
                    _entry("2023-01-01", "2023-03-31", 1000, "Q1"),
                    # cumulative YTD alongside the true quarterly value — the
                    # 181-day span must be rejected in favor of the 91-day one
                    _entry("2023-01-01", "2023-06-30", 2100, "Q2"),
                    _entry("2023-04-01", "2023-06-30", 1100, "Q2"),
                    _entry("2023-01-01", "2023-12-31", 4300, "FY", form="10-K"),
                ]}},
                "NetIncomeLoss": {"units": {"USD": [
                    _entry("2023-01-01", "2023-03-31", 100, "Q1"),
                    _entry("2023-04-01", "2023-06-30", 120, "Q2"),
                ]}},
                "OperatingIncomeLoss": {"units": {"USD": [
                    _entry("2023-01-01", "2023-03-31", 150, "Q1"),
                ]}},
                "GrossProfit": {"units": {"USD": [
                    _entry("2023-01-01", "2023-03-31", 400, "Q1"),
                ]}},
                "EarningsPerShareDiluted": {"units": {"USD/shares": [
                    _entry("2023-01-01", "2023-03-31", 0.5, "Q1"),
                ]}},
                "Liabilities": {"units": {"USD": [_instant("2023-03-31", 5000)]}},
                "StockholdersEquity": {"units": {"USD": [_instant("2023-03-31", 2000)]}},
            }
        }
    }


def test_extract_fundamentals_picks_quarterly_not_ytd_cumulative():
    rows = extract_fundamentals(_company_facts())
    q2 = next(r for r in rows if r["report_date"] == date(2023, 6, 30))
    assert q2["revenue"] == 1100  # not the 2100 YTD-cumulative entry
    assert q2["period"] == "Q"


def test_extract_fundamentals_computes_margins_and_leverage():
    rows = extract_fundamentals(_company_facts())
    q1 = next(r for r in rows if r["report_date"] == date(2023, 3, 31))
    assert q1["revenue"] == 1000
    assert q1["net_income"] == 100
    assert q1["eps"] == 0.5
    assert q1["gross_margin"] == 0.4          # 400 / 1000
    assert q1["operating_margin"] == 0.15     # 150 / 1000
    assert q1["debt_to_equity"] == 2.5        # 5000 / 2000


def test_extract_fundamentals_captures_filed_date():
    rows = extract_fundamentals(_company_facts())
    q1 = next(r for r in rows if r["report_date"] == date(2023, 3, 31))
    assert q1["filed_date"] == date(2024, 1, 1)  # _entry()'s default filed date


def test_extract_fundamentals_annual_row_from_revenue_only():
    rows = extract_fundamentals(_company_facts())
    fy = next(r for r in rows if r["report_date"] == date(2023, 12, 31))
    assert fy["period"] == "A"
    assert fy["revenue"] == 4300
    assert fy["net_income"] is None  # no NetIncomeLoss entry for FY end date


def test_extract_fundamentals_empty_facts():
    assert extract_fundamentals({"facts": {}}) == []


def test_extract_fundamentals_report_date_is_a_date_object():
    # asyncpg rejects a raw ISO string for a Date column ("'str' object has
    # no attribute 'toordinal'") — report_date must be parsed, not passed
    # through as the XBRL fact's raw "end" string.
    rows = extract_fundamentals(_company_facts())
    assert all(isinstance(r["report_date"], date) for r in rows)


def _facts(**tags):
    return {"facts": {"us-gaap": {tag: {"units": {"USD": entries}} for tag, entries in tags.items()}}}


_CONTRACT = "RevenueFromContractWithCustomerExcludingAssessedTax"


def test_revenue_survives_a_change_of_tag():
    """AAPL last used "Revenues" in 2018; its mere presence hid every later
    year, leaving revenue and both margins empty."""
    rows = extract_fundamentals(_facts(
        Revenues=[_entry("2018-07-01", "2018-09-29", 800, "Q3")],
        **{_CONTRACT: [_entry("2026-04-01", "2026-06-30", 1000, "Q2")]},
        NetIncomeLoss=[_entry("2026-04-01", "2026-06-30", 250, "Q2")],
        GrossProfit=[_entry("2026-04-01", "2026-06-30", 450, "Q2")],
        OperatingIncomeLoss=[_entry("2026-04-01", "2026-06-30", 300, "Q2")]))
    by_date = {r["report_date"]: r for r in rows}
    assert by_date[date(2018, 9, 29)]["revenue"] == 800
    latest = by_date[date(2026, 6, 30)]
    assert (latest["revenue"], latest["gross_margin"], latest["operating_margin"]) == (1000, 0.45, 0.3)


def test_first_tag_wins_when_a_period_has_both():
    rows = extract_fundamentals(_facts(
        Revenues=[_entry("2026-04-01", "2026-06-30", 1000, "Q2")],
        **{_CONTRACT: [_entry("2026-04-01", "2026-06-30", 700, "Q2")]}))
    assert [r["revenue"] for r in rows] == [1000]


@pytest.mark.parametrize("tag", [
    "RevenuesNetOfInterestExpense",                         # JPM, GS
    "RevenueFromContractWithCustomerIncludingAssessedTax",  # NEE, DUK
])
def test_bank_and_utility_revenue_tags(tag):
    rows = extract_fundamentals(_facts(**{tag: [_entry("2026-04-01", "2026-06-30", 900, "Q2")]}))
    assert [r["revenue"] for r in rows] == [900]


@pytest.mark.asyncio
async def test_get_cik_uses_disk_cache(tmp_path, monkeypatch):
    path = tmp_path / "company_tickers.json"
    _write_ticker_map_file(path, {"AAPL": (320193, "Apple Inc.")})
    monkeypatch.setattr(fundamentals, "_TICKER_MAP_PATH", path)
    cik = await get_cik("aapl")
    assert cik == "0000320193"


@pytest.mark.asyncio
async def test_get_cik_missing_symbol_returns_none(tmp_path, monkeypatch):
    path = tmp_path / "company_tickers.json"
    _write_ticker_map_file(path, {"AAPL": (320193, "Apple Inc.")})
    monkeypatch.setattr(fundamentals, "_TICKER_MAP_PATH", path)
    assert await get_cik("NOTASYMBOL") is None


@pytest.mark.asyncio
async def test_get_cik_and_name_returns_both(tmp_path, monkeypatch):
    path = tmp_path / "company_tickers.json"
    _write_ticker_map_file(path, {"AAPL": (320193, "Apple Inc.")})
    monkeypatch.setattr(fundamentals, "_TICKER_MAP_PATH", path)
    assert await get_cik_and_name("aapl") == ("0000320193", "Apple Inc.")


@pytest.mark.asyncio
async def test_get_cik_and_name_no_cik_returns_none_pair(tmp_path, monkeypatch):
    path = tmp_path / "company_tickers.json"
    _write_ticker_map_file(path, {"AAPL": (320193, "Apple Inc.")})
    monkeypatch.setattr(fundamentals, "_TICKER_MAP_PATH", path)
    assert await get_cik_and_name("NOTASYMBOL") == (None, None)


@pytest.mark.asyncio
async def test_ensure_ticker_map_file_downloads_when_missing(tmp_path, monkeypatch, mocker):
    path = tmp_path / "company_tickers.json"  # does not exist yet
    monkeypatch.setattr(fundamentals, "_TICKER_MAP_PATH", path)

    async def fake_download(p=path):
        _write_ticker_map_file(p, {"AAPL": (320193, "Apple Inc.")})

    download = mocker.patch("ingest.fundamentals._download_ticker_map_file", side_effect=fake_download)
    cik = await get_cik("AAPL")
    assert cik == "0000320193"
    download.assert_called_once()


@pytest.mark.asyncio
async def test_ensure_ticker_map_file_skips_download_when_fresh(tmp_path, monkeypatch, mocker):
    path = tmp_path / "company_tickers.json"
    _write_ticker_map_file(path, {"AAPL": (320193, "Apple Inc.")})
    monkeypatch.setattr(fundamentals, "_TICKER_MAP_PATH", path)
    download = mocker.patch("ingest.fundamentals._download_ticker_map_file")

    assert await get_cik("AAPL") == "0000320193"
    download.assert_not_called()


@pytest.mark.asyncio
async def test_ensure_ticker_map_file_redownloads_when_stale(tmp_path, monkeypatch, mocker):
    import os

    path = tmp_path / "company_tickers.json"
    _write_ticker_map_file(path, {"AAPL": (320193, "Apple Inc.")})
    week_and_a_bit_ago = fundamentals.time.time() - fundamentals._TICKER_MAP_MAX_AGE_SECONDS - 1
    os.utime(path, (week_and_a_bit_ago, week_and_a_bit_ago))
    monkeypatch.setattr(fundamentals, "_TICKER_MAP_PATH", path)

    async def fake_download(p=path):
        _write_ticker_map_file(p, {"AAPL": (999999, "Refreshed Apple Inc.")})

    download = mocker.patch("ingest.fundamentals._download_ticker_map_file", side_effect=fake_download)
    assert await get_cik("AAPL") == "0000999999"
    download.assert_called_once()


@pytest.mark.asyncio
async def test_fetch_fundamentals_returns_empty_without_cik(mocker):
    mocker.patch("ingest.fundamentals.get_cik", return_value=None)
    assert await fetch_fundamentals("NOTASYMBOL") == []


@pytest.mark.asyncio
async def test_fetch_fundamentals_tags_rows_with_symbol(mocker):
    mocker.patch("ingest.fundamentals.get_cik", return_value="0000320193")

    mock_resp = mocker.MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = _company_facts()
    mock_resp.raise_for_status = mocker.MagicMock()

    mock_client = mocker.AsyncMock()
    mock_client.get = mocker.AsyncMock(return_value=mock_resp)
    mock_client.__aenter__ = mocker.AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = mocker.AsyncMock(return_value=False)
    mocker.patch("ingest.fundamentals.httpx.AsyncClient", return_value=mock_client)

    rows = await fetch_fundamentals("aapl")
    assert len(rows) == 3
    assert all(r["symbol"] == "AAPL" for r in rows)


@pytest.mark.asyncio
async def test_ingest_fundamentals_noop_when_no_rows(mocker):
    mocker.patch("ingest.fundamentals.fetch_fundamentals", return_value=[])
    mock_session = mocker.AsyncMock()
    assert await ingest_fundamentals("NOTASYMBOL", mock_session) == 0
    mock_session.execute.assert_not_called()
