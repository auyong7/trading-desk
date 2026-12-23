"""
Startup order reconciliation (trading-audit 2026-09-05): broker.list_open_orders()
is the source of truth for what's actually working at the broker. An order can
reach the broker but never make it into the local `orders` table (e.g. a crash
between broker.submit_bracket() succeeding and _complete_submission() running — see
executor.py's CRITICAL alert for that exact window) — on every boot we diff the
broker's open orders against the local table and backfill any orphan, so a
restart can never silently lose track of a live order.
"""
import logging

from sqlalchemy import text

from app.core.alerting import send_alert
from app.core.database import sync_engine
from execution.protection import EXIT_PARENTS_SQL

logger = logging.getLogger(__name__)


def reconcile_open_orders(broker) -> int:
    """Insert any broker-open order missing from the local audit trail.
    Returns the number of orphaned orders found and backfilled."""
    open_orders = broker.list_open_orders()
    if not open_orders:
        return 0

    # First attach broker-open orders to durable intents whose submit response
    # was lost.  client_order_id is stable across retries, so this closes the
    # only ambiguous broker-side-effect window without submitting again.
    with sync_engine.begin() as conn:
        for o in open_orders:
            if o.get("client_order_id"):
                conn.execute(text("""
                    UPDATE orders
                    SET broker_order_id = :broker_order_id, status = :status,
                        submission_state = 'submitted', order_type = :order_type,
                        order_class = NULLIF(:order_class, ''), stop_price = :stop_price,
                        filled_qty = :filled_qty,
                        filled_avg_price = :filled_avg_price,
                        filled_at = COALESCE(:filled_at, filled_at), updated_at = NOW()
                    WHERE broker_order_id IS NULL
                      AND client_order_id = :client_order_id
                """), o)

    with sync_engine.connect() as conn:
        known_ids = {
            row[0] for row in conn.execute(text(
                "SELECT broker_order_id FROM orders WHERE broker_order_id = ANY(:ids)"
            ), {"ids": [o["broker_order_id"] for o in open_orders]}).fetchall()
        }

    orphans = [o for o in open_orders if o["broker_order_id"] not in known_ids]
    if any(o["side"] == "sell" for o in orphans):
        # The legs of a filled bracket stay open for days and have no row until
        # they fill. They are tracked through their parent, not lost.
        with sync_engine.connect() as conn:
            parents = conn.execute(text(
                f"SELECT broker_order_id FROM orders WHERE {EXIT_PARENTS_SQL}"),
                {"paper": broker.paper}).fetchall()
        leg_ids = {leg["broker_order_id"] for (parent_id,) in parents
                   for leg in broker.get_order_legs(parent_id)}
        orphans = [o for o in orphans if o["broker_order_id"] not in leg_ids]
    if not orphans:
        return 0

    with sync_engine.begin() as conn:
        for o in orphans:
            conn.execute(text("""
                INSERT INTO orders (broker_order_id, client_order_id, symbol, side,
                                    qty, filled_qty, order_type, order_class,
                                    limit_price, stop_price, status, strategy,
                                    paper, filled_avg_price, submission_state)
                VALUES (:broker_order_id, :client_order_id, :symbol, :side,
                        :qty, :filled_qty, :order_type, :order_class,
                        :limit_price, :stop_price, :status, 'reconciled_on_startup',
                        :paper, :filled_avg_price, 'submitted')
                ON CONFLICT (broker_order_id) DO NOTHING
            """), {**o, "paper": broker.paper})

    send_alert(
        f"CRITICAL: reconciled {len(orphans)} order(s) found open at the broker "
        f"but missing from the local audit trail on startup: "
        f"{', '.join(o['symbol'] for o in orphans)}. Investigate the gap.",
        level="critical",
    )
    logger.warning("Startup reconciliation backfilled %d orphaned order(s)", len(orphans))
    return len(orphans)


def backfill_filled_orders(broker, after) -> list[str]:
    """Insert broker fills missing from the local audit trail — orders placed
    outside the platform (e.g. directly in the Alpaca dashboard) or legs the
    poll never saw — so the journal, wash-sale guard and FIFO pairing see
    every share actually bought or sold. Returns the symbols backfilled."""
    fills = broker.list_filled_orders(after)
    if not fills:
        return []
    with sync_engine.connect() as conn:
        known = conn.execute(text("""
            SELECT broker_order_id, client_order_id FROM orders
            WHERE broker_order_id = ANY(:ids) OR client_order_id = ANY(:cids)
        """), {"ids": [f["broker_order_id"] for f in fills],
               "cids": [f["client_order_id"] for f in fills if f.get("client_order_id")]}
        ).fetchall()
    known_ids = {r[0] for r in known} | {r[1] for r in known if r[1]}
    missing = [f for f in fills if f["broker_order_id"] not in known_ids
               and f.get("client_order_id") not in known_ids]
    if not missing:
        return []
    with sync_engine.begin() as conn:
        for f in missing:
            conn.execute(text("""
                INSERT INTO orders (broker_order_id, client_order_id, symbol, side,
                                    qty, filled_qty, order_type, order_class,
                                    limit_price, stop_price, status, source,
                                    paper, filled_avg_price, submission_state,
                                    submitted_at, updated_at, filled_at)
                VALUES (:broker_order_id, :client_order_id, :symbol, :side,
                        :qty, :filled_qty, :order_type, NULLIF(:order_class, ''),
                        :limit_price, :stop_price, :status, 'broker_backfill',
                        :paper, :filled_avg_price, 'submitted',
                        :submitted_at, COALESCE(:filled_at, :submitted_at), :filled_at)
                ON CONFLICT (broker_order_id) DO NOTHING
            """), {**f, "order_class": f.get("order_class") or "", "paper": broker.paper})
    symbols = [f["symbol"] for f in missing]
    send_alert(f"Backfilled {len(missing)} broker fill(s) missing from the audit trail: "
               f"{', '.join(sorted(set(symbols)))}", level="warning")
    logger.warning("Backfilled %d broker fill(s) missing locally", len(missing))
    return symbols
