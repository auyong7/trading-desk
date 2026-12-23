"""How the journal names the way a trade was closed."""
from contextlib import nullcontext
from datetime import datetime, timezone

import pytest
from sqlalchemy import text

from journal.repository import exit_reason, load_trades


@pytest.mark.parametrize("order_type, order_class, strategy, source, expected", [
    ("stop", "bracket", "ai_auto_setup", "automation", "stop_loss"),
    ("stop", None, "reconciled_on_startup", "manual", "stop_loss"),
    ("limit", "bracket", "ai_auto_setup", "automation", "take_profit"),
    ("limit", "oco", "protection", "automation", "take_profit"),
    ("market", "simple", "close", "automation", "safety_system"),
    ("market", "simple", "noob_mode", "automation", "time_limit"),
    ("market", "simple", "close", "manual", "manual"),
    ("limit", "simple", None, "manual", "manual"),
    ("market", "simple", None, "broker_backfill", "manual"),        # placed directly at Alpaca
    ("market", "simple", "reconciled_on_startup", "manual", None),  # origin not recorded
    (None, None, None, None, None),                                 # order not in the audit trail
])
def test_exit_reason(order_type, order_class, strategy, source, expected):
    assert exit_reason(order_type, order_class, strategy, source) == expected


def test_load_trades_reads_the_exit_order(db_ok, mocker):
    from app.core.database import sync_engine
    assert sync_engine.url.database.endswith("_test")
    at = datetime(2026, 6, 1, 15, tzinfo=timezone.utc)
    with sync_engine.connect() as conn:
        trans = conn.begin()
        try:
            conn.execute(text("""
                INSERT INTO orders (broker_order_id, symbol, side, qty, filled_qty, order_type,
                                    order_class, status, paper, submission_state, source, strategy)
                VALUES ('zzx1', 'ZZXR', 'sell', 1, 1, 'market', 'simple', 'filled', true,
                        'submitted', 'automation', 'close')"""))
            for exit_id in ("zzx1", "zzx-missing"):
                conn.execute(text("""
                    INSERT INTO trades (symbol, side, quantity, entry_date, entry_price, entry_order_id,
                                        exit_date, exit_price, exit_order_id, commission,
                                        realized_pnl, pnl_pct, holding_days, paper)
                    VALUES ('ZZXR', 'long', 1, :at, 10, 'zze1', :at, 11, :exit_id, 0, 1, 10, 0, true)
                """), {"at": at, "exit_id": exit_id})
            mocker.patch("journal.repository.sync_engine",
                         mocker.MagicMock(connect=lambda: nullcontext(conn)))
            trades = load_trades(symbol="ZZXR", paper=True)
        finally:
            trans.rollback()
    assert {t["exit_order_id"]: t["exit_reason"] for t in trades} == {
        "zzx1": "safety_system", "zzx-missing": None}
