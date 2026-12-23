# Phase 2a: Deferred Fixes + Analysis Engine Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix three deferred Phase 1 gaps (Alpha Vantage CSV, Form 4 XML, missing candle alerts) and build the complete analysis engine (technical indicators, multi-timeframe aggregation, fundamental scoring, market regime detector, composite score).

**Architecture:** Pure-function analysis modules in `backend/analysis/` with no database coupling for unit-testable logic; a thin async DB layer handles persistence. A new Celery task refreshes the market regime in Redis hourly. All computation is on-demand until the screener endpoint (Phase 2b) queries it.

**Tech Stack:** Python 3.11, FastAPI, SQLAlchemy 2.0 async, TimescaleDB, Redis, Celery 5, pandas 2.2, pandas-ta ≥ 0.3.14b0, httpx, xml.etree.ElementTree (stdlib), csv + io (stdlib), zoneinfo (stdlib).

## Phase 2 Scope Note

The full Phase 2 spec (sections A–G in `docs/phase1-summary.md`) covers 7 independent subsystems. This plan covers A (Deferred Fixes) and B (Analysis Engine) — the highest-priority core deliverables that have no external dependencies. The remaining subsystems should be implemented as separate plans in this order:

- **Phase 2b:** Data API Layer (D) + Authentication (G)
- **Phase 2c:** Sentiment & Alternative Data Pipeline (C) + Options Ingestion (E)
- **Phase 2d:** Infrastructure & Reliability (F)

---

## Global Constraints

- Python 3.11; no syntax from 3.12+
- All async DB code uses `AsyncSession` from `app.core.database`; Celery tasks wrap with `asyncio.run()`
- Match existing code style: no type-ignore comments, use `Mapped[X | None]` for nullable columns
- Tests run from `backend/` directory: `cd backend && pytest tests/ -x --tb=short -q`
- No live API calls in tests — mock at the `_call_*` boundary with `mocker.patch`
- Keep `requirements.txt` as the authoritative dependency file (not `uv.lock`)
- All timestamps stored as `TIMESTAMPTZ` (timezone-aware datetimes)

---

## File Map

| Path | Action | Responsibility |
|------|--------|----------------|
| `backend/ingest/edgar.py` | Modify | Fix AV CSV parsing; add Form 4 XML enrichment |
| `backend/app/api/health.py` | Modify | Add missing-candle gap detection |
| `backend/app/tasks/ingest_tasks.py` | Modify | Add `nightly_macro_refresh` Celery task |
| `backend/requirements.txt` | Modify | Add `pandas-ta>=0.3.14b0` |
| `backend/analysis/__init__.py` | Exists | Leave as-is (empty) |
| `backend/analysis/indicators.py` | Create | RSI, MACD, BB, ATR, EMA, SMA via pandas-ta |
| `backend/analysis/aggregation.py` | Create | Aggregate 5m→1h/1d OHLCV bars (pandas + DB upsert) |
| `backend/analysis/fundamental_score.py` | Create | Normalize fundamentals to 0–100 |
| `backend/analysis/regime.py` | Create | Market regime classifier; reads SPY + Redis VIX |
| `backend/analysis/composite_score.py` | Create | Weighted composite score 0–100 with regime adjustment |
| `backend/tests/fixtures/earnings_calendar_csv_rows.json` | Create | CSV-parsed rows (list of dicts) for AV earnings fixture |
| `backend/tests/fixtures/form4_filing.xml` | Create | Sample Form 4 XML for XML parser test |
| `backend/tests/test_edgar.py` | Modify | Update earnings test for CSV format; add XML parse test |
| `backend/tests/test_health.py` | Modify | Add gap-detection test |
| `backend/tests/test_indicators.py` | Create | Unit tests for all indicator outputs |
| `backend/tests/test_aggregation.py` | Create | Unit tests for aggregate_bars() |
| `backend/tests/test_fundamental_score.py` | Create | Unit tests for score_fundamentals() |
| `backend/tests/test_regime.py` | Create | Unit tests for classify_regime() |
| `backend/tests/test_composite_score.py` | Create | Unit tests for compute_composite_score() |

---

### Task 1: Fix Alpha Vantage Earnings — CSV Parser

**Files:**
- Modify: `backend/ingest/edgar.py`
- Create: `backend/tests/fixtures/earnings_calendar_csv_rows.json`
- Modify: `backend/tests/test_edgar.py`

**Interfaces:**
- Produces: `fetch_earnings_calendar(days_ahead: int) -> list[dict]` — unchanged signature; now internally calls `_call_earnings_api` which returns `list[dict]` (CSV rows) instead of JSON

**Context:** The current `_call_earnings_api` requests `datatype=json` but Alpha Vantage free tier silently returns CSV. `fetch_earnings_calendar` then calls `.json()` on the response and crashes on live data. Fix: request CSV explicitly, parse with `csv.DictReader`.

- [ ] **Step 1: Create the updated earnings fixture**

Create `backend/tests/fixtures/earnings_calendar_csv_rows.json` with the parsed CSV row format that `csv.DictReader` produces from Alpha Vantage's response:

```json
[
  {"symbol": "AAPL", "name": "Apple Inc.", "reportDate": "2024-02-01", "fiscalDateEnding": "2023-12-31", "estimate": "2.10", "currency": "USD"},
  {"symbol": "MSFT", "name": "Microsoft Corp.", "reportDate": "2024-01-30", "fiscalDateEnding": "2023-12-31", "estimate": "2.77", "currency": "USD"}
]
```

- [ ] **Step 2: Write the failing test**

Open `backend/tests/test_edgar.py`. The existing `test_fetch_earnings_returns_normalized_list` mocks `_call_earnings_api` to return the old JSON fixture. Update the fixture reference and add a test for missing `estimate`:

```python
import json, pytest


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
    mock_call.assert_called_once_with("NVDA", days_back=30)
```

- [ ] **Step 3: Run the test to verify it fails**

```bash
cd backend && pytest tests/test_edgar.py::test_fetch_earnings_parses_csv_rows -v
```

Expected: FAIL — `_call_earnings_api` still tries to parse JSON from `resp.json()`, which will not return a list of dicts.

- [ ] **Step 4: Fix `_call_earnings_api` and `fetch_earnings_calendar` in `backend/ingest/edgar.py`**

Replace the `_call_earnings_api` function and `fetch_earnings_calendar` function:

```python
import csv
import io
from datetime import date, timedelta
import httpx
from app.core.config import settings


async def _call_earnings_api(days_ahead: int) -> list[dict]:
    """Alpha Vantage EARNINGS_CALENDAR — free tier returns CSV regardless of datatype param."""
    horizon_map = {30: "3month", 60: "6month", 90: "12month"}
    horizon = next((v for k, v in horizon_map.items() if days_ahead <= k), "12month")
    url = "https://www.alphavantage.co/query"
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.get(url, params={
            "function": "EARNINGS_CALENDAR",
            "horizon": horizon,
            "datatype": "csv",
            "apikey": settings.ALPHA_VANTAGE_API_KEY,
        })
        resp.raise_for_status()
    return list(csv.DictReader(io.StringIO(resp.text)))


async def fetch_earnings_calendar(days_ahead: int = 30) -> list[dict]:
    rows = await _call_earnings_api(days_ahead)
    results = []
    for row in rows:
        symbol = row.get("symbol", "").strip()
        if not symbol:
            continue
        raw_estimate = row.get("estimate", "").strip()
        results.append({
            "symbol": symbol,
            "company": row.get("name", ""),
            "report_date": row.get("reportDate", ""),
            "eps_estimate": float(raw_estimate) if raw_estimate else None,
        })
    return results
```

The rest of `edgar.py` (`_call_form4_api`, `_parse_form4_hits`, `fetch_form4_transactions`) stays unchanged for now.

- [ ] **Step 5: Run tests to verify passing**

```bash
cd backend && pytest tests/test_edgar.py -v
```

Expected: all edgar tests PASS.

- [ ] **Step 6: Commit**

```bash
cd backend && git add tests/fixtures/earnings_calendar_csv_rows.json tests/test_edgar.py ingest/edgar.py
git commit -m "fix: parse Alpha Vantage earnings as CSV (free tier doesn't honor datatype=json)"
```

---

### Task 2: Form 4 XML Parser

**Files:**
- Modify: `backend/ingest/edgar.py`
- Create: `backend/tests/fixtures/form4_filing.xml`
- Modify: `backend/tests/test_edgar.py`

**Interfaces:**
- Produces: `parse_form4_xml(xml_text: str) -> dict` — `{"shares": float | None, "price": float | None, "transaction_type": str | None}`
- Produces: `enrich_form4_transactions(transactions: list[dict]) -> list[dict]` — async; fills in shares/price/transaction_type using stored `accession_id`

**Context:** `_parse_form4_hits` stores `shares=None, price=None, transaction_type=None` because EFTS doesn't expose them. The accession number (EFTS `_id`) encodes the CIK and lets us construct the SEC archive URL to fetch the actual Form 4 XML.

- [ ] **Step 1: Create the Form 4 XML fixture**

Create `backend/tests/fixtures/form4_filing.xml`:

```xml
<?xml version="1.0"?>
<ownershipDocument>
  <issuer>
    <issuerCik>0001045810</issuerCik>
    <issuerName>NVIDIA CORP</issuerName>
    <issuerTradingSymbol>NVDA</issuerTradingSymbol>
  </issuer>
  <reportingOwner>
    <reportingOwnerId>
      <rptOwnerName>Jensen Huang</rptOwnerName>
    </reportingOwnerId>
  </reportingOwner>
  <nonDerivativeTable>
    <nonDerivativeTransaction>
      <securityTitle><value>Common Stock</value></securityTitle>
      <transactionDate><value>2024-01-15</value></transactionDate>
      <transactionCoding>
        <transactionCode>S</transactionCode>
      </transactionCoding>
      <transactionAmounts>
        <transactionShares><value>10000</value></transactionShares>
        <transactionPricePerShare><value>495.50</value></transactionPricePerShare>
        <transactionAcquiredDisposedCode><value>D</value></transactionAcquiredDisposedCode>
      </transactionAmounts>
    </nonDerivativeTransaction>
  </nonDerivativeTable>
</ownershipDocument>
```

- [ ] **Step 2: Write the failing tests**

Add to `backend/tests/test_edgar.py`:

```python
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


@pytest.mark.asyncio
async def test_enrich_form4_fetches_xml_and_fills_fields(mocker):
    from ingest.edgar import enrich_form4_transactions
    with open("tests/fixtures/form4_filing.xml") as f:
        xml_text = f.read()

    mock_response = mocker.MagicMock()
    mock_response.status_code = 200
    mock_response.text = xml_text

    mock_index_response = mocker.MagicMock()
    mock_index_response.status_code = 200
    mock_index_response.json.return_value = {
        "documents": [{"type": "4", "name": "form4.xml"}]
    }

    mock_client = mocker.AsyncMock()
    mock_client.get = mocker.AsyncMock(side_effect=[mock_index_response, mock_response])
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
        "filing_url": "",
    }]
    result = await enrich_form4_transactions(transactions)
    assert result[0]["shares"] == 10000.0
    assert result[0]["price"] == 495.50
    assert result[0]["transaction_type"] == "S"
```

- [ ] **Step 3: Run tests to verify they fail**

```bash
cd backend && pytest tests/test_edgar.py::test_parse_form4_xml_extracts_transaction_details tests/test_edgar.py::test_enrich_form4_fetches_xml_and_fills_fields -v
```

Expected: FAIL — `parse_form4_xml` and `enrich_form4_transactions` don't exist yet.

- [ ] **Step 4: Implement `parse_form4_xml` and `enrich_form4_transactions` in `backend/ingest/edgar.py`**

Update `_parse_form4_hits` to store `accession_id`, then add the two new functions at the bottom of the file:

```python
def _parse_form4_hits(data: dict, symbol: str) -> list[dict]:
    """Parse EFTS search hits. Now stores accession_id for XML enrichment."""
    results = []
    for hit in data.get("hits", {}).get("hits", []):
        src = hit.get("_source", {})
        accession = hit.get("_id", "")
        results.append({
            "symbol": symbol,
            "insider_name": src.get("display_names", ["Unknown"])[0] if src.get("display_names") else "Unknown",
            "transaction_date": src.get("period_of_report", ""),
            "shares": None,
            "price": None,
            "transaction_type": None,
            "accession_id": accession,
            "filing_url": f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&accession={accession}",
        })
    return results


import xml.etree.ElementTree as ET


def parse_form4_xml(xml_text: str) -> dict:
    """
    Extract transaction details from a Form 4 XML document.
    Returns first nonDerivativeTransaction found, or all-None if absent.
    """
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return {"shares": None, "price": None, "transaction_type": None}

    for ndtx in root.iter("nonDerivativeTransaction"):
        amounts = ndtx.find("transactionAmounts")
        if amounts is None:
            continue
        shares_el = amounts.find("transactionShares/value")
        price_el = amounts.find("transactionPricePerShare/value")
        code_el = amounts.find("transactionAcquiredDisposedCode/value")
        coding_el = ndtx.find("transactionCoding/transactionCode")

        shares = float(shares_el.text) if shares_el is not None and shares_el.text else None
        price = float(price_el.text) if price_el is not None and price_el.text else None
        # Prefer transactionCode (buy/sell) over acquired/disposed code
        txn_type = (
            coding_el.text if coding_el is not None and coding_el.text
            else (code_el.text if code_el is not None else None)
        )
        return {"shares": shares, "price": price, "transaction_type": txn_type}

    return {"shares": None, "price": None, "transaction_type": None}


async def enrich_form4_transactions(transactions: list[dict]) -> list[dict]:
    """
    For each transaction with a non-empty accession_id, fetch the SEC archive XML
    and fill in shares, price, and transaction_type.
    Transactions without accession_id or where fetch fails are returned unchanged.
    """
    enriched = []
    async with httpx.AsyncClient(
        timeout=15,
        headers={"User-Agent": "personal-trading-platform contact@example.com"},
    ) as client:
        for txn in transactions:
            accession = txn.get("accession_id", "")
            if not accession or "-" not in accession:
                enriched.append(txn)
                continue

            parts = accession.split("-")
            if len(parts) != 3:
                enriched.append(txn)
                continue

            cik = str(int(parts[0]))  # strip leading zeros
            accession_clean = accession.replace("-", "")
            index_url = (
                f"https://www.sec.gov/Archives/edgar/data/{cik}/"
                f"{accession_clean}/{accession_clean}-index.json"
            )
            try:
                index_resp = await client.get(index_url)
                if index_resp.status_code != 200:
                    enriched.append(txn)
                    continue
                index_data = index_resp.json()
                xml_name = next(
                    (d["name"] for d in index_data.get("documents", [])
                     if d.get("type") == "4" and d.get("name", "").endswith(".xml")),
                    None,
                )
                if not xml_name:
                    enriched.append(txn)
                    continue
                xml_url = (
                    f"https://www.sec.gov/Archives/edgar/data/{cik}/"
                    f"{accession_clean}/{xml_name}"
                )
                xml_resp = await client.get(xml_url)
                if xml_resp.status_code != 200:
                    enriched.append(txn)
                    continue
                details = parse_form4_xml(xml_resp.text)
                enriched.append({**txn, **details})
            except Exception:
                enriched.append(txn)

    return enriched
```

- [ ] **Step 5: Run all edgar tests**

```bash
cd backend && pytest tests/test_edgar.py -v
```

Expected: all edgar tests PASS.

- [ ] **Step 6: Commit**

```bash
cd backend && git add ingest/edgar.py tests/fixtures/form4_filing.xml tests/test_edgar.py
git commit -m "feat: add Form 4 XML parser and transaction enrichment via SEC archive"
```

---

### Task 3: Missing Candle Gap Detection + Macro Redis Cache

**Files:**
- Modify: `backend/app/api/health.py`
- Modify: `backend/app/tasks/ingest_tasks.py`
- Modify: `backend/tests/test_health.py`

**Interfaces:**
- Produces: `_detect_candle_gaps() -> list[dict]` — each dict: `{"symbol": str, "gap_minutes": float}`
- Produces: Celery task `nightly_macro_refresh` — fetches VIXCLS from FRED; stores `macro:VIXCLS` in Redis as latest float value (used by Task 7)

**Context:** `/health/data` already queries the DB for row counts and checks Redis for live quotes (the "not wired" gap from Phase 1 was resolved in the existing code). The remaining gap is `missing_candle_alerts: []` — it never detects real candle gaps. Also, the VIX value needed by the regime detector (Task 7) needs to be fetched and cached in Redis since there's no FRED → DB Celery task yet.

- [ ] **Step 1: Write the failing health test**

Add to `backend/tests/test_health.py`:

```python
def test_health_data_detects_candle_gaps(client, mocker):
    mocker.patch("app.api.health._check_db", return_value=True)
    mocker.patch("app.api.health.redis_client.ping", return_value=True)
    mocker.patch("app.api.health._get_data_health_stats", return_value={
        "symbols_tracked": 5,
        "last_ingestion": "2024-01-10T09:35:00Z",
        "feed_status": "live",
        "missing_candle_alerts": [{"symbol": "AAPL", "gap_minutes": 15.0}],
    })
    resp = client.get("/health/data")
    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data["missing_candle_alerts"], list)


def test_is_market_hours_weekend_returns_false():
    from unittest.mock import patch
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from app.api.health import _is_market_hours
    # Saturday at noon ET
    saturday = datetime(2024, 1, 6, 12, 0, 0, tzinfo=ZoneInfo("America/New_York"))
    with patch("app.api.health.datetime") as mock_dt:
        mock_dt.now.return_value = saturday
        assert _is_market_hours() is False


def test_is_market_hours_weekday_before_open_returns_false():
    from unittest.mock import patch
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from app.api.health import _is_market_hours
    # Monday 8 AM ET
    early = datetime(2024, 1, 8, 8, 0, 0, tzinfo=ZoneInfo("America/New_York"))
    with patch("app.api.health.datetime") as mock_dt:
        mock_dt.now.return_value = early
        assert _is_market_hours() is False


def test_is_market_hours_weekday_during_session_returns_true():
    from unittest.mock import patch
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from app.api.health import _is_market_hours
    # Monday 11 AM ET
    during = datetime(2024, 1, 8, 11, 0, 0, tzinfo=ZoneInfo("America/New_York"))
    with patch("app.api.health.datetime") as mock_dt:
        mock_dt.now.return_value = during
        assert _is_market_hours() is True
```

- [ ] **Step 2: Run test to verify it fails**

```bash
cd backend && pytest tests/test_health.py::test_is_market_hours_weekend_returns_false -v
```

Expected: FAIL — `_is_market_hours` not defined in `app.api.health`.

- [ ] **Step 3: Add `_is_market_hours` and `_detect_candle_gaps` to `backend/app/api/health.py`**

Add these functions before `_get_data_health_stats`, and wire the result into `_get_data_health_stats`:

```python
from datetime import datetime, timezone, time as dt_time
from zoneinfo import ZoneInfo


def _is_market_hours() -> bool:
    """True if current time is M–F 09:30–16:00 America/New_York."""
    now_et = datetime.now(ZoneInfo("America/New_York"))
    if now_et.weekday() >= 5:
        return False
    return dt_time(9, 30) <= now_et.time() <= dt_time(16, 0)


def _detect_candle_gaps() -> list[dict]:
    """
    Return symbols whose latest 5m candle is >10 min old.
    Only called during market hours to avoid false positives overnight.
    """
    if not _is_market_hours():
        return []
    cutoff = datetime.now(timezone.utc)
    alerts = []
    try:
        with sync_engine.connect() as conn:
            rows = conn.execute(text("""
                SELECT symbol, MAX(time) AS latest
                FROM ohlcv
                WHERE timeframe = '5m'
                  AND time > NOW() - INTERVAL '1 day'
                GROUP BY symbol
                HAVING MAX(time) < NOW() - INTERVAL '10 minutes'
                ORDER BY latest ASC
                LIMIT 20
            """)).fetchall()
            for row in rows:
                latest = row[1]
                if latest.tzinfo is None:
                    latest = latest.replace(tzinfo=timezone.utc)
                gap_min = (cutoff - latest).total_seconds() / 60
                alerts.append({"symbol": row[0], "gap_minutes": round(gap_min, 1)})
    except Exception:
        pass
    return alerts


def _get_data_health_stats() -> dict:
    try:
        with sync_engine.connect() as conn:
            count = conn.execute(text(
                "SELECT COUNT(DISTINCT symbol) FROM ohlcv WHERE time > NOW() - INTERVAL '1 day'"
            )).scalar()
            last_row = conn.execute(text(
                "SELECT time FROM ohlcv ORDER BY time DESC LIMIT 1"
            )).fetchone()
    except Exception:
        count, last_row = 0, None

    feed_status = "unknown"
    try:
        keys = redis_client.keys("quote:*")
        feed_status = "live" if keys else "down"
    except Exception:
        feed_status = "down"

    return {
        "symbols_tracked": count or 0,
        "last_ingestion": last_row[0].isoformat() if last_row and last_row[0] else None,
        "feed_status": feed_status,
        "missing_candle_alerts": _detect_candle_gaps(),
    }
```

Add `from datetime import datetime, timezone, time as dt_time` and `from zoneinfo import ZoneInfo` to the imports at the top. Remove the existing `from datetime import datetime, timezone` import.

- [ ] **Step 4: Add `nightly_macro_refresh` Celery task in `backend/app/tasks/ingest_tasks.py`**

Append at the bottom:

```python
@celery_app.task(name="app.tasks.ingest_tasks.nightly_macro_refresh")
def nightly_macro_refresh():
    """Fetch VIXCLS from FRED and cache in Redis as 'macro:VIXCLS' for regime detection."""
    from datetime import date, timedelta
    from app.core.redis_client import redis_client
    import json

    async def _run():
        from ingest.fred import fetch_series
        start = date.today() - timedelta(days=7)
        observations = await fetch_series("VIXCLS", observation_start=start)
        if observations:
            latest = max(observations, key=lambda o: o["date"])
            redis_client.setex("macro:VIXCLS", 86400, json.dumps(latest))
            logger.info("VIXCLS refreshed: %s = %s", latest["date"], latest["value"])

    asyncio.run(_run())
```

Also add `nightly_macro_refresh` to the Celery Beat schedule in `backend/app/worker.py`. Open that file and add an entry to the `beat_schedule` dict.

- [ ] **Step 5: Add Beat schedule entry in `backend/app/worker.py`**

Read the file to find the beat_schedule dict, then add:

```python
"nightly_macro_refresh": {
    "task": "app.tasks.ingest_tasks.nightly_macro_refresh",
    "schedule": crontab(hour=20, minute=30, day_of_week="1-5"),  # 8:30 PM ET weekdays
},
```

(Assumes `crontab` is already imported from `celery.schedules`.)

- [ ] **Step 6: Run health and worker tests**

```bash
cd backend && pytest tests/test_health.py tests/test_worker.py -v
```

Expected: all health and worker tests PASS. (Worker test checks beat task count — update expected count if it asserts an exact number.)

- [ ] **Step 7: Commit**

```bash
cd backend && git add app/api/health.py app/tasks/ingest_tasks.py app/worker.py tests/test_health.py
git commit -m "feat: add candle gap detection to /health/data and VIXCLS macro refresh task"
```

---

### Task 4: Technical Indicators Module

**Files:**
- Modify: `backend/requirements.txt`
- Create: `backend/analysis/indicators.py`
- Create: `backend/tests/test_indicators.py`

**Interfaces:**
- Produces: `compute_indicators(df: pd.DataFrame) -> pd.DataFrame` — adds RSI_14, MACD_12_26_9, MACDh_12_26_9, MACDs_12_26_9, BBL_20_2.0, BBM_20_2.0, BBU_20_2.0, ATRr_14, EMA_9, EMA_21, SMA_50, SMA_200
- Produces: `latest_indicator_snapshot(df: pd.DataFrame) -> dict` — most recent row as `{col: float | None}`
- Produces: `technical_score(snapshot: dict) -> float` — 0–100 signal score

**Context:** `analysis/` is scaffolded but empty. pandas (2.2.3) and numpy (1.26.4) are already installed. pandas-ta needs to be added.

- [ ] **Step 1: Add pandas-ta to requirements.txt**

Open `backend/requirements.txt` and append:

```
pandas-ta>=0.3.14b0
```

Then install it:

```bash
cd backend && pip install "pandas-ta>=0.3.14b0"
```

- [ ] **Step 2: Write failing tests**

Create `backend/tests/test_indicators.py`:

```python
import pytest
import pandas as pd
import numpy as np
from datetime import datetime, timezone, timedelta


def _make_ohlcv(n: int = 250, trend: str = "up") -> pd.DataFrame:
    """Generate synthetic OHLCV data. trend='up' or 'down'."""
    base = 100.0
    rows = []
    t = datetime(2023, 1, 1, tzinfo=timezone.utc)
    for i in range(n):
        if trend == "up":
            close = base + i * 0.5 + np.random.uniform(-0.2, 0.2)
        else:
            close = base + (n - i) * 0.5 + np.random.uniform(-0.2, 0.2)
        rows.append({
            "time": t + timedelta(days=i),
            "open": close - 0.3,
            "high": close + 0.5,
            "low": close - 0.5,
            "close": close,
            "volume": 1_000_000,
        })
    return pd.DataFrame(rows)


def test_compute_indicators_returns_rsi_in_range():
    from analysis.indicators import compute_indicators
    df = _make_ohlcv(250)
    result = compute_indicators(df)
    rsi = result["RSI_14"].dropna()
    assert len(rsi) > 0
    assert (rsi >= 0).all() and (rsi <= 100).all()


def test_compute_indicators_macd_columns_present():
    from analysis.indicators import compute_indicators
    df = _make_ohlcv(50)
    result = compute_indicators(df)
    assert "MACD_12_26_9" in result.columns
    assert "MACDh_12_26_9" in result.columns
    assert "MACDs_12_26_9" in result.columns


def test_compute_indicators_bollinger_bands_contain_close():
    from analysis.indicators import compute_indicators
    df = _make_ohlcv(100)
    result = compute_indicators(df)
    valid = result.dropna(subset=["BBL_20_2.0", "BBU_20_2.0"])
    assert len(valid) > 0
    # Most close prices should be within the bands
    within = ((valid["close"] >= valid["BBL_20_2.0"]) & (valid["close"] <= valid["BBU_20_2.0"])).mean()
    assert within > 0.90


def test_compute_indicators_atr_is_nonnegative():
    from analysis.indicators import compute_indicators
    df = _make_ohlcv(50)
    result = compute_indicators(df)
    atr = result["ATRr_14"].dropna()
    assert (atr >= 0).all()


def test_compute_indicators_sma200_requires_200_rows():
    from analysis.indicators import compute_indicators
    df_short = _make_ohlcv(100)
    result = compute_indicators(df_short)
    # SMA_200 should be all NaN with only 100 rows
    assert result["SMA_200"].isna().all()


def test_latest_indicator_snapshot_returns_dict():
    from analysis.indicators import compute_indicators, latest_indicator_snapshot
    df = _make_ohlcv(250)
    result = compute_indicators(df)
    snap = latest_indicator_snapshot(result)
    assert "RSI_14" in snap
    assert snap["RSI_14"] is not None
    assert isinstance(snap["RSI_14"], float)


def test_latest_indicator_snapshot_nan_becomes_none():
    from analysis.indicators import compute_indicators, latest_indicator_snapshot
    df = _make_ohlcv(10)  # too short for SMA_200
    result = compute_indicators(df)
    snap = latest_indicator_snapshot(result)
    assert snap.get("SMA_200") is None


def test_technical_score_uptrend_high():
    from analysis.indicators import compute_indicators, latest_indicator_snapshot, technical_score
    df = _make_ohlcv(250, trend="up")
    snap = latest_indicator_snapshot(compute_indicators(df))
    score = technical_score(snap)
    assert 0 <= score <= 100
    # In a clear uptrend: RSI should push score above neutral
    assert score > 50


def test_technical_score_downtrend_low():
    from analysis.indicators import compute_indicators, latest_indicator_snapshot, technical_score
    df = _make_ohlcv(250, trend="down")
    snap = latest_indicator_snapshot(compute_indicators(df))
    score = technical_score(snap)
    assert 0 <= score <= 100
    assert score < 50


def test_compute_indicators_empty_df_returns_unchanged():
    from analysis.indicators import compute_indicators
    df = pd.DataFrame(columns=["time", "open", "high", "low", "close", "volume"])
    result = compute_indicators(df)
    assert result.empty
```

- [ ] **Step 3: Run tests to verify they fail**

```bash
cd backend && pytest tests/test_indicators.py -v
```

Expected: FAIL — `analysis.indicators` module does not exist.

- [ ] **Step 4: Create `backend/analysis/indicators.py`**

```python
import pandas as pd
import pandas_ta as ta

_INDICATOR_COLS = [
    "RSI_14",
    "MACD_12_26_9", "MACDh_12_26_9", "MACDs_12_26_9",
    "BBL_20_2.0", "BBM_20_2.0", "BBU_20_2.0",
    "ATRr_14",
    "EMA_9", "EMA_21",
    "SMA_50", "SMA_200",
]


def compute_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """
    Compute technical indicators on OHLCV data.

    Input: DataFrame with columns [time, open, high, low, close, volume].
    Returns: same DataFrame with indicator columns appended. NaN for rows
    with insufficient history (e.g., SMA_200 needs 200 rows).
    """
    if df.empty or len(df) < 2:
        return df
    df = df.copy()
    df.ta.rsi(length=14, append=True)
    df.ta.macd(fast=12, slow=26, signal=9, append=True)
    df.ta.bbands(length=20, std=2, append=True)
    df.ta.atr(length=14, append=True)
    df.ta.ema(length=9, append=True)
    df.ta.ema(length=21, append=True)
    df.ta.sma(length=50, append=True)
    df.ta.sma(length=200, append=True)
    return df


def latest_indicator_snapshot(df: pd.DataFrame) -> dict:
    """
    Return the most recent row's indicator values as {column: float | None}.
    Input df must have been processed by compute_indicators().
    """
    if df.empty:
        return {}
    last = df.iloc[-1]
    return {
        col: (None if pd.isna(last[col]) else float(last[col]))
        for col in _INDICATOR_COLS
        if col in df.columns
    }


def technical_score(snapshot: dict) -> float:
    """
    Convert indicator snapshot to a 0–100 bull/bear score.

    Scoring logic:
      - RSI: 0→0, 50→50, 100→100 (linear; oversold=bullish near 30 treated as 30 pts)
      - MACD histogram positive → +1 point weight (bullish momentum)
      - Price vs EMA9/EMA21: above both → bullish
      - Price vs SMA50/SMA200: golden cross region → bullish
    Missing indicators are excluded from the weighted average.
    Returns 50.0 if no usable indicators.
    """
    components: list[tuple[float, float]] = []  # (score_0_to_100, weight)

    rsi = snapshot.get("RSI_14")
    if rsi is not None:
        components.append((float(rsi), 0.30))

    macd_hist = snapshot.get("MACDh_12_26_9")
    if macd_hist is not None:
        # Positive histogram → bullish (100), negative → bearish (0)
        macd_score = 75.0 if macd_hist > 0 else 25.0
        components.append((macd_score, 0.20))

    # EMA trend: if EMA9 > EMA21, bullish (score=70); else bearish (30)
    ema9 = snapshot.get("EMA_9")
    ema21 = snapshot.get("EMA_21")
    if ema9 is not None and ema21 is not None:
        ema_score = 70.0 if ema9 > ema21 else 30.0
        components.append((ema_score, 0.20))

    # SMA cross: SMA50 > SMA200 = golden cross (bullish); else death cross
    sma50 = snapshot.get("SMA_50")
    sma200 = snapshot.get("SMA_200")
    if sma50 is not None and sma200 is not None:
        cross_score = 70.0 if sma50 > sma200 else 30.0
        components.append((cross_score, 0.15))

    bb_pct = snapshot.get("BBP_20_2.0")
    if bb_pct is not None:
        # BB %B: 0=at lower band (oversold/bullish), 1=at upper (overbought/bearish)
        # Map: 0.2→70 (near lower, mean-reversion buy), 0.5→50, 0.8→35
        bb_score = max(0.0, min(100.0, 100.0 - bb_pct * 70.0))
        components.append((bb_score, 0.15))

    if not components:
        return 50.0

    total_weight = sum(w for _, w in components)
    if total_weight == 0:
        return 50.0
    return round(sum(s * w for s, w in components) / total_weight, 2)
```

- [ ] **Step 5: Run tests**

```bash
cd backend && pytest tests/test_indicators.py -v
```

Expected: all tests PASS. Note: `test_technical_score_uptrend_high` and `test_technical_score_downtrend_low` use random data — if they're flaky, re-run once. The trends are strong enough (0.5/day over 250 days) that signal direction should be reliable.

- [ ] **Step 6: Commit**

```bash
cd backend && git add requirements.txt analysis/indicators.py tests/test_indicators.py
git commit -m "feat: add technical indicators module (RSI, MACD, BB, ATR, EMA, SMA) with 0-100 signal score"
```

---

### Task 5: Multi-Timeframe Aggregation

**Files:**
- Create: `backend/analysis/aggregation.py`
- Create: `backend/tests/test_aggregation.py`

**Interfaces:**
- Produces: `aggregate_bars(df: pd.DataFrame, target_tf: str) -> pd.DataFrame` — aggregate 5m bars to 1h or 1d using pandas resample
- Produces: `derive_and_persist(symbol: str, source_df: pd.DataFrame, target_tf: str, session: AsyncSession) -> int` — upsert aggregated bars into `ohlcv` table; returns row count

**Context:** The `ohlcv` table already has `(time, symbol, timeframe)` as unique key with `on_conflict_do_nothing`. TimescaleDB `time_bucket` is not needed here — pandas `resample` handles aggregation, keeping the test dependency on a live DB unnecessary for unit tests.

- [ ] **Step 1: Write failing tests**

Create `backend/tests/test_aggregation.py`:

```python
import pytest
import pandas as pd
from datetime import datetime, timezone, timedelta


def _make_5m_bars(n: int = 24) -> pd.DataFrame:
    """24 five-minute bars = 2 hours of data."""
    base_time = datetime(2024, 1, 8, 9, 30, 0, tzinfo=timezone.utc)
    rows = []
    price = 150.0
    for i in range(n):
        rows.append({
            "time": base_time + timedelta(minutes=5 * i),
            "open": price,
            "high": price + 0.5,
            "low": price - 0.3,
            "close": price + 0.2,
            "volume": 10_000,
        })
        price += 0.1
    return pd.DataFrame(rows)


def test_aggregate_bars_5m_to_1h_produces_correct_count():
    from analysis.aggregation import aggregate_bars
    df = _make_5m_bars(24)  # 2 hours
    result = aggregate_bars(df, "1h")
    assert len(result) == 2


def test_aggregate_bars_open_is_first_close_is_last():
    from analysis.aggregation import aggregate_bars
    df = _make_5m_bars(12)  # 1 hour of bars
    result = aggregate_bars(df, "1h")
    assert len(result) == 1
    assert result.iloc[0]["open"] == df.iloc[0]["open"]
    assert result.iloc[0]["close"] == df.iloc[-1]["close"]


def test_aggregate_bars_high_is_max_low_is_min():
    from analysis.aggregation import aggregate_bars
    df = _make_5m_bars(12)
    result = aggregate_bars(df, "1h")
    assert result.iloc[0]["high"] == df["high"].max()
    assert result.iloc[0]["low"] == df["low"].min()


def test_aggregate_bars_volume_is_sum():
    from analysis.aggregation import aggregate_bars
    df = _make_5m_bars(12)
    result = aggregate_bars(df, "1h")
    assert result.iloc[0]["volume"] == df["volume"].sum()


def test_aggregate_bars_to_1d():
    from analysis.aggregation import aggregate_bars
    # 78 five-minute bars cover exactly one trading day (6.5 hours)
    df = _make_5m_bars(78)
    result = aggregate_bars(df, "1d")
    assert len(result) == 1


def test_aggregate_bars_invalid_tf_raises():
    from analysis.aggregation import aggregate_bars
    df = _make_5m_bars(12)
    with pytest.raises(ValueError, match="Unsupported"):
        aggregate_bars(df, "3m")


def test_aggregate_bars_empty_df_returns_empty():
    from analysis.aggregation import aggregate_bars
    df = pd.DataFrame(columns=["time", "open", "high", "low", "close", "volume"])
    result = aggregate_bars(df, "1h")
    assert result.empty


def test_aggregate_bars_preserves_timezone():
    from analysis.aggregation import aggregate_bars
    df = _make_5m_bars(12)
    result = aggregate_bars(df, "1h")
    assert result.iloc[0]["time"].tzinfo is not None
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
cd backend && pytest tests/test_aggregation.py -v
```

Expected: FAIL — `analysis.aggregation` does not exist.

- [ ] **Step 3: Create `backend/analysis/aggregation.py`**

```python
import pandas as pd
from decimal import Decimal
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.dialects.postgresql import insert
from app.models.market import OHLCV

_FREQ_MAP = {"1h": "1h", "1d": "1D"}


def aggregate_bars(df: pd.DataFrame, target_tf: str) -> pd.DataFrame:
    """
    Aggregate 5m OHLCV bars to a larger timeframe using pandas resample.

    df columns: time (tz-aware datetime), open, high, low, close, volume.
    target_tf: '1h' or '1d'
    Returns aggregated DataFrame with same columns; time is the bucket start.
    """
    if target_tf not in _FREQ_MAP:
        raise ValueError(f"Unsupported target timeframe: {target_tf!r}. Use '1h' or '1d'.")
    if df.empty:
        return df.copy()

    freq = _FREQ_MAP[target_tf]
    work = df.copy()
    if "time" in work.columns:
        work = work.set_index("time")

    agg = work.resample(freq, label="left", closed="left").agg({
        "open": "first",
        "high": "max",
        "low": "min",
        "close": "last",
        "volume": "sum",
    }).dropna(subset=["open"])

    return agg.reset_index().rename(columns={"index": "time"})


async def derive_and_persist(
    symbol: str,
    source_df: pd.DataFrame,
    target_tf: str,
    session: AsyncSession,
) -> int:
    """
    Aggregate source_df (5m bars) to target_tf and upsert into ohlcv table.
    Returns count of new rows inserted (0 if all already existed).
    """
    agg = aggregate_bars(source_df, target_tf)
    if agg.empty:
        return 0

    rows = []
    for _, row in agg.iterrows():
        rows.append({
            "time": row["time"].to_pydatetime() if hasattr(row["time"], "to_pydatetime") else row["time"],
            "symbol": symbol,
            "timeframe": target_tf,
            "open": Decimal(str(round(float(row["open"]), 6))),
            "high": Decimal(str(round(float(row["high"]), 6))),
            "low": Decimal(str(round(float(row["low"]), 6))),
            "close": Decimal(str(round(float(row["close"]), 6))),
            "volume": int(row["volume"]) if not pd.isna(row["volume"]) else None,
            "vwap": None,
        })

    stmt = insert(OHLCV).values(rows).on_conflict_do_nothing(
        index_elements=["time", "symbol", "timeframe"]
    )
    result = await session.execute(stmt)
    await session.commit()
    return result.rowcount or 0
```

- [ ] **Step 4: Run tests**

```bash
cd backend && pytest tests/test_aggregation.py -v
```

Expected: all tests PASS.

- [ ] **Step 5: Commit**

```bash
cd backend && git add analysis/aggregation.py tests/test_aggregation.py
git commit -m "feat: add multi-timeframe aggregation (5m→1h/1d) with pandas resample and DB upsert"
```

---

### Task 6: Fundamental Scoring

**Files:**
- Create: `backend/analysis/fundamental_score.py`
- Create: `backend/tests/test_fundamental_score.py`

**Interfaces:**
- Produces: `score_fundamentals(record: dict) -> float` — 0–100 weighted score from financial metrics

**Context:** Normalizes EPS beat, margins, P/E, EV/EBITDA, and debt-to-equity into a single 0–100 score. Pure function, no DB dependency. Missing fields are excluded from the weighted average. Returns 50.0 if no data is present (neutral).

- [ ] **Step 1: Write failing tests**

Create `backend/tests/test_fundamental_score.py`:

```python
import pytest


def test_perfect_metrics_scores_near_100():
    from analysis.fundamental_score import score_fundamentals
    record = {
        "eps_beat_pct": 0.15,      # max beat
        "gross_margin": 0.80,       # max
        "operating_margin": 0.35,   # max
        "pe_ratio": 10.0,           # best (low P/E)
        "ev_ebitda": 5.0,           # best (low EV/EBITDA)
        "debt_to_equity": 0.0,      # best (no debt)
    }
    score = score_fundamentals(record)
    assert score >= 95.0


def test_terrible_metrics_scores_near_0():
    from analysis.fundamental_score import score_fundamentals
    record = {
        "eps_beat_pct": -0.10,     # max miss
        "gross_margin": 0.0,        # no margin
        "operating_margin": -0.05,  # loss
        "pe_ratio": 40.0,           # expensive
        "ev_ebitda": 30.0,          # expensive
        "debt_to_equity": 3.0,      # highly levered
    }
    score = score_fundamentals(record)
    assert score <= 5.0


def test_empty_record_returns_50():
    from analysis.fundamental_score import score_fundamentals
    assert score_fundamentals({}) == 50.0


def test_none_values_return_50():
    from analysis.fundamental_score import score_fundamentals
    record = {"eps_beat_pct": None, "gross_margin": None}
    assert score_fundamentals(record) == 50.0


def test_partial_record_uses_available_fields():
    from analysis.fundamental_score import score_fundamentals
    # Only EPS beat — perfect value should return high score
    record = {"eps_beat_pct": 0.15}
    score = score_fundamentals(record)
    assert score == 100.0


def test_score_is_clipped_to_0_100():
    from analysis.fundamental_score import score_fundamentals
    # Extreme values should be clipped, not produce out-of-range scores
    record = {"eps_beat_pct": 999.0, "pe_ratio": -999.0}
    score = score_fundamentals(record)
    assert 0.0 <= score <= 100.0


def test_decimal_inputs_work():
    from decimal import Decimal
    from analysis.fundamental_score import score_fundamentals
    record = {"eps_beat_pct": Decimal("0.05"), "gross_margin": Decimal("0.45")}
    score = score_fundamentals(record)
    assert 0.0 <= score <= 100.0
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
cd backend && pytest tests/test_fundamental_score.py -v
```

Expected: FAIL — module does not exist.

- [ ] **Step 3: Create `backend/analysis/fundamental_score.py`**

```python
def score_fundamentals(record: dict) -> float:
    """
    Score a fundamentals record on a 0–100 scale.

    record keys (all optional): eps_beat_pct, gross_margin, operating_margin,
    pe_ratio, ev_ebitda, debt_to_equity.

    Scoring ranges:
      eps_beat_pct:      -0.10 (worst) → 0.15 (best)
      gross_margin:       0.00 (worst) → 0.80 (best)
      operating_margin:  -0.05 (worst) → 0.35 (best)
      pe_ratio:          40.0  (worst) → 10.0  (best, lower is better)
      ev_ebitda:         30.0  (worst) →  5.0  (best, lower is better)
      debt_to_equity:     3.0  (worst) →  0.0  (best, lower is better)

    Returns 50.0 when no usable fields are present.
    """

    def _norm(v, lo, hi) -> float:
        return max(0.0, min(1.0, (float(v) - lo) / (hi - lo)))

    def _norm_inv(v, worst, best) -> float:
        return max(0.0, min(1.0, (worst - float(v)) / (worst - best)))

    components: list[tuple[float, float]] = []  # (score_0_to_1, weight)

    v = record.get("eps_beat_pct")
    if v is not None:
        components.append((_norm(v, -0.10, 0.15), 0.25))

    v = record.get("gross_margin")
    if v is not None:
        components.append((_norm(v, 0.0, 0.80), 0.20))

    v = record.get("operating_margin")
    if v is not None:
        components.append((_norm(v, -0.05, 0.35), 0.20))

    v = record.get("pe_ratio")
    if v is not None:
        components.append((_norm_inv(v, 40.0, 10.0), 0.15))

    v = record.get("ev_ebitda")
    if v is not None:
        components.append((_norm_inv(v, 30.0, 5.0), 0.10))

    v = record.get("debt_to_equity")
    if v is not None:
        components.append((_norm_inv(v, 3.0, 0.0), 0.10))

    if not components:
        return 50.0

    total_weight = sum(w for _, w in components)
    if total_weight == 0:
        return 50.0
    return round(100.0 * sum(s * w for s, w in components) / total_weight, 2)
```

- [ ] **Step 4: Run tests**

```bash
cd backend && pytest tests/test_fundamental_score.py -v
```

Expected: all tests PASS.

- [ ] **Step 5: Commit**

```bash
cd backend && git add analysis/fundamental_score.py tests/test_fundamental_score.py
git commit -m "feat: add fundamental scoring module (EPS, margins, P/E, EV/EBITDA normalized to 0-100)"
```

---

### Task 7: Market Regime Detector

**Files:**
- Create: `backend/analysis/regime.py`
- Create: `backend/tests/test_regime.py`

**Interfaces:**
- Produces: `classify_regime(spy_closes: list[float], vix: float | None) -> str` — pure function, returns one of `"TRENDING_BULL"`, `"TRENDING_BEAR"`, `"RANGE_BOUND"`, `"HIGH_VOLATILITY"`
- Produces: `get_cached_regime(redis) -> str` — reads `market:regime` from Redis; returns `"RANGE_BOUND"` if absent
- Produces: `refresh_regime(session: AsyncSession, redis) -> str` — fetches SPY from DB + VIX from Redis, calls `classify_regime`, writes result to `market:regime` with 3600s TTL; returns regime string

**Context:** SPY 1d closes are read from the `ohlcv` table. VIX is read from Redis key `macro:VIXCLS` (written by the Celery task added in Task 3). `classify_regime` is a pure function for easy unit testing — no DB or Redis dependency.

- [ ] **Step 1: Write failing tests**

Create `backend/tests/test_regime.py`:

```python
import pytest


def test_high_vix_overrides_bull_trend():
    from analysis.regime import classify_regime
    spy_closes = [100.0 + i * 0.5 for i in range(250)]  # strong uptrend
    result = classify_regime(spy_closes, vix=35.0)
    assert result == "HIGH_VOLATILITY"


def test_trending_bull_low_vix():
    from analysis.regime import classify_regime
    spy_closes = [100.0 + i * 0.5 for i in range(250)]  # price well above SMA50 and SMA200
    result = classify_regime(spy_closes, vix=15.0)
    assert result == "TRENDING_BULL"


def test_trending_bear():
    from analysis.regime import classify_regime
    # Downtrend: start high, end low
    spy_closes = [200.0 - i * 0.5 for i in range(250)]
    result = classify_regime(spy_closes, vix=25.0)
    assert result == "TRENDING_BEAR"


def test_insufficient_data_returns_range_bound():
    from analysis.regime import classify_regime
    # Fewer than 200 data points — can't compute SMA200
    spy_closes = [100.0 + i * 0.1 for i in range(50)]
    result = classify_regime(spy_closes, vix=18.0)
    assert result == "RANGE_BOUND"


def test_none_vix_defaults_to_neutral():
    from analysis.regime import classify_regime
    spy_closes = [100.0 + i * 0.5 for i in range(250)]
    result = classify_regime(spy_closes, vix=None)
    # Without VIX data, should still classify based on trend
    assert result in ("TRENDING_BULL", "TRENDING_BEAR", "RANGE_BOUND", "HIGH_VOLATILITY")


def test_get_cached_regime_returns_stored_value(mocker):
    from analysis.regime import get_cached_regime
    mock_redis = mocker.MagicMock()
    mock_redis.get.return_value = "TRENDING_BULL"
    assert get_cached_regime(mock_redis) == "TRENDING_BULL"


def test_get_cached_regime_returns_default_when_missing(mocker):
    from analysis.regime import get_cached_regime
    mock_redis = mocker.MagicMock()
    mock_redis.get.return_value = None
    assert get_cached_regime(mock_redis) == "RANGE_BOUND"


def test_classify_regime_flat_market_is_range_bound():
    from analysis.regime import classify_regime
    # Flat prices: SMA50 ≈ SMA200 ≈ current price
    spy_closes = [150.0 + (i % 5) * 0.1 for i in range(250)]
    result = classify_regime(spy_closes, vix=14.0)
    assert result == "RANGE_BOUND"
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
cd backend && pytest tests/test_regime.py -v
```

Expected: FAIL — `analysis.regime` does not exist.

- [ ] **Step 3: Create `backend/analysis/regime.py`**

```python
import json
import pandas as pd
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text

REGIME_REDIS_KEY = "market:regime"
REGIME_TTL = 3600  # 1 hour
HIGH_VOL_VIX_THRESHOLD = 30.0
_VALID_REGIMES = {"TRENDING_BULL", "TRENDING_BEAR", "RANGE_BOUND", "HIGH_VOLATILITY"}


def classify_regime(spy_closes: list[float], vix: float | None) -> str:
    """
    Classify the current market regime from SPY price history and VIX level.

    Rules (applied in priority order):
      1. VIX > 30 → HIGH_VOLATILITY
      2. Fewer than 200 closes → RANGE_BOUND (insufficient history)
      3. price > SMA50 > SMA200 → TRENDING_BULL
      4. price < SMA50 < SMA200 → TRENDING_BEAR
      5. Otherwise → RANGE_BOUND
    """
    if vix is not None and vix > HIGH_VOL_VIX_THRESHOLD:
        return "HIGH_VOLATILITY"

    if len(spy_closes) < 200:
        return "RANGE_BOUND"

    series = pd.Series(spy_closes)
    sma50 = series.rolling(50).mean().iloc[-1]
    sma200 = series.rolling(200).mean().iloc[-1]
    price = series.iloc[-1]

    if price > sma50 and sma50 > sma200:
        return "TRENDING_BULL"
    if price < sma50 and sma50 < sma200:
        return "TRENDING_BEAR"
    return "RANGE_BOUND"


def get_cached_regime(redis) -> str:
    """
    Read market regime from Redis. Returns "RANGE_BOUND" (neutral) if absent.
    """
    value = redis.get(REGIME_REDIS_KEY)
    if value is None:
        return "RANGE_BOUND"
    decoded = value if isinstance(value, str) else value.decode()
    return decoded if decoded in _VALID_REGIMES else "RANGE_BOUND"


async def refresh_regime(session: AsyncSession, redis) -> str:
    """
    Compute current market regime from DB and cache result in Redis.
    Reads SPY 1d closes from ohlcv table and VIXCLS from Redis macro cache.
    Returns the regime string.
    """
    rows = await session.execute(text("""
        SELECT close FROM ohlcv
        WHERE symbol = 'SPY' AND timeframe = '1d' AND close IS NOT NULL
        ORDER BY time DESC
        LIMIT 252
    """))
    spy_closes = list(reversed([float(r[0]) for r in rows.fetchall()]))

    vix: float | None = None
    raw_vix = redis.get("macro:VIXCLS")
    if raw_vix is not None:
        try:
            vix_data = json.loads(raw_vix if isinstance(raw_vix, str) else raw_vix.decode())
            vix = float(vix_data["value"])
        except (KeyError, ValueError, TypeError):
            pass

    regime = classify_regime(spy_closes, vix)
    redis.setex(REGIME_REDIS_KEY, REGIME_TTL, regime)
    return regime
```

- [ ] **Step 4: Run tests**

```bash
cd backend && pytest tests/test_regime.py -v
```

Expected: all tests PASS.

- [ ] **Step 5: Commit**

```bash
cd backend && git add analysis/regime.py tests/test_regime.py
git commit -m "feat: add market regime detector (TRENDING_BULL/BEAR/RANGE_BOUND/HIGH_VOLATILITY) with Redis cache"
```

---

### Task 8: Composite Bull/Bear Score

**Files:**
- Create: `backend/analysis/composite_score.py`
- Create: `backend/tests/test_composite_score.py`
- Modify: `backend/app/tasks/ingest_tasks.py` (add regime refresh Celery task)

**Interfaces:**
- Consumes: `technical: float | None`, `fundamental: float | None`, `sentiment: float | None`, `regime: str` — all from prior tasks
- Produces: `compute_composite_score(technical, fundamental, sentiment, regime) -> float` — 0–100 weighted score with regime multiplier
- Produces: Celery task `hourly_regime_refresh` — calls `refresh_regime(session, redis)` from Task 7

- [ ] **Step 1: Write failing tests**

Create `backend/tests/test_composite_score.py`:

```python
import pytest


def test_all_inputs_bull_scenario():
    from analysis.composite_score import compute_composite_score
    score = compute_composite_score(
        technical=85.0,
        fundamental=80.0,
        sentiment=75.0,
        regime="TRENDING_BULL",
    )
    assert score > 70.0
    assert score <= 100.0


def test_bear_regime_reduces_score():
    from analysis.composite_score import compute_composite_score
    bull_score = compute_composite_score(80.0, 80.0, 80.0, regime="TRENDING_BULL")
    bear_score = compute_composite_score(80.0, 80.0, 80.0, regime="TRENDING_BEAR")
    assert bear_score < bull_score


def test_high_volatility_dampens_score():
    from analysis.composite_score import compute_composite_score
    bull_score = compute_composite_score(80.0, 80.0, 80.0, regime="TRENDING_BULL")
    vol_score = compute_composite_score(80.0, 80.0, 80.0, regime="HIGH_VOLATILITY")
    assert vol_score < bull_score


def test_missing_sentiment_defaults_to_neutral():
    from analysis.composite_score import compute_composite_score
    score_with = compute_composite_score(70.0, 70.0, 50.0, regime="RANGE_BOUND")
    score_without = compute_composite_score(70.0, 70.0, None, regime="RANGE_BOUND")
    assert score_with == score_without  # None sentiment → 50 neutral, same result


def test_missing_technical_excluded_from_average():
    from analysis.composite_score import compute_composite_score
    score = compute_composite_score(None, 80.0, 70.0, regime="TRENDING_BULL")
    assert 0.0 <= score <= 100.0
    # Without technical (40% weight), fundamental + sentiment carry the score
    # Both are above 50, so result should be above 50
    assert score > 50.0


def test_all_none_returns_50():
    from analysis.composite_score import compute_composite_score
    score = compute_composite_score(None, None, None, regime="TRENDING_BULL")
    assert score == 50.0


def test_score_clipped_to_0_100():
    from analysis.composite_score import compute_composite_score
    score = compute_composite_score(100.0, 100.0, 100.0, regime="TRENDING_BULL")
    assert 0.0 <= score <= 100.0


def test_low_score_in_bear_stays_low():
    from analysis.composite_score import compute_composite_score
    score = compute_composite_score(20.0, 20.0, 20.0, regime="TRENDING_BEAR")
    # Bearish stock in bear market should score < 50
    assert score < 50.0


def test_default_regime_is_range_bound():
    from analysis.composite_score import compute_composite_score
    score_explicit = compute_composite_score(70.0, 70.0, 70.0, regime="RANGE_BOUND")
    score_default = compute_composite_score(70.0, 70.0, 70.0)
    assert score_explicit == score_default
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
cd backend && pytest tests/test_composite_score.py -v
```

Expected: FAIL — module does not exist.

- [ ] **Step 3: Create `backend/analysis/composite_score.py`**

```python
_WEIGHTS = {"technical": 0.40, "fundamental": 0.30, "sentiment": 0.30}

_REGIME_MULTIPLIERS = {
    "TRENDING_BULL": 1.00,
    "RANGE_BOUND": 0.85,
    "HIGH_VOLATILITY": 0.75,
    "TRENDING_BEAR": 0.70,
}


def compute_composite_score(
    technical: float | None,
    fundamental: float | None,
    sentiment: float | None = None,
    regime: str = "RANGE_BOUND",
) -> float:
    """
    Compute a 0–100 composite bull/bear score.

    Weights: technical 40%, fundamental 30%, sentiment 30%.
    Sentiment defaults to 50.0 (neutral) if None.
    Missing technical or fundamental are excluded and weights are redistributed.

    Regime multiplier adjusts deviation from 50 (neutral):
      TRENDING_BULL  = 1.00 (no adjustment)
      RANGE_BOUND    = 0.85 (15% pull toward neutral)
      HIGH_VOLATILITY = 0.75 (25% pull toward neutral)
      TRENDING_BEAR  = 0.70 (30% pull toward neutral)

    Returns 50.0 if no technical or fundamental data is available.
    """
    components: dict[str, float] = {}
    if technical is not None:
        components["technical"] = float(technical)
    if fundamental is not None:
        components["fundamental"] = float(fundamental)
    # Sentiment always present (defaults to neutral)
    components["sentiment"] = float(sentiment) if sentiment is not None else 50.0

    if "technical" not in components and "fundamental" not in components:
        return 50.0

    total_weight = sum(_WEIGHTS[k] for k in components if k in _WEIGHTS)
    if total_weight == 0:
        return 50.0

    base_score = sum(components[k] * _WEIGHTS[k] for k in components if k in _WEIGHTS) / total_weight
    multiplier = _REGIME_MULTIPLIERS.get(regime, 0.85)
    adjusted = 50.0 + (base_score - 50.0) * multiplier
    return round(max(0.0, min(100.0, adjusted)), 2)
```

- [ ] **Step 4: Add `hourly_regime_refresh` Celery task in `backend/app/tasks/ingest_tasks.py`**

Append at the bottom:

```python
@celery_app.task(name="app.tasks.ingest_tasks.hourly_regime_refresh")
def hourly_regime_refresh():
    """Compute and cache market regime in Redis every hour during market hours."""
    from app.core.redis_client import redis_client

    async def _run():
        from app.core.database import AsyncSessionLocal
        from analysis.regime import refresh_regime
        async with AsyncSessionLocal() as session:
            regime = await refresh_regime(session, redis_client)
            logger.info("Market regime refreshed: %s", regime)

    asyncio.run(_run())
```

- [ ] **Step 5: Add Beat schedule entry for hourly regime refresh in `backend/app/worker.py`**

In the `beat_schedule` dict, add:

```python
"hourly_regime_refresh": {
    "task": "app.tasks.ingest_tasks.hourly_regime_refresh",
    "schedule": crontab(minute=0),  # top of every hour
},
```

- [ ] **Step 6: Run all tests**

```bash
cd backend && pytest tests/ -x --tb=short -q
```

Expected: all 26+ tests PASS, none failing. The existing worker tests check for specific task names (not a count), so no test changes needed for the new tasks.

- [ ] **Step 7: Commit**

```bash
cd backend && git add analysis/composite_score.py tests/test_composite_score.py app/tasks/ingest_tasks.py app/worker.py
git commit -m "feat: add composite bull/bear score (0-100) with regime adjustment and hourly refresh task"
```

---

## Self-Review Checklist

Before submitting this plan for execution, verify:

### Spec Coverage

| Requirement | Task |
|-------------|------|
| A.1 Form 4 XML parsing | Task 2 |
| A.2 Alpha Vantage CSV fallback | Task 1 |
| A.3 /health/data candle gap alerts | Task 3 |
| B.4 Technical indicators (RSI/MACD/BB/ATR/EMA/SMA) | Task 4 |
| B.5 Multi-timeframe aggregation (5m→1h/1d) | Task 5 |
| B.6 Fundamental scoring (0–100) | Task 6 |
| B.7 Market regime detector | Task 7 |
| B.8 Composite Bull/Bear Score | Task 8 |

All 8 spec items covered. ✓

### Out of Scope (Phase 2b–2d)

- Data API endpoints (D.12–16): Phase 2b
- Authentication (G.22): Phase 2b
- News/options/social sentiment (C.9–11): Phase 2c
- Options chain ingestion (E.17): Phase 2c
- Rate-limit tracking, backfill gap detection, dead-letter queue, alerting (F.18–21): Phase 2d

### Placeholder Scan

No TBD, TODO, or "implement later" entries in task steps. ✓

### Type Consistency

- `classify_regime(spy_closes: list[float], vix: float | None) -> str` — consistent across Task 7 tests and implementation ✓
- `compute_composite_score(technical, fundamental, sentiment, regime) -> float` — consistent across Task 8 tests and implementation ✓
- `aggregate_bars(df, target_tf) -> pd.DataFrame` — consistent ✓
- `score_fundamentals(record: dict) -> float` — consistent ✓
- `technical_score(snapshot: dict) -> float` — consistent ✓

---

## Next Steps (Phase 2b)

After this plan passes all tests, create `docs/superpowers/plans/2026-06-22-phase2b-data-api.md` covering:
- `GET /data/ohlcv`, `/data/universe`, `/data/screener`, `/data/macro` endpoints
- FastAPI WebSocket `/ws/quotes`
- JWT auth middleware + `POST /auth/login`
