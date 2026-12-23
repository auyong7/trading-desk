"""Journal builder tests: FIFO pairing, partial closes, annualization, sync."""
from datetime import date, datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest
from sqlalchemy import text

from journal.builder import Fill, annualized_pnl_pct, pair_orders, sync_trades

T0 = datetime(2026, 6, 1, 10, 0)


def _fill(order_id, side, qty, price, minutes=0, symbol="AAPL", strategy="momentum"):
    return Fill(order_id=order_id, symbol=symbol, side=side, quantity=qty,
                price=price, filled_at=T0 + timedelta(minutes=minutes),
                strategy=strategy, paper=True)


def test_fill_setup_id_defaults_to_none():
    assert _fill("b1", "buy", 10, 100.0).setup_id is None


def test_simple_round_trip():
    trips = pair_orders([_fill("b1", "buy", 10, 100.0),
                         _fill("s1", "sell", 10, 110.0, minutes=60)])
    assert len(trips) == 1
    trip = trips[0]
    assert (trip.entry.order_id, trip.exit.order_id, trip.quantity) == ("b1", "s1", 10)


def test_partial_close_splits_the_lot():
    trips = pair_orders([_fill("b1", "buy", 10, 100.0),
                         _fill("s1", "sell", 4, 105.0, minutes=30),
                         _fill("s2", "sell", 6, 110.0, minutes=60)])
    assert [(t.exit.order_id, t.quantity) for t in trips] == [("s1", 4), ("s2", 6)]


def test_sell_consumes_multiple_lots_fifo():
    trips = pair_orders([_fill("b1", "buy", 5, 100.0),
                         _fill("b2", "buy", 5, 102.0, minutes=10),
                         _fill("s1", "sell", 8, 110.0, minutes=60)])
    assert [(t.entry.order_id, t.quantity) for t in trips] == [("b1", 5), ("b2", 3)]


def test_unclosed_lots_stay_open():
    assert pair_orders([_fill("b1", "buy", 10, 100.0)]) == []
    assert pair_orders([_fill("s1", "sell", 10, 100.0)]) == []


def test_sell_first_pairs_as_short_round_trip():
    # INTC 2026-09-09: sold 1 @ 105.82, covered 1 @ 105.34 two minutes later
    trips = pair_orders([_fill("s1", "sell", 1, 105.82, symbol="INTC"),
                         _fill("b1", "buy", 1, 105.34, minutes=2, symbol="INTC")])
    assert [(t.side, t.entry.order_id, t.exit.order_id, t.quantity) for t in trips] == \
        [("short", "s1", "b1", 1)]


def test_oversized_close_flips_into_opposite_lot():
    trips = pair_orders([_fill("b1", "buy", 5, 100.0),
                         _fill("s1", "sell", 8, 110.0, minutes=10),   # closes 5, shorts 3
                         _fill("b2", "buy", 3, 105.0, minutes=20)])   # covers the 3
    assert [(t.side, t.entry.order_id, t.exit.order_id, t.quantity) for t in trips] == \
        [("long", "b1", "s1", 5), ("short", "s1", "b2", 3)]


def test_symbols_never_cross_pair():
    trips = pair_orders([_fill("b1", "buy", 10, 100.0, symbol="AAPL"),
                         _fill("s1", "sell", 10, 110.0, minutes=60, symbol="MSFT")])
    assert trips == []


def test_annualized_pnl_is_capped_and_sane():
    assert annualized_pnl_pct(10.0, 365) == 10.0          # 1 year → itself
    assert annualized_pnl_pct(5.0, 0) == 10_000.0         # same-day capped
    assert annualized_pnl_pct(-100.0, 5) == -100.0        # total loss floor
    assert annualized_pnl_pct(0.0, 30) == 0.0


def test_sync_trades_inserts_and_skips_existing(mocker):
    mocker.patch("journal.builder.get_cached_regime", return_value="bull")
    redis = MagicMock()
    redis.get.return_value = "72.5"
    mocker.patch("journal.builder.redis_client", redis)
    mocker.patch("journal.builder.liquidity_tier", return_value="large_cap")

    fills_rows = [
        ("b1", "AAPL", "buy", 10, 100.0, T0, "momentum", True, 88.0, "ai:AAPL:2026-06-01"),
        ("s1", "AAPL", "sell", 10, 110.0, T0 + timedelta(days=2), "momentum", True, None, None),
    ]
    conn = MagicMock()
    results = {
        "pg_advisory_xact_lock": MagicMock(),
        "FROM orders": MagicMock(fetchall=MagicMock(return_value=fills_rows)),
        "FROM trades": MagicMock(fetchall=MagicMock(return_value=[])),
        "FROM stock_splits": MagicMock(fetchall=MagicMock(return_value=[])),
        "FROM ohlcv": MagicMock(fetchone=MagicMock(return_value=(6e7,))),
        "FROM symbol_metadata": MagicMock(
            fetchall=MagicMock(return_value=[("AAPL", "Information Technology")])),
        "INSERT INTO trades": MagicMock(),
    }

    def route(clause, *args, **kwargs):
        sql = str(clause)
        return next(v for k, v in results.items() if k in sql)

    conn.execute.side_effect = route
    assert sync_trades(conn) == 1

    # the score stamped on the order at submission (88.0) wins over the
    # journaling-time Redis cache (72.5)
    insert_params = next(c.args[1] for c in conn.execute.call_args_list
                         if "INSERT INTO trades" in str(c.args[0]))
    assert insert_params["score"] == 88.0
    assert insert_params["sector"] == "Information Technology"
    assert insert_params["setup_id"] == "ai:AAPL:2026-06-01"

    assert insert_params["side"] == "long"
    assert insert_params["pnl"] == 100.0

    # second sync: the pair now exists → nothing created
    results["FROM trades"].fetchall.return_value = [(1, "b1", "s1", 10.0, None, 100.0, 110.0)]
    assert sync_trades(conn) == 0


def test_sync_trades_books_short_pnl(mocker):
    mocker.patch("journal.builder.get_cached_regime", return_value="bull")
    mocker.patch("journal.builder.redis_client", MagicMock(get=MagicMock(return_value=None)))
    mocker.patch("journal.builder.liquidity_tier", return_value="large_cap")
    fills_rows = [
        ("s1", "INTC", "sell", 1, 105.82, T0, None, True, None, None),
        ("b1", "INTC", "buy", 1, 105.34, T0 + timedelta(minutes=2), None, True, None, None),
    ]
    results = {
        "pg_advisory_xact_lock": MagicMock(),
        "FROM orders": MagicMock(fetchall=MagicMock(return_value=fills_rows)),
        "FROM trades": MagicMock(fetchall=MagicMock(return_value=[])),
        "FROM stock_splits": MagicMock(fetchall=MagicMock(return_value=[])),
        "FROM ohlcv": MagicMock(fetchone=MagicMock(return_value=(6e7,))),
        "FROM symbol_metadata": MagicMock(fetchall=MagicMock(return_value=[])),
        "INSERT INTO trades": MagicMock(),
    }
    conn = MagicMock()
    conn.execute.side_effect = lambda clause, *a, **k: next(
        v for key, v in results.items() if key in str(clause))
    assert sync_trades(conn) == 1
    params = next(c.args[1] for c in conn.execute.call_args_list
                  if "INSERT INTO trades" in str(c.args[0]))
    assert params["side"] == "short"
    assert params["entry_oid"] == "s1" and params["exit_oid"] == "b1"
    assert params["pnl"] == 0.48


# --- split adjustment ------------------------------------------------------
# SNDK 2026-11: bought pre-split, 8:1 split executed 2026-11-20, sold post-split.

def _at(order_id, side, qty, price, when, symbol="SNDK"):
    return Fill(order_id=order_id, symbol=symbol, side=side, quantity=qty,
                price=price, filled_at=when, strategy=None, paper=True)


SNDK_SPLITS = {"SNDK": [(date(2026, 11, 20), 8.0)]}


def test_open_lot_is_split_adjusted_before_a_post_split_sell():
    trips = pair_orders([
        _at("b1", "buy", 5, 860.704, datetime(2026, 11, 6, 15, 22, tzinfo=timezone.utc)),
        _at("s1", "sell", 6, 88.485, datetime(2026, 11, 20, 14, 34, tzinfo=timezone.utc)),
    ], splits=SNDK_SPLITS)
    assert len(trips) == 1
    trip = trips[0]
    assert trip.quantity == 6
    assert trip.entry.order_id == "b1"
    assert trip.entry.price == 860.704 / 8


def test_split_after_the_sell_does_not_adjust():
    trips = pair_orders([
        _at("b1", "buy", 5, 860.0, datetime(2026, 11, 6, 15, tzinfo=timezone.utc)),
        _at("s1", "sell", 5, 870.0, datetime(2026, 11, 19, 20, tzinfo=timezone.utc)),
    ], splits=SNDK_SPLITS)
    assert [(t.quantity, t.entry.price) for t in trips] == [(5, 860.0)]


def test_buy_after_split_is_not_adjusted():
    trips = pair_orders([
        _at("b1", "buy", 10, 88.0, datetime(2026, 11, 21, 15, tzinfo=timezone.utc)),
        _at("s1", "sell", 10, 90.0, datetime(2026, 11, 24, 15, tzinfo=timezone.utc)),
    ], splits=SNDK_SPLITS)
    assert [(t.quantity, t.entry.price) for t in trips] == [(10, 88.0)]


def test_split_day_premarket_fill_counts_as_post_split():
    # 08:00 ET on the execution date is already post-split
    trips = pair_orders([
        _at("b1", "buy", 1, 800.0, datetime(2026, 11, 19, 15, tzinfo=timezone.utc)),
        _at("s1", "sell", 8, 90.0, datetime(2026, 11, 20, 13, tzinfo=timezone.utc)),
    ], splits=SNDK_SPLITS)
    assert [(t.quantity, t.entry.price) for t in trips] == [(8, 100.0)]


def test_split_on_other_symbol_is_ignored():
    trips = pair_orders([
        _at("b1", "buy", 5, 100.0, datetime(2026, 11, 6, 15, tzinfo=timezone.utc), "AAPL"),
        _at("s1", "sell", 5, 110.0, datetime(2026, 11, 24, 15, tzinfo=timezone.utc), "AAPL"),
    ], splits=SNDK_SPLITS)
    assert [(t.quantity, t.entry.price) for t in trips] == [(5, 100.0)]


def test_load_fills_orders_by_broker_fill_time_not_poll_time():
    from journal.builder import load_fills
    conn = MagicMock()
    conn.execute.return_value.fetchall.return_value = []
    load_fills(conn)
    sql = str(conn.execute.call_args.args[0])
    assert "COALESCE(filled_at, updated_at)" in sql
    assert "ORDER BY COALESCE(filled_at, updated_at)" in sql


def test_paper_and_live_fills_never_pair():
    """External audit JR-2."""
    from dataclasses import replace
    trips = pair_orders([_fill("b1", "buy", 10, 100.0),
                         replace(_fill("s1", "sell", 10, 110.0, minutes=60), paper=False)])
    assert trips == []


# --- real SQL, rolled back -------------------------------------------------

@pytest.fixture
def journal_db(db_ok, mocker):
    """Connection on the scratch database; everything is rolled back."""
    from app.core.database import sync_engine
    mocker.patch("journal.builder.get_cached_regime", return_value="bull")
    mocker.patch("journal.builder.redis_client", MagicMock(get=MagicMock(return_value=None)))
    assert sync_engine.url.database.endswith("_test")
    with sync_engine.connect() as conn:
        trans = conn.begin()
        yield conn
        trans.rollback()


def _order(conn, oid, side, qty, filled, price, status, day, order_class=None):
    conn.execute(text("""
        INSERT INTO orders (broker_order_id, symbol, side, qty, filled_qty, order_type, order_class,
                            status, paper, filled_avg_price, filled_at, submission_state, source)
        VALUES (:oid, 'ZZJR', :side, :qty, :filled, 'limit', :cls, :status, true, :price, :at,
                'submitted', 'manual')
    """), {"oid": oid, "side": side, "qty": qty, "filled": filled, "price": price,
           "status": status, "cls": order_class,
           "at": datetime(2026, 6, day, 15, tzinfo=timezone.utc)})


def _trades(conn, where="superseded_at IS NULL"):
    return conn.execute(text(f"""
        SELECT entry_order_id, exit_order_id, side, quantity::float, realized_pnl::float
        FROM trades WHERE symbol = 'ZZJR' AND {where} ORDER BY exit_date, entry_date
    """)).fetchall()


@pytest.mark.parametrize("status", ["canceled", "expired", "rejected", "done_for_day"])
def test_partial_fill_of_an_ended_order_is_journaled(journal_db, status):
    """External audit JR-1: without the partial, the 100 shares sold read as a short."""
    _order(journal_db, "zz-b1", "buy", 200, 100, 10.0, status, 1)
    _order(journal_db, "zz-s1", "sell", 100, 100, 21.0, "filled", 2)
    sync_trades(journal_db)
    assert _trades(journal_db) == [("zz-b1", "zz-s1", "long", 100.0, 1100.0)]


@pytest.mark.parametrize("status,order_class", [("partially_filled", None), ("pending_cancel", None),
                                                ("done_for_day", "bracket")])
def test_order_still_filling_is_not_journaled_yet(journal_db, status, order_class):
    _order(journal_db, "zz-b1", "buy", 200, 100, 10.0, status, 1, order_class)
    _order(journal_db, "zz-s1", "sell", 100, 100, 21.0, "filled", 2)
    sync_trades(journal_db)
    assert _trades(journal_db) == []


def test_changed_pairing_supersedes_the_old_rows_without_deleting_them(journal_db):
    """A partial fill or split that turns up late changes which fills pair."""
    _order(journal_db, "zz-s1", "sell", 100, 100, 21.0, "filled", 2)
    _order(journal_db, "zz-b2", "buy", 100, 100, 25.0, "filled", 3)
    sync_trades(journal_db)
    assert _trades(journal_db) == [("zz-s1", "zz-b2", "short", 100.0, -400.0)]
    _order(journal_db, "zz-b1", "buy", 200, 100, 10.0, "canceled", 1)
    sync_trades(journal_db)
    assert _trades(journal_db) == [("zz-b1", "zz-s1", "long", 100.0, 1100.0)]
    assert _trades(journal_db, "superseded_at IS NOT NULL") == [
        ("zz-s1", "zz-b2", "short", 100.0, -400.0)]
    assert sync_trades(journal_db) == 0  # stable on the next run


def _split(conn, day, to):
    conn.execute(text("""
        INSERT INTO stock_splits (symbol, execution_date, split_from, split_to)
        VALUES ('ZZJR', :day, 1, :to)
    """), {"day": datetime(2026, 6, day).date(), "to": to})


def test_late_split_replaces_a_row_whose_ids_and_quantity_still_match(journal_db):
    """External audit JR-3: buy 10, 8:1 split, sell 10. Only the entry price is wrong."""
    _order(journal_db, "zz-b1", "buy", 10, 10, 800.0, "filled", 1)
    _order(journal_db, "zz-s1", "sell", 10, 10, 105.0, "filled", 3)
    sync_trades(journal_db)
    assert _trades(journal_db) == [("zz-b1", "zz-s1", "long", 10.0, -6950.0)]
    _split(journal_db, 2, 8)
    assert sync_trades(journal_db) == 1
    assert _trades(journal_db) == [("zz-b1", "zz-s1", "long", 10.0, 50.0)]
    assert _trades(journal_db, "superseded_at IS NOT NULL") == [
        ("zz-b1", "zz-s1", "long", 10.0, -6950.0)]
    assert sync_trades(journal_db) == 0


def test_corrected_fill_price_replaces_the_row_and_can_go_back(journal_db):
    _order(journal_db, "zz-b1", "buy", 10, 10, 100.0, "filled", 1)
    _order(journal_db, "zz-s1", "sell", 10, 10, 110.0, "filled", 2)
    sync_trades(journal_db)
    fix = text("UPDATE orders SET filled_avg_price = :p WHERE broker_order_id = 'zz-s1'")
    journal_db.execute(fix, {"p": 111.0})
    sync_trades(journal_db)
    assert [t[4] for t in _trades(journal_db)] == [110.0]
    journal_db.execute(fix, {"p": 110.0})
    assert sync_trades(journal_db) == 1  # the first row is right again
    assert [t[4] for t in _trades(journal_db)] == [100.0]
    assert len(_trades(journal_db, "true")) == 2


def test_a_price_with_more_decimals_than_the_journal_keeps_is_stable(journal_db):
    _order(journal_db, "zz-b1", "buy", 10, 10, 100.0, "filled", 1)
    _order(journal_db, "zz-s1", "sell", 30, 30, 34.0, "filled", 3)
    _split(journal_db, 2, 3)  # 33.3333...
    assert sync_trades(journal_db) == 1
    assert sync_trades(journal_db) == 0
    assert len(_trades(journal_db, "true")) == 1


def test_superseded_row_comes_back_when_its_pairing_is_right_again(journal_db):
    _order(journal_db, "zz-b1", "buy", 100, 100, 10.0, "filled", 1)
    _order(journal_db, "zz-s1", "sell", 100, 100, 21.0, "filled", 2)
    sync_trades(journal_db)
    journal_db.execute(text("UPDATE trades SET superseded_at = NOW() WHERE symbol = 'ZZJR'"))
    assert sync_trades(journal_db) == 1
    assert len(_trades(journal_db)) == 1


def test_trade_whose_orders_are_not_in_the_audit_trail_is_left_alone(journal_db):
    _order(journal_db, "zz-b1", "buy", 100, 100, 10.0, "filled", 1)
    _order(journal_db, "zz-s1", "sell", 100, 100, 21.0, "filled", 2)
    sync_trades(journal_db)
    journal_db.execute(text(
        "UPDATE trades SET entry_order_id = 'zz-unknown' WHERE symbol = 'ZZJR'"))
    sync_trades(journal_db)
    assert ("zz-unknown", "zz-s1", "long", 100.0, 1100.0) in _trades(journal_db)


def test_unjournaled_sell_is_seen_until_it_is_journaled(journal_db):
    from journal.builder import has_unjournaled_sells
    assert not has_unjournaled_sells(journal_db)
    _order(journal_db, "zz-b1", "buy", 100, 100, 10.0, "filled", 1)
    _order(journal_db, "zz-s1", "sell", 100, 100, 21.0, "filled", 2)
    journal_db.execute(text("UPDATE orders SET filled_at = NOW() WHERE broker_order_id = 'zz-s1'"))
    assert has_unjournaled_sells(journal_db)
    sync_trades(journal_db)
    assert not has_unjournaled_sells(journal_db)
