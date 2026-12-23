"""
Fundamentals ingest: SEC EDGAR XBRL company facts → quarterly/annual rows in
the `fundamentals` table (§5.2 fundamental analysis module input).

No API key needed — EDGAR requires only a descriptive User-Agent header (see
ingest/edgar.py, which uses the same one). Ticker→CIK resolution goes through
SEC's public company_tickers.json, downloaded to disk (_TICKER_MAP_PATH) and
refreshed at most weekly since it rarely changes and is ~1MB — see
_ensure_ticker_map_file(). That file also carries each company's registered
name (the `title` field), so the on-disk map doubles as a free name lookup
for ingest/sectors.py's symbol-metadata backfill — see get_cik_and_name().

pe_ratio, ev_ebitda, and eps_beat_pct are intentionally left unpopulated here:
they need live market price / consensus-estimate data this module doesn't
have, not a raw XBRL fact. analysis/valuation.py and score_fundamentals()
already tolerate missing fields.
"""
import json
import logging
import time
from datetime import date
from pathlib import Path

import httpx
from sqlalchemy import text

logger = logging.getLogger(__name__)

_SEC_HEADERS = {"User-Agent": "personal-trading-platform contact@example.com"}
_TICKER_MAP_PATH = Path(__file__).resolve().parent.parent / "data" / "company_tickers.json"
_TICKER_MAP_MAX_AGE_SECONDS = 7 * 86400  # weekly — see refresh_company_tickers_file()

# In-process copy of the parsed file, so a burst of lookups (e.g. the nightly
# 300-symbol sector/fundamentals refresh) doesn't re-read+re-parse the ~1MB
# file per symbol. Keyed off the file's mtime so a refresh from another
# worker process is picked up on this process's next lookup.
_ticker_map_cache: dict[str, dict] | None = None
_ticker_map_cache_mtime: float | None = None

# Companies report quarterly (~90 days apart); treat a symbol's fundamentals
# as stale a bit past that so a slightly-late filing doesn't churn a refetch.
FUNDAMENTALS_STALE_DAYS = 100

# Tag lists are tried in order for each period: companies change tags over the
# years, so a tag's presence somewhere says nothing about the latest quarter.
_REVENUE_TAGS = [
    "Revenues",
    "RevenuesNetOfInterestExpense",  # banks
    "RevenueFromContractWithCustomerExcludingAssessedTax",
    "RevenueFromContractWithCustomerIncludingAssessedTax",
]
_NET_INCOME_TAGS = ["NetIncomeLoss"]
_GROSS_PROFIT_TAGS = ["GrossProfit"]
_COGS_TAGS = ["CostOfRevenue", "CostOfGoodsAndServicesSold"]
_OPERATING_INCOME_TAGS = ["OperatingIncomeLoss"]
_OPERATING_CASH_FLOW_TAGS = ["NetCashProvidedByUsedInOperatingActivities"]
_CAPEX_TAGS = ["PaymentsToAcquirePropertyPlantAndEquipment"]
_EPS_TAGS = ["EarningsPerShareDiluted", "EarningsPerShareBasic"]
_LIABILITIES_TAGS = ["Liabilities"]
_EQUITY_TAGS = ["StockholdersEquity"]


def symbols_needing_fundamentals_refresh(conn, limit: int = 100) -> list[str]:
    """Symbols with recent daily bars whose fundamentals are missing or stale
    (no row, or the newest report_date is more than FUNDAMENTALS_STALE_DAYS old)."""
    rows = conn.execute(text("""
        SELECT DISTINCT o.symbol FROM ohlcv o
        LEFT JOIN (
            SELECT symbol, MAX(report_date) AS latest FROM fundamentals GROUP BY symbol
        ) f ON f.symbol = o.symbol
        WHERE o.timeframe = '1d' AND o.time > NOW() - INTERVAL '10 days'
          AND (f.latest IS NULL OR f.latest < CURRENT_DATE - make_interval(days => :stale))
        ORDER BY o.symbol LIMIT :lim
    """), {"stale": FUNDAMENTALS_STALE_DAYS, "lim": limit}).fetchall()
    return [r[0] for r in rows]


def _parse_ticker_map(raw: bytes) -> dict[str, dict]:
    data = json.loads(raw)
    return {
        v["ticker"].upper(): {"cik": str(v["cik_str"]).zfill(10), "name": v.get("title")}
        for v in data.values()
    }


async def _download_ticker_map_file(path: Path = _TICKER_MAP_PATH) -> None:
    """Fetch company_tickers.json and write it to `path` atomically (download
    to a temp file, then os.replace) so a concurrent reader in another
    process never sees a partially-written file."""
    async with httpx.AsyncClient(timeout=30, headers=_SEC_HEADERS) as client:
        resp = await client.get("https://www.sec.gov/files/company_tickers.json")
        resp.raise_for_status()
        raw = resp.content
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".json.tmp")
    tmp_path.write_bytes(raw)
    tmp_path.replace(path)


async def refresh_company_tickers_file() -> None:
    """Force-refresh the on-disk SEC ticker map regardless of its age. Run
    weekly by app.tasks.ingest_tasks.weekly_company_tickers_refresh so normal
    lookups (get_cik / get_cik_and_name) never pay the download cost inline
    on a request — they only download if that weekly job hasn't run yet
    (e.g. a fresh deploy) or the file is missing."""
    await _download_ticker_map_file()


async def _ensure_ticker_map_file() -> Path:
    if not _TICKER_MAP_PATH.exists() or \
            time.time() - _TICKER_MAP_PATH.stat().st_mtime > _TICKER_MAP_MAX_AGE_SECONDS:
        await _download_ticker_map_file()
    return _TICKER_MAP_PATH


async def _get_ticker_map() -> dict[str, dict]:
    global _ticker_map_cache, _ticker_map_cache_mtime
    path = await _ensure_ticker_map_file()
    mtime = path.stat().st_mtime
    if _ticker_map_cache is None or _ticker_map_cache_mtime != mtime:
        _ticker_map_cache = _parse_ticker_map(path.read_bytes())
        _ticker_map_cache_mtime = mtime
    return _ticker_map_cache


async def _get_ticker_entry(symbol: str) -> dict | None:
    mapping = await _get_ticker_map()
    return mapping.get(symbol.upper())


async def get_cik(symbol: str) -> str | None:
    """Ticker -> 10-digit zero-padded CIK, via the on-disk SEC ticker map."""
    entry = await _get_ticker_entry(symbol)
    return entry["cik"] if entry else None


async def get_cik_and_name(symbol: str) -> tuple[str | None, str | None]:
    """Ticker -> (CIK, registered company name), from the same cached SEC
    lookup table as get_cik(). Used by ingest/sectors.py to backfill
    symbol_metadata.name for free instead of spending a Polygon/FMP call."""
    entry = await _get_ticker_entry(symbol)
    return (entry["cik"], entry["name"]) if entry else (None, None)


def _duration_series(node: dict | None, unit_key: str = "USD") -> dict[tuple[str, str], dict]:
    """Map (end_date, 'Q'|'A') -> the entry closest to a clean 1-quarter or
    1-year span. XBRL duration facts mix quarterly and YTD-cumulative values
    under the same tag, so span length (not just fp/form) picks the right one."""
    if not node:
        return {}
    best: dict[tuple[str, str], tuple[float, dict]] = {}
    for entry in node.get("units", {}).get(unit_key, []):
        start, end = entry.get("start"), entry.get("end")
        fp, form = entry.get("fp"), entry.get("form")
        if not start or not end or form not in ("10-Q", "10-K"):
            continue
        try:
            days = (date.fromisoformat(end) - date.fromisoformat(start)).days
        except ValueError:
            continue

        if fp == "FY" and form == "10-K" and 300 <= days <= 380:
            period, ideal = "A", 365
        elif fp in ("Q1", "Q2", "Q3", "Q4") and 60 <= days <= 100:
            period, ideal = "Q", 91
        else:
            continue

        score = abs(days - ideal)
        key = (end, period)
        if key not in best or score < best[key][0]:
            best[key] = (score, entry)
    return {k: v[1] for k, v in best.items()}


def _instant_series(node: dict | None, unit_key: str = "USD") -> dict[str, float]:
    """Map end_date -> value for a point-in-time (balance sheet) fact, keeping
    the most-recently-filed value when a date is amended/refiled."""
    if not node:
        return {}
    out: dict[str, tuple[str, float]] = {}
    for entry in node.get("units", {}).get(unit_key, []):
        end, val, filed = entry.get("end"), entry.get("val"), entry.get("filed", "")
        if end is None or val is None:
            continue
        if end not in out or filed > out[end][0]:
            out[end] = (filed, val)
    return {k: v[1] for k, v in out.items()}


def _merge_tags(series, us_gaap: dict, tags: list[str], **kwargs) -> dict:
    """`series` over every tag; the earlier tag wins where a period has several."""
    merged: dict = {}
    for tag in reversed(tags):
        merged.update(series(us_gaap.get(tag), **kwargs))
    return merged


def extract_fundamentals(company_facts: dict) -> list[dict]:
    """Parse a SEC companyfacts.json payload into fundamentals rows keyed by
    (report_date, period). Returns dicts without 'symbol' — caller adds it."""
    us_gaap = company_facts.get("facts", {}).get("us-gaap", {})

    revenue = _merge_tags(_duration_series, us_gaap, _REVENUE_TAGS)
    net_income = _merge_tags(_duration_series, us_gaap, _NET_INCOME_TAGS)
    gross_profit = _merge_tags(_duration_series, us_gaap, _GROSS_PROFIT_TAGS)
    cogs = _merge_tags(_duration_series, us_gaap, _COGS_TAGS)
    op_income = _merge_tags(_duration_series, us_gaap, _OPERATING_INCOME_TAGS)
    op_cash_flow = _merge_tags(_duration_series, us_gaap, _OPERATING_CASH_FLOW_TAGS)
    capex = _merge_tags(_duration_series, us_gaap, _CAPEX_TAGS)
    eps = _merge_tags(_duration_series, us_gaap, _EPS_TAGS, unit_key="USD/shares")
    liabilities = _merge_tags(_instant_series, us_gaap, _LIABILITIES_TAGS)
    equity = _merge_tags(_instant_series, us_gaap, _EQUITY_TAGS)

    rows = []
    for key in set(revenue) | set(net_income):
        end, period = key
        try:
            report_date = date.fromisoformat(end)
        except ValueError:
            continue
        rev_entry = revenue.get(key, {})
        ni_entry = net_income.get(key, {})
        rev = rev_entry.get("val")
        ni = ni_entry.get("val")

        filed_raw = rev_entry.get("filed") or ni_entry.get("filed")
        try:
            filed_date = date.fromisoformat(filed_raw) if filed_raw else None
        except ValueError:
            filed_date = None

        gp = gross_profit.get(key, {}).get("val")
        cg = cogs.get(key, {}).get("val")
        gross_margin = None
        if rev:
            if gp is not None:
                gross_margin = round(gp / rev, 4)
            elif cg is not None:
                gross_margin = round((rev - cg) / rev, 4)

        oi = op_income.get(key, {}).get("val")
        operating_margin = round(oi / rev, 4) if rev and oi is not None else None

        ocf = op_cash_flow.get(key, {}).get("val")
        capex_val = capex.get(key, {}).get("val")
        free_cash_flow = int(ocf - capex_val) if ocf is not None and capex_val is not None else None

        liab, eq = liabilities.get(end), equity.get(end)
        debt_to_equity = round(liab / eq, 4) if liab is not None and eq else None

        rows.append({
            "report_date": report_date,
            "filed_date": filed_date,
            "period": period,
            "revenue": int(rev) if rev is not None else None,
            "net_income": int(ni) if ni is not None else None,
            "eps": eps.get(key, {}).get("val"),
            "gross_margin": gross_margin,
            "operating_margin": operating_margin,
            "debt_to_equity": debt_to_equity,
            "free_cash_flow": free_cash_flow,
        })
    return rows


async def fetch_fundamentals(symbol: str) -> list[dict]:
    """Fetch and parse SEC XBRL company facts for a symbol. Empty list if the
    symbol has no CIK on file or no filings yet (e.g. recent IPO)."""
    cik = await get_cik(symbol)
    if not cik:
        return []

    url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
    async with httpx.AsyncClient(timeout=30, headers=_SEC_HEADERS) as client:
        resp = await client.get(url)
        if resp.status_code == 404:
            return []
        resp.raise_for_status()
        data = resp.json()

    rows = extract_fundamentals(data)
    for row in rows:
        row["symbol"] = symbol.upper()
    return rows


async def ingest_fundamentals(symbol: str, session) -> int:
    """Fetch and upsert fundamentals rows for a symbol, keyed on
    (symbol, report_date, period). Returns rows written."""
    from sqlalchemy.dialects.postgresql import insert

    from app.models.market import Fundamentals

    rows = await fetch_fundamentals(symbol)
    if not rows:
        return 0

    stmt = insert(Fundamentals).values(rows)
    update_cols = ("revenue", "net_income", "eps", "gross_margin",
                    "operating_margin", "debt_to_equity", "free_cash_flow",
                    "filed_date")
    stmt = stmt.on_conflict_do_update(
        index_elements=["symbol", "report_date", "period"],
        set_={col: getattr(stmt.excluded, col) for col in update_cols},
    )
    result = await session.execute(stmt)
    await session.commit()
    return result.rowcount or 0
