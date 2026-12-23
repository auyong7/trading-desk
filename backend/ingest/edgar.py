import csv
import io
import xml.etree.ElementTree as ET
from datetime import date, timedelta

import httpx

from ingest.alpha_vantage_keys import get_alpha_vantage_key


async def _call_earnings_api(days_ahead: int) -> list[dict]:
    """Alpha Vantage EARNINGS_CALENDAR — free tier returns CSV regardless of datatype param."""
    api_key = get_alpha_vantage_key()
    if not api_key:
        raise RuntimeError("No Alpha Vantage API key available (unset, or daily budget exhausted on all configured keys)")
    horizon_map = {30: "3month", 60: "6month", 90: "12month"}
    horizon = next((v for k, v in horizon_map.items() if days_ahead <= k), "12month")
    url = "https://www.alphavantage.co/query"
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.get(url, params={
            "function": "EARNINGS_CALENDAR",
            "horizon": horizon,
            "datatype": "csv",
            "apikey": api_key,
        })
        resp.raise_for_status()
    return list(csv.DictReader(io.StringIO(resp.text)))


async def _call_form4_api(symbol: str, days_back: int = 90) -> list[dict]:
    """EDGAR full-text search for Form 4 filings for a given ticker."""
    start = (date.today() - timedelta(days=days_back)).isoformat()
    end = date.today().isoformat()
    url = "https://efts.sec.gov/LATEST/search-index"
    async with httpx.AsyncClient(
        timeout=30,
        headers={"User-Agent": "personal-trading-platform contact@example.com"},
    ) as client:
        resp = await client.get(url, params={
            "q": f'"{symbol}"',
            "dateRange": "custom",
            "startdt": start,
            "enddt": end,
            "forms": "4",
        })
        resp.raise_for_status()
        data = resp.json()

    from ingest.fundamentals import get_cik
    issuer_cik = await get_cik(symbol)
    return _parse_form4_hits(data, symbol, issuer_cik)


def _parse_form4_hits(data: dict, symbol: str, issuer_cik: str | None) -> list[dict]:
    """Parse EFTS search hits. shares/price/transaction_type are None here —
    they require fetching and parsing the individual Form 4 XML filing,
    done by enrich_form4_transactions() using the xml_url built below.

    EFTS's `_id` is "{accession}:{filename}", not a bare accession number,
    and `_source` has no "period_of_report" field (it's "period_ending").
    The issuer CIK (not the filer/agent CIK embedded in the accession
    number) is required to build a working sec.gov archive URL."""
    cik_int = str(int(issuer_cik)) if issuer_cik else None
    results = []
    for hit in data.get("hits", {}).get("hits", []):
        src = hit.get("_source", {})
        raw_id = hit.get("_id", "")
        accession, _, xml_name = raw_id.partition(":")
        accession = src.get("adsh") or accession
        accession_clean = accession.replace("-", "")

        filing_url = (
            f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{accession_clean}/{accession}-index.htm"
            if cik_int and accession else ""
        )
        xml_url = (
            f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{accession_clean}/{xml_name}"
            if cik_int and xml_name else None
        )
        results.append({
            "symbol": symbol,
            "insider_name": src.get("display_names", ["Unknown"])[0] if src.get("display_names") else "Unknown",
            "transaction_date": src.get("period_ending", ""),
            "shares": None,
            "price": None,
            "transaction_type": None,
            "accession_id": accession,
            "filing_url": filing_url,
            "xml_url": xml_url,
        })
    return results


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


async def fetch_form4_transactions(symbol: str, days_back: int = 30,
                                    enrich: bool = False) -> list[dict]:
    """Form 4 filings for a symbol; enrich=True fetches each filing's XML to
    fill shares / price / transaction_type (one SEC request per filing)."""
    raw = await _call_form4_api(symbol, days_back=days_back)
    return await enrich_form4_transactions(raw) if enrich else raw


# Form 4 transaction codes → insider signal. Only trades the insider chose to
# make on the open market count: P = purchase (bullish), S = sale (bearish).
# Grants (A), returns to the issuer (D) and tax withholding (F) are noise.
_INSIDER_BULLISH_CODES = {"P"}
_INSIDER_BEARISH_CODES = {"S"}


async def ingest_insider_sentiment(symbol: str, session, days_back: int = 30,
                                   max_filings: int = 10) -> int:
    """
    Persist enriched Form 4 transactions as Sentiment rows (source='insider',
    §5.3 insider component): buys score 1.0, sells 0.0, volume = share count.
    Returns rows inserted.
    """
    from datetime import datetime, timezone
    from decimal import Decimal

    from sqlalchemy.dialects.postgresql import insert

    from app.models.market import Sentiment

    transactions = await fetch_form4_transactions(symbol, days_back=days_back,
                                                  enrich=True)
    rows = []
    for txn in transactions[:max_filings]:
        code = (txn.get("transaction_type") or "").upper()
        if code in _INSIDER_BULLISH_CODES:
            score = 1.0
        elif code in _INSIDER_BEARISH_CODES:
            score = 0.0
        else:
            continue
        try:
            ts = datetime.fromisoformat(txn["transaction_date"]).replace(
                tzinfo=timezone.utc)
        except (ValueError, TypeError, KeyError):
            ts = datetime.now(timezone.utc)
        rows.append({
            "time": ts,
            "symbol": symbol,
            "source": "insider",
            "score": Decimal(str(score)),
            "volume": int(txn["shares"]) if txn.get("shares") else None,
            "raw_text": f"{txn.get('insider_name', 'Unknown')} {code} "
                        f"{txn.get('shares') or '?'} @ {txn.get('price') or '?'}",
            "source_url": txn.get("filing_url") or None,
        })
    if not rows:
        return 0

    stmt = insert(Sentiment).values(rows).on_conflict_do_nothing(
        index_elements=["time", "symbol", "source"])
    result = await session.execute(stmt)
    await session.commit()
    return result.rowcount or 0


def _find_text(el, path):
    """Find element by path, ignoring XML namespace prefixes."""
    parts = path.split("/")
    current = el
    for part in parts:
        found = None
        for child in current:
            local = child.tag.split("}")[-1] if "}" in child.tag else child.tag
            if local == part:
                found = child
                break
        if found is None:
            return None
        current = found
    return current


def _iter_local(root, local_name):
    for el in root.iter():
        tag = el.tag.split("}")[-1] if "}" in el.tag else el.tag
        if tag == local_name:
            yield el


def parse_form4_xml(xml_text: str) -> dict:
    """
    Extract transaction details from a Form 4 XML document.
    Returns the first open-market purchase or sale (code P or S), else the
    first nonDerivativeTransaction, or all-None if absent.
    """
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return {"shares": None, "price": None, "transaction_type": None}

    first = None
    for ndtx in _iter_local(root, "nonDerivativeTransaction"):
        amounts = _find_text(ndtx, "transactionAmounts")
        if amounts is None:
            continue
        shares_el = _find_text(amounts, "transactionShares/value")
        price_el = _find_text(amounts, "transactionPricePerShare/value")
        coding_el = _find_text(ndtx, "transactionCoding/transactionCode")
        code_el = _find_text(amounts, "transactionAcquiredDisposedCode/value")

        shares = float(shares_el.text) if shares_el is not None and shares_el.text else None
        price = float(price_el.text) if price_el is not None and price_el.text else None
        txn_type = (
            coding_el.text if coding_el is not None and coding_el.text
            else (code_el.text if code_el is not None else None)
        )
        found = {"shares": shares, "price": price, "transaction_type": txn_type}
        if txn_type in _INSIDER_BULLISH_CODES | _INSIDER_BEARISH_CODES:
            return found
        first = first or found

    return first or {"shares": None, "price": None, "transaction_type": None}


async def enrich_form4_transactions(transactions: list[dict]) -> list[dict]:
    """
    For each transaction with an xml_url (built in _parse_form4_hits from the
    issuer CIK + EFTS's embedded filename), fetch the SEC archive XML and
    fill in shares, price, and transaction_type.
    Transactions without xml_url or where the fetch fails are returned unchanged.
    """
    enriched = []
    async with httpx.AsyncClient(
        timeout=15,
        headers={"User-Agent": "personal-trading-platform contact@example.com"},
    ) as client:
        for txn in transactions:
            xml_url = txn.get("xml_url")
            if not xml_url:
                enriched.append(txn)
                continue
            try:
                xml_resp = await client.get(xml_url)
                if xml_resp.status_code != 200:
                    enriched.append(txn)
                    continue
                details = parse_form4_xml(xml_resp.text)
                enriched.append({**txn, **details})
            except Exception:
                enriched.append(txn)

    return enriched
