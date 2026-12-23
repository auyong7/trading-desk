"""
Auto-journal builder (master plan §11.1): turns the Phase 5 orders audit
trail into closed round-trip trades via FIFO pairing, enriched at journaling
time with the composite score, market regime, and dollar-volume cap tier.

Sync is idempotent: the trades table carries a unique
(entry_order_id, exit_order_id, quantity) index over active rows, and pairs
already journaled at the same prices are skipped.
"""
import logging
from dataclasses import dataclass, replace
from datetime import date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import text

from analysis.regime import get_cached_regime
from app.core.redis_client import redis_client
from backtest.slippage import liquidity_tier

logger = logging.getLogger(__name__)

ANNUALIZED_CAP_PCT = 10_000.0  # cap the annualization blow-up on same-day trades
PRICE_TOLERANCE = 0.0001       # trades keep 4 decimals; a split-adjusted price can have more
_ET = ZoneInfo("America/New_York")

# {symbol: [(execution_date, ratio), ...]} — ratio = split_to / split_from
Splits = dict[str, list[tuple[date, float]]]


@dataclass
class Fill:
    order_id: str
    symbol: str
    side: str            # buy / sell
    quantity: float
    price: float
    filled_at: datetime
    strategy: str | None
    paper: bool
    entry_score: float | None = None  # stamped by the executor at submission
    setup_id: str | None = None       # AI setup provenance, stamped by the executor


@dataclass
class RoundTrip:
    symbol: str
    quantity: float
    entry: Fill
    exit: Fill
    side: str = "long"   # long = buy→sell, short = sell→buy-to-cover


def _et_date(ts: datetime) -> date:
    return ts.astimezone(_ET).date() if ts.tzinfo else ts.date()


def pair_orders(fills: list[Fill], splits: Splits | None = None) -> list[RoundTrip]:
    """
    FIFO-match opposite-side fills per symbol, paper and live separately. Partial closes split the open
    lot; a closing fill larger than one lot consumes multiple lots (one
    round-trip per consumed lot slice). A fill with no opposite lot open
    opens a new lot: a buy opens a long, a sell opens a short (INTC
    2026-09-09 sell→buy-to-cover). Unclosed lots stay open (no trade).

    Open lots are restated (qty x ratio, price / ratio) when a stock split's
    execution date is reached, so a pre-split buy pairs correctly against a
    post-split sell (SNDK 8:1, 2026-11-20).
    """
    trips: list[RoundTrip] = []
    by_book: dict[tuple[str, bool], list[Fill]] = {}
    for fill in sorted(fills, key=lambda f: f.filled_at):
        by_book.setdefault((fill.symbol, fill.paper), []).append(fill)

    for (symbol, _), symbol_fills in by_book.items():
        open_lots: list[list] = []  # [remaining_qty, Fill]; all share one side
        pending_splits = sorted((splits or {}).get(symbol, []))
        for fill in symbol_fills:
            fill_day = _et_date(fill.filled_at)
            while pending_splits and pending_splits[0][0] <= fill_day:
                _, ratio = pending_splits.pop(0)
                open_lots = [[qty * ratio, replace(lot, quantity=lot.quantity * ratio,
                                                   price=lot.price / ratio)]
                             for qty, lot in open_lots]
            remaining = fill.quantity
            while remaining > 1e-9 and open_lots and open_lots[0][1].side != fill.side:
                lot_qty, lot = open_lots[0]
                matched = min(lot_qty, remaining)
                trips.append(RoundTrip(symbol=symbol, quantity=matched, entry=lot, exit=fill,
                                       side="long" if lot.side == "buy" else "short"))
                remaining -= matched
                if lot_qty - matched <= 1e-9:
                    open_lots.pop(0)
                else:
                    open_lots[0][0] = lot_qty - matched
            if remaining > 1e-9:
                open_lots.append([remaining, fill])
    return trips


def annualized_pnl_pct(pnl_pct: float, holding_days: int) -> float:
    """Annualize a per-trade return; capped so same-day moonshots stay sane."""
    days = max(holding_days, 1)
    growth = 1 + pnl_pct / 100
    if growth <= 0:
        return -100.0
    annualized = (growth ** (365 / days) - 1) * 100
    return round(max(min(annualized, ANNUALIZED_CAP_PCT), -100.0), 4)


def _cap_tier(conn, symbol: str) -> str | None:
    row = conn.execute(text("""
        SELECT AVG(close * volume) FROM ohlcv
        WHERE symbol = :sym AND timeframe = '1d'
          AND time > NOW() - INTERVAL '20 days'
    """), {"sym": symbol}).fetchone()
    if not row or row[0] is None:
        return None
    return liquidity_tier(float(row[0]))


def _entry_score(symbol: str) -> float | None:
    raw = redis_client.get(f"score:{symbol}")
    try:
        return round(float(raw), 2) if raw is not None else None
    except (ValueError, TypeError):
        return None


def load_fills(conn) -> list[Fill]:
    """Fills of orders that can't fill any further, including the partial fill
    of one that was canceled or expired."""
    rows = conn.execute(text("""
        SELECT broker_order_id, symbol, side, filled_qty, filled_avg_price,
               COALESCE(filled_at, updated_at), strategy, paper, entry_score, setup_id
        FROM orders
        WHERE filled_qty > 0 AND filled_avg_price IS NOT NULL
          AND (status IN ('filled', 'canceled', 'expired', 'rejected')
               -- GTC orders resume the next session
               OR (status = 'done_for_day'
                   AND COALESCE(order_class, '') NOT IN ('bracket', 'oco')))
        ORDER BY COALESCE(filled_at, updated_at) ASC
    """)).fetchall()
    return [
        Fill(order_id=r[0], symbol=r[1], side=r[2], quantity=float(r[3]),
             price=float(r[4]), filled_at=r[5], strategy=r[6], paper=bool(r[7]),
             entry_score=float(r[8]) if r[8] is not None else None,
             setup_id=r[9])
        for r in rows
    ]


def load_splits(conn) -> Splits:
    splits: Splits = {}
    for symbol, exec_date, split_from, split_to in conn.execute(text(
            "SELECT symbol, execution_date, split_from, split_to FROM stock_splits")).fetchall():
        splits.setdefault(symbol, []).append((exec_date, float(split_to) / float(split_from)))
    return splits


def has_unjournaled_sells(conn) -> bool:
    """Whether a sell from the last day has filled but closes no journal trade yet."""
    return bool(conn.execute(text("""
        SELECT EXISTS (
            SELECT 1 FROM orders o
            WHERE o.side = 'sell' AND o.filled_qty > 0 AND o.filled_avg_price IS NOT NULL
              AND o.status IN ('filled', 'canceled', 'expired', 'rejected')
              AND COALESCE(o.filled_at, o.updated_at) > NOW() - INTERVAL '1 day'
              AND NOT EXISTS (SELECT 1 FROM trades t
                              WHERE t.exit_order_id = o.broker_order_id
                                AND t.superseded_at IS NULL))
    """)).scalar())


def _trip_key(trip: RoundTrip) -> tuple[str, str, float]:
    return trip.entry.order_id, trip.exit.order_id, round(trip.quantity, 4)


def sync_trades(conn) -> int:
    """
    Pair all filled orders into round-trips and insert journal rows that don't
    exist yet. Returns the number of trades created. `conn` is a SQLAlchemy
    connection inside a transaction (caller commits).

    A fill or split that arrives late can change which fills pair, or only the
    price of a pair. Rows that no longer match are marked superseded and the
    right ones are added (or brought back); nothing is deleted. Rows whose
    orders aren't in the audit trail are left alone.
    """
    # one sync at a time: the automatic one can overlap a click on "Sync now"
    conn.execute(text("SELECT pg_advisory_xact_lock(hashtext('journal_sync'))"))
    fills = load_fills(conn)
    trips = pair_orders(fills, load_splits(conn))
    prices = {_trip_key(t): (t.entry.price, t.exit.price) for t in trips}
    order_ids = {f.order_id for f in fills}

    existing = set()   # pairs already journaled correctly
    stale, restored = [], []
    for trade_id, entry_id, exit_id, qty, superseded_at, entry_price, exit_price in conn.execute(text(
            "SELECT id, entry_order_id, exit_order_id, quantity, superseded_at, "
            "entry_price, exit_price "
            "FROM trades ORDER BY superseded_at DESC NULLS FIRST")).fetchall():  # active rows first
        key = (entry_id, exit_id, float(qty))
        if key in prices and all(abs(float(have) - want) <= PRICE_TOLERANCE for have, want
                                 in zip((entry_price, exit_price), prices[key])):
            if superseded_at is not None and key not in existing:
                restored.append(trade_id)
            existing.add(key)
        elif superseded_at is None and entry_id in order_ids and exit_id in order_ids:
            stale.append(trade_id)
    if stale:
        conn.execute(text("UPDATE trades SET superseded_at = NOW() WHERE id = ANY(:ids)"),
                     {"ids": stale})
        logger.warning("Journal: %d trade(s) superseded by a changed pairing: %s",
                       len(stale), stale)
    if restored:
        conn.execute(text("UPDATE trades SET superseded_at = NULL WHERE id = ANY(:ids)"),
                     {"ids": restored})
    if not trips:
        return 0

    from ingest.sectors import get_sectors
    regime = get_cached_regime(redis_client)
    tier_cache: dict[str, str | None] = {}
    sector_map = get_sectors(conn, sorted({t.symbol for t in trips}))
    created = len(restored)
    for trip in trips:
        if _trip_key(trip) in existing:
            continue
        if trip.symbol not in tier_cache:
            tier_cache[trip.symbol] = _cap_tier(conn, trip.symbol)

        cost = trip.quantity * trip.entry.price
        proceeds = trip.quantity * trip.exit.price
        pnl = proceeds - cost if trip.side == "long" else cost - proceeds
        pnl_pct = round(pnl / cost * 100, 4) if cost else 0.0
        holding_days = max((trip.exit.filled_at - trip.entry.filled_at).days, 0)

        conn.execute(text("""
            INSERT INTO trades (symbol, strategy, side, quantity,
                entry_date, entry_price, entry_order_id,
                exit_date, exit_price, exit_order_id,
                commission, realized_pnl, pnl_pct, annualized_pnl_pct,
                holding_days, exit_reason, entry_score, setup_id, market_regime,
                cap_tier, sector, paper)
            VALUES (:symbol, :strategy, :side, :qty,
                :entry_date, :entry_price, :entry_oid,
                :exit_date, :exit_price, :exit_oid,
                0, :pnl, :pnl_pct, :ann,
                :days, NULL, :score, :setup_id, :regime, :tier, :sector, :paper)
        """), {
            "symbol": trip.symbol,
            "side": trip.side,
            "strategy": trip.entry.strategy,
            "qty": round(trip.quantity, 4),
            "entry_date": trip.entry.filled_at,
            "entry_price": trip.entry.price,
            "entry_oid": trip.entry.order_id,
            "exit_date": trip.exit.filled_at,
            "exit_price": trip.exit.price,
            "exit_oid": trip.exit.order_id,
            "pnl": round(pnl, 4),
            "pnl_pct": pnl_pct,
            "ann": annualized_pnl_pct(pnl_pct, holding_days),
            "days": holding_days,
            # prefer the score stamped on the order at submission; fall back to
            # the journaling-time cache for orders placed before the stamping
            "score": (trip.entry.entry_score if trip.entry.entry_score is not None
                      else _entry_score(trip.symbol)),
            "setup_id": trip.entry.setup_id,
            "regime": regime,
            "tier": tier_cache[trip.symbol],
            "sector": sector_map.get(trip.symbol),
            "paper": trip.entry.paper,
        })
        created += 1
    return created
