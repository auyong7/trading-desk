"""
Sector metadata ingest: company name + sector → GICS-style sector, without
ever touching the Polygon budget.

fetch_ticker_details() tries SEC EDGAR first (company_tickers.json for the
name, data.sec.gov/submissions for the SIC code, mapped through
sic_to_sector's documented GICS approximation) — free, no API key, and SEC's
~10 req/sec fair-use limit means it doesn't compete with the shared Polygon
5-calls/min budget that other on-demand backfills draw from (see
PLATFORM_STATUS.md's note on foreground fetches losing the race to scheduled
ingestion). It falls back to FMP's company-profile endpoint (sharing the
240-calls/day budget ingest/fmp_ratios.py also draws from) only for symbols
with no SEC CIK — some ADRs, ETFs, and foreign private issuers don't file
with EDGAR — never Polygon, so sector-metadata backfill can't add to Polygon
budget contention.

Rows land in symbol_metadata and are read by the RiskGate sector-
concentration check, the risk monitor rollup, journal enrichment, and the AI
symbol context.
"""
import logging
import re

import httpx
from sqlalchemy import text

from app.core.config import settings
from app.core.rate_limiter import get_daily_call_count, record_daily_api_call
from ingest.fundamentals import _SEC_HEADERS, get_cik_and_name

logger = logging.getLogger(__name__)

_FMP_BASE_URL = "https://financialmodelingprep.com/stable"
_FMP_PROVIDER = "fmp"
_FMP_DAILY_CALL_CAP = 240  # shared "fmp" daily budget with ingest/fmp_ratios.py

# FMP's `sector` field uses Morningstar-style names, not GICS — normalize the
# ones that differ so symbol_metadata.sector uses one consistent taxonomy
# regardless of which provider resolved it (RiskGate's sector-concentration
# check groups by exact string match). Unmapped/unexpected values pass
# through as-is rather than being dropped.
_FMP_SECTOR_TO_GICS = {
    "Technology": "Information Technology",
    "Healthcare": "Health Care",
    "Financial Services": "Financials",
    "Consumer Cyclical": "Consumer Discretionary",
    "Consumer Defensive": "Consumer Staples",
    "Basic Materials": "Materials",
}

SECTOR_STALE_DAYS = 30

# SIC range (inclusive) → GICS sector name. Ordered; first match wins, so
# narrow ranges must precede the broad division they carve out of.
_SIC_RANGES: list[tuple[int, int, str]] = [
    (1300, 1399, "Energy"),                 # oil & gas extraction
    (2911, 2911, "Energy"),                 # petroleum refining
    (1000, 1499, "Materials"),              # mining, quarrying
    (2800, 2833, "Materials"),              # chemicals (ex-pharma)
    (2840, 2844, "Consumer Staples"),       # soaps & cosmetics
    (2845, 2899, "Materials"),
    (3300, 3399, "Materials"),              # primary metals
    (2600, 2699, "Materials"),              # paper
    (2834, 2836, "Health Care"),            # pharma & biologicals
    (3841, 3851, "Health Care"),            # medical devices
    (8000, 8099, "Health Care"),            # health services
    (3570, 3579, "Information Technology"), # computers & office equipment
    (3600, 3699, "Information Technology"), # electronics, semiconductors
    (3812, 3829, "Information Technology"), # instruments
    (7370, 7379, "Information Technology"), # software & data processing
    (4800, 4899, "Communication Services"), # telecom & broadcasting
    (7800, 7999, "Communication Services"), # media & entertainment
    (2711, 2741, "Communication Services"), # publishing
    (4900, 4999, "Utilities"),
    (6500, 6599, "Real Estate"),
    (6798, 6798, "Real Estate"),            # REITs
    (6000, 6799, "Financials"),             # banks, insurance, brokers
    (2000, 2199, "Consumer Staples"),       # food, beverages, tobacco
    (5400, 5499, "Consumer Staples"),       # food stores
    (100, 999, "Consumer Staples"),         # agriculture
    (5000, 5999, "Consumer Discretionary"), # wholesale & retail trade
    (2200, 2599, "Consumer Discretionary"), # apparel, furniture
    (3700, 3799, "Consumer Discretionary"), # autos (3711) & transport equip
    (7000, 7099, "Consumer Discretionary"), # hotels
    (5800, 5899, "Consumer Discretionary"), # restaurants
    (1500, 1799, "Industrials"),            # construction
    (3400, 3599, "Industrials"),            # fabricated metal, machinery
    (3800, 3999, "Industrials"),            # remaining instruments/mfg
    (4000, 4799, "Industrials"),            # transportation
    (7300, 7369, "Industrials"),            # business services (ex-software)
    (2700, 3999, "Industrials"),            # remaining manufacturing
    (7000, 8999, "Industrials"),            # remaining services
]


def sic_to_sector(sic_code: str | int | None) -> str | None:
    """Map an SEC SIC code to one of the 11 GICS sector names (approximate)."""
    if sic_code in (None, ""):
        return None
    try:
        code = int(sic_code)
    except (ValueError, TypeError):
        return None
    for lo, hi, sector in _SIC_RANGES:
        if lo <= code <= hi:
            return sector
    return None


async def fetch_sec_ticker_details(symbol: str) -> dict | None:
    """Fetch name + SIC-derived sector + listing exchange from SEC EDGAR:
    company_tickers.json for the name/CIK (via
    ingest.fundamentals.get_cik_and_name, which caches that file on disk),
    then data.sec.gov/submissions for the SIC code and exchange. Free, no API
    key, no shared rate budget. Returns None if the symbol has no SEC CIK —
    some ADRs, ETFs, and foreign private issuers don't file with EDGAR — so
    the caller can fall back to FMP."""
    cik, name = await get_cik_and_name(symbol)
    if not cik:
        return None
    url = f"https://data.sec.gov/submissions/CIK{cik}.json"
    async with httpx.AsyncClient(timeout=30, headers=_SEC_HEADERS) as client:
        resp = await client.get(url)
        resp.raise_for_status()
        data = resp.json()
    sic_code = data.get("sic")
    exchanges = data.get("exchanges") or []
    return {
        "symbol": symbol,
        "name": name or data.get("name"),
        "sic_code": sic_code,
        "sector": sic_to_sector(sic_code),
        "exchange": exchanges[0] if exchanges else None,
    }


async def fetch_fmp_ticker_details(symbol: str) -> dict | None:
    """Fetch name + sector + listing exchange for a symbol from FMP's
    company-profile endpoint. Used as fetch_ticker_details()'s fallback for
    symbols SEC has no CIK for — deliberately not Polygon, so this backfill
    never adds to Polygon budget contention. Shares FMP's 240-calls/day
    budget with ingest/fmp_ratios.py (spends 1 call here). Returns None if no
    FMP key is set, that shared daily budget is exhausted, or FMP has
    nothing for the symbol — fetch_ticker_details has no further fallback in
    that case."""
    if not settings.FMP_API_KEY:
        return None
    if get_daily_call_count(_FMP_PROVIDER) >= _FMP_DAILY_CALL_CAP:
        logger.warning("Daily FMP budget exhausted, skipping ticker-details lookup for %s", symbol)
        return None

    async with httpx.AsyncClient(timeout=20) as client:
        record_daily_api_call(_FMP_PROVIDER)
        resp = await client.get(f"{_FMP_BASE_URL}/profile",
                                 params={"symbol": symbol, "apikey": settings.FMP_API_KEY})
        resp.raise_for_status()
        results = resp.json()
    if not isinstance(results, list) or not results:
        return None

    profile = results[0]
    sector = profile.get("sector")
    return {
        "symbol": symbol,
        "name": profile.get("companyName"),
        "sic_code": None,
        "sector": _FMP_SECTOR_TO_GICS.get(sector, sector),
        "exchange": profile.get("exchange"),
    }


async def fetch_ticker_details(symbol: str) -> dict:
    """Fetch name + sector for a symbol, preferring SEC EDGAR (free,
    unlimited) and falling back to FMP only when SEC has no CIK for the
    symbol or the SEC lookup itself fails. Raises if neither source has
    anything for the symbol."""
    try:
        detail = await fetch_sec_ticker_details(symbol)
        if detail is not None:
            return detail
    except Exception as exc:
        logger.warning("SEC metadata lookup failed for %s, falling back to FMP: %s", symbol, exc)

    detail = await fetch_fmp_ticker_details(symbol)
    if detail is not None:
        return detail
    raise LookupError(f"No sector-metadata source available for {symbol}")


def _to_proper_case(name: str, symbol: str | None = None) -> str:
    """SEC's company_tickers.json ships names in ALL CAPS; title-case them,
    fixing str.title()'s "O'Brien" -> "O'Brien" apostrophe-capitalization bug
    and restoring SEC's "/DE/"-style state-of-incorporation suffix (also
    seen as 3-letter variants like "/CAN/", "/NEW/", "/ADR/", "/DEL/" in
    company_tickers.json), which title() would otherwise lowercase to
    "/De/". Also restores the ticker itself (e.g. "QQQ" in "Invesco QQQ
    Trust") when it appears in the name, since title-casing would otherwise
    turn it into "Qqq"."""
    result = re.sub(r"'(\w)", lambda m: "'" + m.group(1).lower(), name.title())
    result = re.sub(r"/([A-Za-z]{2,3})/", lambda m: "/" + m.group(1).upper() + "/", result)
    if symbol:
        result = re.sub(rf"\b{re.escape(symbol)}\b", symbol, result, flags=re.IGNORECASE)
    return result


def upsert_symbol_metadata(conn, detail: dict) -> None:
    params = {k: detail.get(k) for k in ("symbol", "name", "sector", "sic_code", "exchange")}
    if params["name"]:
        params["name"] = _to_proper_case(params["name"], params["symbol"])
    conn.execute(text("""
        INSERT INTO symbol_metadata (symbol, name, sector, sic_code, exchange, updated_at)
        VALUES (:symbol, :name, :sector, :sic_code, :exchange, NOW())
        ON CONFLICT (symbol) DO UPDATE SET
            name = EXCLUDED.name,
            sector = EXCLUDED.sector,
            sic_code = EXCLUDED.sic_code,
            exchange = EXCLUDED.exchange,
            updated_at = NOW()
    """), params)


def symbols_needing_refresh(conn, limit: int = 300) -> list[str]:
    """Symbols with recent daily bars whose metadata is missing or stale."""
    rows = conn.execute(text("""
        SELECT DISTINCT o.symbol FROM ohlcv o
        LEFT JOIN symbol_metadata m ON m.symbol = o.symbol
        WHERE o.timeframe = '1d' AND o.time > NOW() - INTERVAL '10 days'
          AND (m.symbol IS NULL OR m.sector IS NULL
               OR m.updated_at < NOW() - make_interval(days => :stale))
        ORDER BY o.symbol LIMIT :lim
    """), {"stale": SECTOR_STALE_DAYS, "lim": limit}).fetchall()
    return [r[0] for r in rows]


async def refresh_sector_metadata(conn, symbols: list[str]) -> int:
    """Fetch and upsert metadata for each symbol; skip per-symbol failures."""
    updated = 0
    for symbol in symbols:
        try:
            detail = await fetch_ticker_details(symbol)
        except Exception as exc:
            logger.warning("sector refresh failed for %s: %s", symbol, exc)
            continue
        upsert_symbol_metadata(conn, detail)
        updated += 1
    return updated


def get_sectors(conn, symbols: list[str]) -> dict[str, str]:
    """{symbol: sector} for the given symbols where a sector is known."""
    if not symbols:
        return {}
    rows = conn.execute(text("""
        SELECT symbol, sector FROM symbol_metadata
        WHERE symbol = ANY(:syms) AND sector IS NOT NULL
    """), {"syms": list(symbols)}).fetchall()
    return {r[0]: r[1] for r in rows}


def get_names(conn, symbols: list[str]) -> dict[str, str]:
    """{symbol: company name} for the given symbols where a name is already
    known — unlike GET /data/meta/{symbol}, never triggers a backfill, so
    it's safe for callers checking dozens of symbols at once (e.g. the
    Reddit Hot Picks heatmap), many of which aren't even real tickers."""
    if not symbols:
        return {}
    rows = conn.execute(text("""
        SELECT symbol, name FROM symbol_metadata
        WHERE symbol = ANY(:syms) AND name IS NOT NULL
    """), {"syms": list(symbols)}).fetchall()
    return {r[0]: r[1] for r in rows}
