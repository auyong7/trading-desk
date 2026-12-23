import json

import pytest


@pytest.fixture
def earnings_csv_rows():
    with open("tests/fixtures/earnings_calendar_csv_rows.json") as f:
        return json.load(f)


@pytest.fixture
def form4_fixture():
    with open("tests/fixtures/edgar_form4_sample.json") as f:
        return json.load(f)


@pytest.mark.asyncio
async def test_fetch_earnings_parses_csv_rows(earnings_csv_rows, mocker):
    from ingest.edgar import fetch_earnings_calendar
    mocker.patch("ingest.edgar._call_earnings_api", return_value=earnings_csv_rows)
    results = await fetch_earnings_calendar(days_ahead=30)
    assert len(results) == 2
    assert results[0]["symbol"] == "AAPL"
    assert results[0]["report_date"] == "2024-02-01"
    assert results[0]["eps_estimate"] == 2.10


@pytest.mark.asyncio
async def test_fetch_earnings_skips_missing_estimate(mocker):
    from ingest.edgar import fetch_earnings_calendar
    mocker.patch("ingest.edgar._call_earnings_api", return_value=[
        {"symbol": "TSLA", "name": "Tesla", "reportDate": "2024-03-01",
         "fiscalDateEnding": "2023-12-31", "estimate": "", "currency": "USD"},
    ])
    results = await fetch_earnings_calendar(days_ahead=30)
    assert results[0]["eps_estimate"] is None


@pytest.mark.asyncio
async def test_fetch_form4_returns_normalized_list(form4_fixture, mocker):
    from ingest.edgar import fetch_form4_transactions
    mock_call = mocker.patch("ingest.edgar._call_form4_api", return_value=form4_fixture)
    results = await fetch_form4_transactions("NVDA", days_back=30)
    assert len(results) == 1
    assert results[0]["insider_name"] == "Jensen Huang"
    assert results[0]["transaction_type"] == "S"
    # Verify days_back was passed through
    mock_call.assert_called_once_with("NVDA", days_back=30)


def test_parse_form4_xml_extracts_transaction_details():
    from ingest.edgar import parse_form4_xml
    with open("tests/fixtures/form4_filing.xml") as f:
        xml_text = f.read()
    result = parse_form4_xml(xml_text)
    assert result["shares"] == 10000.0
    assert result["price"] == 495.50
    assert result["transaction_type"] == "S"


def test_parse_form4_xml_returns_none_for_missing_fields():
    from ingest.edgar import parse_form4_xml
    xml = "<ownershipDocument><nonDerivativeTable></nonDerivativeTable></ownershipDocument>"
    result = parse_form4_xml(xml)
    assert result == {"shares": None, "price": None, "transaction_type": None}


def test_parse_form4_xml_prefers_a_market_trade_over_a_grant():
    from ingest.edgar import parse_form4_xml

    def txn(code, shares):
        return (f"<nonDerivativeTransaction><transactionCoding><transactionCode>{code}"
                f"</transactionCode></transactionCoding><transactionAmounts><transactionShares>"
                f"<value>{shares}</value></transactionShares></transactionAmounts>"
                f"</nonDerivativeTransaction>")
    xml = f"<ownershipDocument>{txn('A', 900)}{txn('S', 50)}{txn('F', 10)}</ownershipDocument>"
    result = parse_form4_xml(xml)
    assert (result["transaction_type"], result["shares"]) == ("S", 50.0)
    only_grant = parse_form4_xml(f"<ownershipDocument>{txn('A', 900)}</ownershipDocument>")
    assert only_grant["transaction_type"] == "A"


@pytest.mark.asyncio
async def test_enrich_form4_fetches_xml_and_fills_fields(mocker):
    from ingest.edgar import enrich_form4_transactions
    with open("tests/fixtures/form4_filing.xml") as f:
        xml_text = f.read()

    mock_response = mocker.MagicMock()
    mock_response.status_code = 200
    mock_response.text = xml_text

    mock_client = mocker.AsyncMock()
    mock_client.get = mocker.AsyncMock(return_value=mock_response)
    mock_client.__aenter__ = mocker.AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = mocker.AsyncMock(return_value=False)
    mocker.patch("ingest.edgar.httpx.AsyncClient", return_value=mock_client)

    transactions = [{
        "symbol": "NVDA",
        "insider_name": "Jensen Huang",
        "transaction_date": "2024-01-15",
        "shares": None,
        "price": None,
        "transaction_type": None,
        "accession_id": "0001045810-24-005413",
        "filing_url": "https://www.sec.gov/Archives/edgar/data/1045810/000104581024005413/0001045810-24-005413-index.htm",
        "xml_url": "https://www.sec.gov/Archives/edgar/data/1045810/000104581024005413/form4.xml",
    }]
    result = await enrich_form4_transactions(transactions)
    assert result[0]["shares"] == 10000.0
    assert result[0]["price"] == 495.50
    assert result[0]["transaction_type"] == "S"


# ─── insider sentiment ingestion (§5.3 / audit roadmap P2-14) ────────────────

async def test_ingest_insider_sentiment_scores_buys_and_sells(mocker):
    from unittest.mock import AsyncMock, MagicMock

    from ingest.edgar import ingest_insider_sentiment

    transactions = [
        {"symbol": "NVDA", "insider_name": "Jensen Huang",
         "transaction_date": "2026-07-01", "shares": 10000.0, "price": 495.5,
         "transaction_type": "S"},
        {"symbol": "NVDA", "insider_name": "Board Member",
         "transaction_date": "2026-07-02", "shares": 500.0, "price": 480.0,
         "transaction_type": "P"},
        {"symbol": "NVDA", "insider_name": "Someone",
         "transaction_date": "2026-07-03", "shares": None, "price": None,
         "transaction_type": None},  # unenriched → skipped
        # a grant, shares returned to the issuer, and tax withholding: no signal
        *({"symbol": "NVDA", "insider_name": "Officer", "transaction_date": "2026-07-04",
           "shares": 100.0, "price": 0.0, "transaction_type": code} for code in "ADF"),
    ]
    mocker.patch("ingest.edgar.fetch_form4_transactions",
                 AsyncMock(return_value=transactions))
    session = MagicMock()
    session.execute = AsyncMock(return_value=MagicMock(rowcount=2))
    session.commit = AsyncMock()

    inserted = await ingest_insider_sentiment("NVDA", session)
    assert inserted == 2
    values = session.execute.call_args.args[0].compile().params
    # sell scored 0.0, buy scored 1.0; the other rows were dropped
    scores = sorted(float(values[k]) for k in values if k.startswith("score"))
    assert scores == [0.0, 1.0]


async def test_ingest_insider_sentiment_empty_when_no_typed_transactions(mocker):
    from unittest.mock import AsyncMock, MagicMock

    from ingest.edgar import ingest_insider_sentiment
    mocker.patch("ingest.edgar.fetch_form4_transactions",
                 AsyncMock(return_value=[{"transaction_type": None}]))
    session = MagicMock()
    assert await ingest_insider_sentiment("NVDA", session) == 0
    session.execute.assert_not_called()


async def test_fetch_form4_enrich_flag_calls_enrichment(mocker):
    from unittest.mock import AsyncMock

    from ingest.edgar import fetch_form4_transactions
    mocker.patch("ingest.edgar._call_form4_api",
                 AsyncMock(return_value=[{"accession_id": "x"}]))
    enrich = mocker.patch("ingest.edgar.enrich_form4_transactions",
                          AsyncMock(return_value=[{"accession_id": "x",
                                                   "shares": 10.0}]))
    result = await fetch_form4_transactions("NVDA", enrich=True)
    enrich.assert_awaited_once()
    assert result[0]["shares"] == 10.0
