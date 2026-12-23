"""/data endpoints: watchlists."""
import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text

from app.core.auth import get_current_user
from app.core.database import sync_engine
from app.schemas.data import (
    AlertCreate,
    WatchlistCreate,
    WatchlistReorder,
    WatchlistSymbolCreate,
)

router = APIRouter()
logger = logging.getLogger(__name__)


# ─── Watchlists (named symbol lists) ──────────────────────────────────────────
# Server-side so a list survives a browser data wipe or a different device —
# previously these lived only in the frontend's localStorage (tp-watchlists),
# which doesn't survive a browser/profile reset. Symbol order within a list,
# and list order, both follow insertion (row id) order.

_DEFAULT_WATCHLIST_NAME = "Default"


_DEFAULT_WATCHLIST_SYMBOLS = ["SPY", "AAPL"]


def _seed_default_watchlist(conn, user: str) -> None:
    row = conn.execute(text("""
        INSERT INTO watchlists (user_email, name) VALUES (:u, :n)
        ON CONFLICT ON CONSTRAINT uq_watchlists_user_name DO NOTHING RETURNING id
    """), {"u": user, "n": _DEFAULT_WATCHLIST_NAME}).fetchone()
    if row is None:  # a concurrent first load seeded it
        return
    conn.execute(
        text("""
            INSERT INTO watchlist_symbols (watchlist_id, symbol, sort_order)
            VALUES (:wid, :s, :o)
        """),
        [{"wid": row[0], "s": s, "o": i} for i, s in enumerate(_DEFAULT_WATCHLIST_SYMBOLS)],
    )


@router.get("/watchlists")
def get_watchlists(user: Annotated[str, Depends(get_current_user)]):
    """The caller's named watchlists and their symbols. A brand-new user (no
    lists yet) is seeded with one Default list so the UI always has
    somewhere to add to. GET /data/watchlists"""
    fetch_sql = text("""
        SELECT w.name, ws.symbol FROM watchlists w
        LEFT JOIN watchlist_symbols ws ON ws.watchlist_id = w.id
        WHERE w.user_email = :u ORDER BY w.id, ws.sort_order
    """)
    with sync_engine.begin() as conn:
        rows = conn.execute(fetch_sql, {"u": user}).fetchall()
        seeded = not rows
        if seeded:
            _seed_default_watchlist(conn, user)
            rows = conn.execute(fetch_sql, {"u": user}).fetchall()
    if seeded:
        from app.core.watchlist_priority import restore_priority_symbols_from_db
        restore_priority_symbols_from_db()

    lists: dict[str, list[str]] = {}
    for name, symbol in rows:
        lists.setdefault(name, [])
        if symbol:
            lists[name].append(symbol)
    return {"lists": lists}


@router.post("/watchlists", status_code=201)
def create_watchlist(body: WatchlistCreate,
                      user: Annotated[str, Depends(get_current_user)]):
    """Create an empty named watchlist. POST /data/watchlists {"name": "Swing"}"""
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Name required")
    with sync_engine.begin() as conn:
        exists = conn.execute(text("""
            SELECT 1 FROM watchlists WHERE user_email = :u AND name = :n
        """), {"u": user, "n": name}).fetchone()
        if exists:
            raise HTTPException(status_code=409, detail="A list with that name already exists")
        conn.execute(text("""
            INSERT INTO watchlists (user_email, name) VALUES (:u, :n)
        """), {"u": user, "n": name})
    return {"name": name, "symbols": []}


@router.delete("/watchlists/{name}")
def delete_watchlist(name: str, user: Annotated[str, Depends(get_current_user)]):
    """Delete a named watchlist and its symbols. Refuses to delete the
    caller's last remaining list. DELETE /data/watchlists/{name}"""
    with sync_engine.begin() as conn:
        exists = conn.execute(text("""
            SELECT 1 FROM watchlists WHERE user_email = :u AND name = :n
        """), {"u": user, "n": name}).fetchone()
        if exists is None:
            raise HTTPException(status_code=404, detail="Watchlist not found")
        count = conn.execute(text("""
            SELECT COUNT(*) FROM watchlists WHERE user_email = :u
        """), {"u": user}).scalar()
        if (count or 0) <= 1:
            raise HTTPException(status_code=400, detail="Can't delete your only watchlist")
        conn.execute(text("""
            DELETE FROM watchlists WHERE user_email = :u AND name = :n
        """), {"u": user, "n": name})
    from app.core.watchlist_priority import restore_priority_symbols_from_db
    restore_priority_symbols_from_db()
    return {"deleted": name}


@router.post("/watchlists/{name}/symbols", status_code=201)
def add_watchlist_symbol(name: str, body: WatchlistSymbolCreate,
                          user: Annotated[str, Depends(get_current_user)]):
    """Add a symbol to a named watchlist (no-op if already present).
    POST /data/watchlists/{name}/symbols {"symbol": "NVDA"}"""
    symbol = body.symbol.strip().upper()
    with sync_engine.begin() as conn:
        wl = conn.execute(text("""
            SELECT id FROM watchlists WHERE user_email = :u AND name = :n
        """), {"u": user, "n": name}).fetchone()
        if wl is None:
            raise HTTPException(status_code=404, detail="Watchlist not found")
        next_order = conn.execute(text("""
            SELECT COALESCE(MAX(sort_order), -1) + 1 FROM watchlist_symbols WHERE watchlist_id = :wid
        """), {"wid": wl[0]}).scalar()
        conn.execute(text("""
            INSERT INTO watchlist_symbols (watchlist_id, symbol, sort_order) VALUES (:wid, :s, :o)
            ON CONFLICT (watchlist_id, symbol) DO NOTHING
        """), {"wid": wl[0], "s": symbol, "o": next_order})
    from app.core.watchlist_priority import restore_priority_symbols_from_db
    restore_priority_symbols_from_db()
    return {"name": name, "symbol": symbol}


@router.delete("/watchlists/{name}/symbols/{symbol}")
def remove_watchlist_symbol(name: str, symbol: str,
                             user: Annotated[str, Depends(get_current_user)]):
    """Remove a symbol from a named watchlist.
    DELETE /data/watchlists/{name}/symbols/{symbol}"""
    with sync_engine.begin() as conn:
        result = conn.execute(text("""
            DELETE FROM watchlist_symbols WHERE symbol = :s AND watchlist_id = (
                SELECT id FROM watchlists WHERE user_email = :u AND name = :n
            )
        """), {"u": user, "n": name, "s": symbol.strip().upper()})
    if result.rowcount == 0:
        raise HTTPException(status_code=404, detail="Symbol not in watchlist")
    from app.core.watchlist_priority import restore_priority_symbols_from_db
    restore_priority_symbols_from_db()
    return {"name": name, "removed": symbol.strip().upper()}


@router.put("/watchlists/{name}/symbols/reorder")
def reorder_watchlist_symbols(name: str, body: WatchlistReorder,
                               user: Annotated[str, Depends(get_current_user)]):
    """Persist the caller's drag-and-drop order for a watchlist. Body must be
    a permutation of the list's current symbols.
    PUT /data/watchlists/{name}/symbols/reorder {"symbols": ["NVDA", "SPY"]}"""
    symbols = [s.strip().upper() for s in body.symbols]
    with sync_engine.begin() as conn:
        wl = conn.execute(text("""
            SELECT id FROM watchlists WHERE user_email = :u AND name = :n
        """), {"u": user, "n": name}).fetchone()
        if wl is None:
            raise HTTPException(status_code=404, detail="Watchlist not found")
        current = conn.execute(text("""
            SELECT symbol FROM watchlist_symbols WHERE watchlist_id = :wid
        """), {"wid": wl[0]}).fetchall()
        current_symbols = {row[0] for row in current}
        if set(symbols) != current_symbols or len(symbols) != len(current_symbols):
            raise HTTPException(status_code=400, detail="Symbols must match the current watchlist exactly")
        conn.execute(
            text("""
                UPDATE watchlist_symbols SET sort_order = :o
                WHERE watchlist_id = :wid AND symbol = :s
            """),
            [{"wid": wl[0], "s": s, "o": i} for i, s in enumerate(symbols)],
        )
    return {"name": name, "symbols": symbols}


# ─── Watchlist alerts (§9.1 module 2) ────────────────────────────────────────


@router.get("/alerts")
def list_alerts(user: Annotated[str, Depends(get_current_user)]):
    """The caller's alerts, active first. GET /data/alerts"""
    with sync_engine.connect() as conn:
        rows = conn.execute(text("""
            SELECT id, symbol, kind, threshold, active, triggered_at,
                   triggered_value, created_at
            FROM watch_alerts WHERE user_email = :u
            ORDER BY active DESC, id DESC
        """), {"u": user}).fetchall()
    return {"count": len(rows), "alerts": [
        {"id": r[0], "symbol": r[1], "kind": r[2], "threshold": float(r[3]),
         "active": r[4], "triggered_at": str(r[5]) if r[5] else None,
         "triggered_value": float(r[6]) if r[6] is not None else None,
         "created_at": str(r[7])}
        for r in rows
    ]}


@router.post("/alerts", status_code=201)
def create_alert(body: AlertCreate,
                 user: Annotated[str, Depends(get_current_user)]):
    """Create a one-shot price/score alert.
    POST /data/alerts {"symbol": "NVDA", "kind": "price_above", "threshold": 150}"""
    with sync_engine.begin() as conn:
        row = conn.execute(text("""
            INSERT INTO watch_alerts (user_email, symbol, kind, threshold)
            VALUES (:u, :s, :k, :t) RETURNING id
        """), {"u": user, "s": body.symbol.upper(), "k": body.kind,
               "t": body.threshold}).fetchone()
    if row is None:
        raise HTTPException(status_code=500, detail="Failed to create alert")
    return {"id": row[0], "symbol": body.symbol.upper(), "kind": body.kind,
            "threshold": body.threshold, "active": True}


@router.delete("/alerts/{alert_id}")
def delete_alert(alert_id: int,
                 user: Annotated[str, Depends(get_current_user)]):
    """Delete one of the caller's alerts. DELETE /data/alerts/{id}"""
    with sync_engine.begin() as conn:
        result = conn.execute(text("""
            DELETE FROM watch_alerts WHERE id = :id AND user_email = :u
        """), {"id": alert_id, "u": user})
    if result.rowcount == 0:
        raise HTTPException(status_code=404, detail="Alert not found")
    return {"deleted": alert_id}
