"""
Protective exits (stop-loss/take-profit pairs) after an entry has filled.

A bracket's legs are GTC, so they outlive the session and keep the shares
reserved at the broker. Anything that sells those shares must cancel the legs
first, and put protection back on whatever is still held afterwards (as an OCO
order, since bracket legs cannot be resized). Callers hold the per-symbol sell
lock, see executor._lock_symbol_sells.
"""
import logging
import time
import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.alerting import send_alert
from execution.broker import FINAL_ORDER_STATUSES

logger = logging.getLogger(__name__)

# Orders rows whose exit legs may still be working. The broker only knows the
# orders of its own account, hence :paper.
EXIT_PARENTS_SQL = """
    ((order_class = 'bracket' AND side = 'buy' AND status = 'filled') OR order_class = 'oco')
    AND broker_order_id IS NOT NULL AND legs_settled_at IS NULL AND paper = :paper
"""

# A GTC leg that is done_for_day works again next session, so unlike a DAY
# order it is not final.
EXIT_FINAL_STATUSES = FINAL_ORDER_STATUSES - {"done_for_day"}

RELEASE_TIMEOUT_SECONDS = 5.0
RELEASE_POLL_SECONDS = 0.25


class ExitsNotReleased(Exception):
    """The broker did not confirm that the protective legs are canceled."""


def is_live(leg: dict) -> bool:
    return leg["status"] not in EXIT_FINAL_STATUSES and leg["status"] != "replaced"


def is_stop(order: dict) -> bool:
    return order["order_type"] in ("stop", "stop_limit")


def live_exits(session: Session, broker, symbol: str) -> list[dict]:
    """Working stop/target pairs for `symbol`:
    [{parent_id, qty, stop_loss, take_profit, order_ids}]."""
    parents = session.execute(text(
        f"SELECT broker_order_id FROM orders WHERE symbol = :symbol AND {EXIT_PARENTS_SQL} ORDER BY id"
    ), {"symbol": symbol, "paper": broker.paper}).scalars().all()
    exits = []
    for parent_id in parents:
        live = [leg for leg in broker.get_order_legs(parent_id) if is_live(leg)]
        if live:
            exits.append({
                "parent_id": parent_id,
                "qty": max(leg["remaining_qty"] for leg in live),
                "stop_loss": next((leg["stop_price"] for leg in live if is_stop(leg)), None),
                "take_profit": next((leg["limit_price"] for leg in live if not is_stop(leg)), None),
                "order_ids": [leg["broker_order_id"] for leg in live],
            })
    return exits


def _still_working(broker, parent_id: str) -> bool:
    try:
        return any(is_live(leg) for leg in broker.get_order_legs(parent_id))
    except Exception as exc:
        logger.warning("Protective orders of %s unreadable: %s", parent_id, exc)
        return True  # not confirmed canceled


def release_exits(session: Session, broker, symbol: str, exits: list[dict]) -> None:
    """Cancel `exits` and wait until the broker confirms, so their shares can
    be sold. Raises ExitsNotReleased, after restoring what it had already
    canceled, if the broker does not confirm in time."""
    for i, pair in enumerate(exits):
        for order_id in pair["order_ids"]:
            try:
                broker.cancel_order(order_id)
            except Exception as exc:
                # Canceling one leg cancels its sibling, so the second call
                # normally fails, and a lost answer may still have canceled;
                # the wait below decides whether it matters.
                logger.info("Cancel of protective order %s failed: %s", order_id, exc)
        deadline = time.monotonic() + RELEASE_TIMEOUT_SECONDS
        while _still_working(broker, pair["parent_id"]):
            if time.monotonic() >= deadline:
                rearm_exits(session, broker, symbol, exits[:i], sum(e["qty"] for e in exits[:i]))
                raise ExitsNotReleased(
                    f"The broker has not confirmed canceling the protective orders on {symbol}; "
                    f"nothing was sold. Check its stop-loss and try again.")
            time.sleep(RELEASE_POLL_SECONDS)


def rearm_exits(session: Session, broker, symbol: str, released: list[dict], qty: float) -> None:
    """Protect `qty` still-held shares again with the released price levels.
    Never raises: the caller's sell already has its outcome."""
    from execution.executor import record_close_orders
    for pair in released:
        pair_qty = int(min(pair["qty"], qty))
        if pair_qty <= 0:
            continue
        qty -= pair_qty
        try:
            summary = broker.submit_oco(symbol, pair_qty, take_profit=pair["take_profit"],
                                        stop_loss=pair["stop_loss"],
                                        client_order_id=f"oco-{uuid.uuid4().hex}")
            record_close_orders(session, [{**summary, "order_class": "oco"}], broker.paper,
                                source="automation", strategy="protection")
        except Exception as exc:
            session.rollback()
            logger.exception("Could not restore protection on %s", symbol)
            send_alert(f"CRITICAL: could not confirm a new stop-loss for {pair_qty} share(s) of "
                       f"{symbol} at {pair['stop_loss']}. Check the position at the broker: {exc}",
                       level="critical")
