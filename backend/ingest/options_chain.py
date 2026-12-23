"""
Options chain snapshot ingest: Polygon /v3/snapshot/options/{symbol} → options_chain table.

Fetches all contracts for an underlying symbol, normalises greeks and bid/ask,
and upserts into options_chain keyed on (time, underlying, expiration, strike, call_put).
"""
from datetime import date, datetime, timezone
from decimal import Decimal

import httpx
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.market import OptionsChain
from ingest.polygon_keys import acquire_polygon_key


async def _fetch_snapshot_page(symbol: str, client: httpx.AsyncClient, cursor: str | None = None) -> dict:
    api_key = await acquire_polygon_key()
    params: dict = {"limit": 250}
    if cursor:
        params["cursor"] = cursor
    url = f"https://api.polygon.io/v3/snapshot/options/{symbol}"
    resp = await client.get(url, params=params, headers={"Authorization": f"Bearer {api_key}"})
    if resp.status_code == 404:
        return {}
    resp.raise_for_status()
    return resp.json()


async def fetch_options_snapshot(symbol: str) -> list[dict]:
    """
    Fetch all options contracts for an underlying symbol via paginated Polygon snapshot.
    Returns raw result dicts from Polygon.
    """
    results = []
    cursor = None
    async with httpx.AsyncClient(timeout=30) as client:
        while True:
            data = await _fetch_snapshot_page(symbol, client, cursor)
            results.extend(data.get("results", []))
            cursor = data.get("next_url", "")
            # next_url contains the cursor param; extract it
            if not cursor or "cursor=" not in cursor:
                break
            cursor = cursor.split("cursor=")[-1].split("&")[0]
            if len(results) >= 2000:
                break
    return results


def _parse_contract(underlying: str, contract: dict, snapshot_time: datetime) -> dict | None:
    """Parse a single Polygon options contract snapshot dict into an OptionsChain row."""
    details = contract.get("details", {}) or {}
    greeks = contract.get("greeks", {}) or {}
    day = contract.get("day", {}) or {}
    quote = contract.get("last_quote", {}) or {}

    expiration_str = details.get("expiration_date", "")
    strike = details.get("strike_price")
    call_put = details.get("contract_type", "").upper()[:1]  # "C" or "P"

    if not expiration_str or strike is None or call_put not in ("C", "P"):
        return None

    try:
        expiration = date.fromisoformat(expiration_str)
    except ValueError:
        return None

    def _dec(v) -> Decimal | None:
        try:
            return Decimal(str(round(float(v), 6))) if v is not None else None
        except (ValueError, TypeError):
            return None

    return {
        "time": snapshot_time,
        "underlying": underlying,
        "expiration": expiration,
        "strike": Decimal(str(round(float(strike), 4))),
        "call_put": call_put,
        "bid": _dec(quote.get("bid") or day.get("open")),
        "ask": _dec(quote.get("ask") or day.get("close")),
        "last": _dec(day.get("close")),
        "volume": int(day["volume"]) if day.get("volume") else None,
        "open_interest": int(contract["open_interest"]) if contract.get("open_interest") else None,
        "implied_vol": _dec(contract.get("implied_volatility")),
        "delta": _dec(greeks.get("delta")),
        "gamma": _dec(greeks.get("gamma")),
        "theta": _dec(greeks.get("theta")),
        "vega": _dec(greeks.get("vega")),
    }


async def ingest_options_chain(
    symbol: str,
    session: AsyncSession,
) -> int:
    """
    Fetch options snapshot for symbol and upsert into options_chain table.
    Returns count of rows inserted.
    """
    snapshot_time = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    contracts = await fetch_options_snapshot(symbol)
    if not contracts:
        return 0

    rows = [_parse_contract(symbol, c, snapshot_time) for c in contracts]
    rows = [r for r in rows if r is not None]
    if not rows:
        return 0

    stmt = insert(OptionsChain).values(rows).on_conflict_do_nothing(
        index_elements=["time", "underlying", "expiration", "strike", "call_put"]
    )
    result = await session.execute(stmt)
    await session.commit()
    return result.rowcount or 0
