"""Trade-journal read access and the weekly-digest cache keys — shared by
app/api/analytics.py's routes and app/tasks/journal_tasks.py's Celery
digest job. Previously defined in app/api/analytics.py and imported
straight from there by the Celery task (audit 2026-09-25 low finding: a
worker importing from the HTTP adapter layer — the same issue
backtest/service.py was extracted to fix)."""
from datetime import datetime
from typing import Any

from sqlalchemy import text

from app.core.database import sync_engine

DIGEST_KEY = "ai:weekly_digest"
DIGEST_TTL = 8 * 24 * 3600  # survives until the next weekly (Monday) run

_TRADE_COLS = ("id, symbol, strategy, side, quantity, entry_date, entry_price, "
               "entry_order_id, exit_date, exit_price, exit_order_id, commission, "
               "realized_pnl, pnl_pct, annualized_pnl_pct, holding_days, exit_reason, "
               "entry_score, setup_id, market_regime, cap_tier, sector, paper, post_mortem")


# From the order that closed the trade; input of exit_reason().
_EXIT_ORDER_COLS = "x.order_type, x.order_class, x.strategy, x.source"


def exit_reason(order_type: str | None, order_class: str | None,
                strategy: str | None, source: str | None) -> str | None:
    """What closed a trade, judged by its exit order. None when the audit trail
    doesn't say."""
    if order_type in ("stop", "stop_limit", "trailing_stop"):
        return "stop_loss"
    if order_type == "limit" and order_class in ("bracket", "oco"):
        return "take_profit"
    if source == "automation":
        # record_close_orders' default tag: a circuit breaker closing everything
        if strategy == "close":
            return "safety_system"
        # enforce_noob_mode_exits
        return "time_limit" if strategy == "noob_mode" else None
    # broker_backfill: the user's own order, placed directly at Alpaca
    if source == "broker_backfill" or (source == "manual" and strategy != "reconciled_on_startup"):
        return "manual"
    return None


def _row_to_trade(row) -> dict:
    keys = [c.strip() for c in _TRADE_COLS.split(",")]
    trade = dict(zip(keys, row))
    for key in ("quantity", "entry_price", "exit_price", "commission",
                "realized_pnl", "pnl_pct", "annualized_pnl_pct", "entry_score"):
        if trade[key] is not None:
            trade[key] = float(trade[key])
    for key in ("entry_date", "exit_date"):
        if isinstance(trade[key], datetime):
            trade[key] = trade[key].isoformat()
    return trade


def load_trades(symbol: str | None = None, strategy: str | None = None,
                limit: int | None = None, paper: bool | None = None) -> list[dict]:
    clauses: list[str] = ["t.superseded_at IS NULL"]
    params: dict[str, Any] = {}
    if symbol:
        clauses.append("t.symbol = :symbol")
        params["symbol"] = symbol.upper()
    if strategy:
        clauses.append("t.strategy = :strategy")
        params["strategy"] = strategy
    if paper is not None:
        clauses.append("t.paper = :paper")
        params["paper"] = paper
    where = f"WHERE {' AND '.join(clauses)}"
    # Aggregation endpoints used to load the entire journal.  Keep a bounded
    # working set until their dedicated SQL summaries are introduced.
    tail = "LIMIT :limit"
    params["limit"] = limit or 5_000
    trade_cols = [f"t.{c.strip()}" for c in _TRADE_COLS.split(",")]
    with sync_engine.connect() as conn:
        rows = conn.execute(text(
            f"SELECT {', '.join(trade_cols)}, {_EXIT_ORDER_COLS} FROM trades t "
            f"LEFT JOIN orders x ON x.broker_order_id = t.exit_order_id {where} "
            f"ORDER BY t.exit_date DESC {tail}"), params).fetchall()
    n = len(trade_cols)
    return [{**_row_to_trade(r[:n]), "exit_reason": exit_reason(*r[n:])} for r in rows]
