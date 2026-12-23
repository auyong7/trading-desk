from datetime import date
from typing import Any

import httpx
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.universe import TickerAlias, UniverseEvent
from ingest.polygon_keys import acquire_polygon_key

# A sync that would delist more than this share of the universe is refused:
# ordinary days delist a handful, so it means a broken provider response.
MAX_REMOVED_SHARE = 0.10

# A symbol is listed if its latest listing event is 'added', so a re-listing
# after a removal counts.
_LISTED_SQL = """
    SELECT symbol FROM (
        SELECT DISTINCT ON (symbol) symbol, event_type FROM universe_events
        WHERE event_type IN ('added', 'removed') AND event_date <= :d
        ORDER BY symbol, event_date DESC, id DESC
    ) latest
    WHERE event_type = 'added'
"""


def get_tradeable_universe(as_of_date: date, session: Session) -> list[str]:
    """Symbols eligible to trade as of `as_of_date`, ordered so that callers
    slicing a capped prefix (ingestion tasks, rate-limited to ~500/run) hit
    the stalest-tracked symbols first instead of an arbitrary DB-order
    subset — otherwise widely-held symbols like AAPL can get permanently
    stuck behind whichever ~500 of 13k+ tickers the unordered scan happens
    to return first, every single run."""
    result = session.execute(text(f"""
        SELECT ue.symbol
        FROM ({_LISTED_SQL}) ue
        LEFT JOIN (
            SELECT symbol, MAX(time) AS last_seen FROM ohlcv
            WHERE timeframe = '1d' GROUP BY symbol
        ) o ON o.symbol = ue.symbol
        ORDER BY o.last_seen ASC NULLS LAST
    """), {"d": as_of_date})
    return list(result.scalars().all())


def is_tradeable_symbol(symbol: str, as_of_date: date, session: Session) -> bool:
    """Fast existence check: is `symbol` currently an active ticker per the
    nightly-synced universe? Unlike checking for OHLCV/meta rows, this never
    touches Polygon live — it answers instantly even for a symbol nothing
    has backfilled yet, which is what makes it safe to call from the search
    box on every keystroke-driven lookup."""
    latest = session.execute(text("""
        SELECT event_type FROM universe_events
        WHERE symbol = :symbol AND event_type IN ('added', 'removed') AND event_date <= :d
        ORDER BY event_date DESC, id DESC
        LIMIT 1
    """), {"symbol": symbol, "d": as_of_date}).scalar()
    return latest == "added"


def _get_stored_active_symbols(session: Session) -> set[str]:
    return set(session.execute(text(_LISTED_SQL), {"d": date.max}).scalars())


async def _fetch_polygon_active_tickers() -> set[str]:
    url = "https://api.polygon.io/v3/reference/tickers"
    symbols: set[str] = set()
    params: dict[str, Any] = {
        "market": "stocks",
        "active": "true",
        "limit": 1000,
    }
    async with httpx.AsyncClient(timeout=60) as client:
        while True:
            api_key = await acquire_polygon_key()
            resp = await client.get(url, params={**params, "apiKey": api_key})
            resp.raise_for_status()
            data = resp.json()
            for ticker in data.get("results", []):
                symbols.add(ticker["ticker"])
            next_url = data.get("next_url")
            if not next_url:
                break
            url = next_url
            params = {}
    return symbols


async def sync_universe(session: Session) -> None:
    today = date.today()
    current = await _fetch_polygon_active_tickers()
    stored = _get_stored_active_symbols(session)

    added = current - stored
    removed = stored - current

    if not current or len(removed) > MAX_REMOVED_SHARE * len(stored):
        raise ValueError(
            f"Universe sync refused: the provider returned {len(current)} symbols and "
            f"{len(removed)} of {len(stored)} listed ones are missing; nothing was changed")

    for symbol in added:
        session.add(UniverseEvent(
            event_date=today, symbol=symbol, event_type="added", processed=False
        ))

    for symbol in removed:
        session.add(UniverseEvent(
            event_date=today, symbol=symbol, event_type="removed", processed=False
        ))

    session.commit()


def record_split(symbol: str, ratio: float, event_date: date, session: Session) -> None:
    session.add(UniverseEvent(
        event_date=event_date,
        symbol=symbol,
        event_type="split",
        detail={"ratio": ratio},
        processed=False,
    ))
    session.commit()


def record_ticker_change(old_symbol: str, new_symbol: str, effective_date: date, session: Session) -> None:
    session.add(TickerAlias(
        old_symbol=old_symbol, new_symbol=new_symbol, effective=effective_date
    ))
    session.add(UniverseEvent(
        event_date=effective_date,
        symbol=old_symbol,
        event_type="ticker_change",
        detail={"new_symbol": new_symbol},
        processed=False,
    ))
    session.commit()
