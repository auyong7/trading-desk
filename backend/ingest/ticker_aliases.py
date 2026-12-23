"""
Resolves a symbol whose ticker was renamed (e.g. Everest Re Group's RE -> EG
in 2023) to whatever Polygon currently calls it, so an on-demand backfill
for a symbol that's actually a live company under a new name doesn't
silently fetch zero bars/articles forever (confirmed live: RE, 2026-09-18 —
Polygon's own reference endpoint 404s on the retired ticker with no way to
ask "what did this become").

Only consulted when a Polygon fetch for `symbol` has already come back
empty (see ingest/polygon_rest.py's backfill_symbol and
ingest/news_sentiment.py's ingest_news_sentiment) — a symbol that's simply
not backfilled yet but still Polygon-covered never reaches this module, so
it adds no API load to the common on-demand case.

Discovery has no reverse lookup (Polygon's reference endpoints only resolve
a ticker as of a date it was actually in use — an old, retired ticker just
404s), so this works backward via CIK instead:
  1. Probe the old ticker at a handful of past dates until one resolves
     (any date before its rename works) -> CIK.
  2. Look up the current active ticker for that CIK.
  3. Pull the current ticker's full rename history and cache every prior
     name -> current ticker mapping in ticker_aliases, so future symbols in
     the same chain (and repeat lookups of this one) never re-probe.
"""
from datetime import date, timedelta

import httpx
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from ingest.polygon_keys import acquire_polygon_key

_MAX_ALIAS_HOPS = 5  # guard against a corrupt/cyclic chain in the table

# How far back to probe for the CIK behind a now-unrecognized ticker. A few
# fixed points spanning realistic company history rather than a binary
# search — we only need *a* date before the rename, not the exact one (the
# real rename date comes for free from the ticker-events history once we
# know the current ticker).
_PROBE_YEARS_AGO = (1, 3, 8, 20)


async def _lookup_cached_alias(symbol: str, session: AsyncSession) -> str | None:
    row = (await session.execute(text("""
        SELECT new_symbol FROM ticker_aliases
        WHERE old_symbol = :s ORDER BY effective DESC LIMIT 1
    """), {"s": symbol})).first()
    return row[0] if row else None


async def _find_cik(symbol: str) -> str | None:
    async with httpx.AsyncClient(timeout=15) as client:
        for years in _PROBE_YEARS_AGO:
            # Acquire a fresh slot per probe, not once for the whole loop —
            # each iteration is a real Polygon call and must be budgeted
            # individually, or back-to-back probes trip Polygon's own
            # rate limit (confirmed live: reusing one key across all 4
            # probes got 429s on probes 2-4 since our internal Redis
            # counter only recorded the first).
            api_key = await acquire_polygon_key()
            probe_date = date.today() - timedelta(days=365 * years)
            resp = await client.get(
                f"https://api.polygon.io/v3/reference/tickers/{symbol}",
                params={"apiKey": api_key, "date": probe_date.isoformat()},
            )
            if resp.status_code == 200:
                return resp.json().get("results", {}).get("cik")
    return None


async def _find_current_ticker(cik: str) -> str | None:
    api_key = await acquire_polygon_key()
    async with httpx.AsyncClient(timeout=15) as client:
        resp = await client.get(
            "https://api.polygon.io/v3/reference/tickers",
            params={"cik": cik, "active": "true", "apiKey": api_key},
        )
    resp.raise_for_status()
    results = resp.json().get("results", [])
    return results[0]["ticker"] if results else None


async def _fetch_rename_history(current_ticker: str) -> list[tuple[str, str]]:
    """[(old_ticker, effective_date), ...] for every prior name
    `current_ticker` has had, oldest first — empty if it's never been
    renamed. `effective_date` is when that old name stopped being current
    (i.e. the date of the change that superseded it)."""
    api_key = await acquire_polygon_key()
    async with httpx.AsyncClient(timeout=15) as client:
        resp = await client.get(
            f"https://api.polygon.io/vX/reference/tickers/{current_ticker}/events",
            params={"types": "ticker_change", "apiKey": api_key},
        )
    if resp.status_code == 404:
        return []
    resp.raise_for_status()
    events = resp.json().get("results", {}).get("events", [])
    # Polygon lists newest-first, each entry naming the ticker that took
    # effect on that date. Sort oldest-first and pair every name (except
    # the newest, which is `current_ticker` itself) with the date the next
    # entry replaced it.
    changes = sorted(
        ((e["ticker_change"]["ticker"], e["date"]) for e in events if e.get("type") == "ticker_change"),
        key=lambda c: c[1],
    )
    return [(old, changes[i + 1][1]) for i, (old, _) in enumerate(changes[:-1])]


async def _persist_aliases(history: list[tuple[str, str]], current_ticker: str, session: AsyncSession) -> None:
    if not history:
        return
    from app.models.universe import TickerAlias

    rows = [
        {"old_symbol": old, "effective": date.fromisoformat(eff), "new_symbol": current_ticker}
        for old, eff in history
    ]
    stmt = insert(TickerAlias).values(rows).on_conflict_do_nothing(
        index_elements=["old_symbol", "effective"])
    await session.execute(stmt)
    await session.commit()


async def resolve_renamed_ticker(symbol: str, session: AsyncSession) -> str | None:
    """Best-effort: if `symbol` has a cached or newly-discoverable rename,
    return the ticker Polygon currently recognizes for it; otherwise None
    (covers both "genuinely never existed" and "lookup failed" — either
    way the caller just keeps treating `symbol` as uncovered). Never
    raises."""
    current = symbol
    for _ in range(_MAX_ALIAS_HOPS):
        cached = await _lookup_cached_alias(current, session)
        if cached is None or cached == current:
            break
        current = cached
    if current != symbol:
        return current

    try:
        cik = await _find_cik(symbol)
        if cik is None:
            return None
        resolved = await _find_current_ticker(cik)
        if resolved is None or resolved == symbol:
            return None
        history = await _fetch_rename_history(resolved)
        await _persist_aliases(history, resolved, session)
        return resolved
    except Exception:
        return None
