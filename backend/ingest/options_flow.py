"""
Unusual options activity detector.

Fetches Polygon options trades and flags sweeps where:
  - Trade volume >= 10x open interest threshold, OR
  - Single trade size >= 500 contracts

Stores detected sweeps as Sentiment rows with source='options_flow'.
Score: 1.0 = large call sweep (bullish), 0.0 = large put sweep (bearish), 0.5 = neutral.
"""
from datetime import date, datetime, timezone
from decimal import Decimal

import httpx
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from app.models.market import Sentiment
from ingest.polygon_keys import acquire_polygon_key

_SWEEP_MIN_SIZE = 500        # contracts per single trade
_OI_MULTIPLIER = 10          # volume must be >= 10x OI to flag


def _is_transient_error(exc: BaseException) -> bool:
    """403 means the Polygon plan lacks options-trades entitlement (permanent,
    not worth retrying); other errors (429, 5xx, network) are worth a retry."""
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code != 403
    return True


@retry(retry=retry_if_exception(_is_transient_error), stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=10))
async def fetch_options_trades(
    symbol: str,
    trade_date: date | None = None,
) -> list[dict]:
    """
    Fetch options trades from Polygon /v3/trades/options for the underlying symbol.
    Returns raw trade dicts with keys: timestamp, contract_type, size, open_interest.
    """
    api_key = await acquire_polygon_key()
    params: dict = {
        "underlying_asset": symbol,
        "limit": 250,
    }
    if trade_date:
        params["timestamp.gte"] = f"{trade_date.isoformat()}T00:00:00Z"
        params["timestamp.lte"] = f"{trade_date.isoformat()}T23:59:59Z"

    url = "https://api.polygon.io/v3/trades/options"
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.get(url, params=params, headers={"Authorization": f"Bearer {api_key}"})
        if resp.status_code == 404:
            return []
        resp.raise_for_status()
        data = resp.json()
    return data.get("results", [])


def detect_sweeps(trades: list[dict]) -> list[dict]:
    """
    Filter trades list to unusual sweeps only.
    Returns list of {timestamp, contract_type, size, open_interest, score}.
    """
    sweeps = []
    for trade in trades:
        size = trade.get("size", 0) or 0
        oi = trade.get("open_interest") or 0
        ct = (trade.get("details", {}) or {}).get("contract_type", "").upper()

        is_large = size >= _SWEEP_MIN_SIZE
        is_oi_sweep = oi > 0 and size >= oi * _OI_MULTIPLIER

        if not (is_large or is_oi_sweep):
            continue

        score = 1.0 if ct == "CALL" else 0.0 if ct == "PUT" else 0.5
        sweeps.append({
            "timestamp": trade.get("sip_timestamp") or trade.get("participant_timestamp"),
            "contract_type": ct,
            "size": size,
            "open_interest": oi,
            "score": score,
        })
    return sweeps


async def ingest_options_flow(
    symbol: str,
    session: AsyncSession,
    trade_date: date | None = None,
) -> int:
    """
    Detect unusual options sweeps for a symbol and persist as Sentiment rows.
    Returns count inserted.
    """
    trades = await fetch_options_trades(symbol, trade_date=trade_date)
    sweeps = detect_sweeps(trades)
    if not sweeps:
        return 0

    rows = []
    for sweep in sweeps:
        ts_raw = sweep["timestamp"]
        if ts_raw:
            try:
                ts = datetime.fromtimestamp(ts_raw / 1e9, tz=timezone.utc)
            except (TypeError, OSError, OverflowError):
                ts = datetime.now(timezone.utc)
        else:
            ts = datetime.now(timezone.utc)

        rows.append({
            "time": ts,
            "symbol": symbol,
            "source": "options_flow",
            "score": Decimal(str(sweep["score"])),
            "volume": sweep["size"],
            "raw_text": f"{sweep['contract_type']} sweep {sweep['size']} contracts",
        })

    stmt = insert(Sentiment).values(rows).on_conflict_do_nothing(
        index_elements=["time", "symbol", "source"]
    )
    result = await session.execute(stmt)
    await session.commit()
    return result.rowcount or 0
