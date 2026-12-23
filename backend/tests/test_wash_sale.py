"""Wash-sale tests: ±30 day detection, year-end report, Form 8949 CSV."""
import csv
import io
from datetime import datetime

from journal.wash_sale import detect_wash_sales, form_8949_csv, year_end_report


def _trade(tid, symbol, pnl, entry, exit, qty=10.0, entry_price=100.0,
           exit_price=None, holding_days=None):
    entry_dt, exit_dt = datetime.fromisoformat(entry), datetime.fromisoformat(exit)
    return {
        "id": tid, "symbol": symbol, "realized_pnl": pnl,
        "entry_date": entry_dt, "exit_date": exit_dt, "quantity": qty,
        "entry_price": entry_price,
        "exit_price": exit_price if exit_price is not None
        else entry_price + pnl / qty,
        "holding_days": holding_days if holding_days is not None
        else (exit_dt - entry_dt).days,
    }


def test_detects_repurchase_within_30_days():
    loss = _trade(1, "AAPL", -200.0, "2026-03-01", "2026-03-10")
    repurchase = _trade(2, "AAPL", 50.0, "2026-03-25", "2026-04-05")
    violations = detect_wash_sales([loss, repurchase])
    assert len(violations) == 1
    v = violations[0]
    assert v["symbol"] == "AAPL"
    assert v["disallowed_loss"] == -200.0
    assert v["repurchase_trade_ids"] == [2]


def test_repurchase_before_the_loss_also_counts():
    # bought again 10 days BEFORE the loss exit — still a wash sale
    loss = _trade(1, "AAPL", -100.0, "2026-03-01", "2026-03-20")
    prior_buy = _trade(2, "AAPL", 10.0, "2026-03-12", "2026-05-01")
    assert len(detect_wash_sales([loss, prior_buy])) == 1


def test_no_violation_outside_window_or_other_symbol_or_gains():
    loss = _trade(1, "AAPL", -100.0, "2026-03-01", "2026-03-10")
    late = _trade(2, "AAPL", 10.0, "2026-04-15", "2026-04-20")   # day 36
    other = _trade(3, "MSFT", 10.0, "2026-03-15", "2026-03-20")
    assert detect_wash_sales([loss, late, other]) == []
    gain = _trade(4, "AAPL", 100.0, "2026-03-01", "2026-03-10")
    rebuy = _trade(5, "AAPL", 10.0, "2026-03-15", "2026-03-20")
    assert detect_wash_sales([gain, rebuy]) == []


def test_split_lot_partial_closes_are_not_repurchases():
    # one buy lot closed in two sells → two trades sharing entry_order_id;
    # the losing half must not flag the winning half as a "repurchase"
    win = {**_trade(1, "NVDA", 80.0, "2026-06-30", "2026-07-05"),
           "entry_order_id": "b4"}
    loss = {**_trade(2, "NVDA", -60.0, "2026-06-30", "2026-07-08"),
            "entry_order_id": "b4"}
    assert detect_wash_sales([win, loss]) == []
    # a genuinely separate buy still counts
    rebuy = {**_trade(3, "NVDA", 10.0, "2026-07-10", "2026-07-20"),
             "entry_order_id": "b9"}
    assert len(detect_wash_sales([win, loss, rebuy])) == 1


def test_detects_repurchase_via_substantially_identical_etf():
    # SPY loss, repurchased as VOO (same S&P 500 index) within the window
    loss = _trade(1, "SPY", -200.0, "2026-03-01", "2026-03-10")
    repurchase = _trade(2, "VOO", 50.0, "2026-03-25", "2026-04-05")
    violations = detect_wash_sales([loss, repurchase])
    assert len(violations) == 1
    assert violations[0]["repurchase_symbols"] == ["VOO"]


def test_no_violation_across_unrelated_etfs():
    # SPY (S&P 500) and QQQ (Nasdaq-100) are not substantially identical
    loss = _trade(1, "SPY", -200.0, "2026-03-01", "2026-03-10")
    repurchase = _trade(2, "QQQ", 50.0, "2026-03-25", "2026-04-05")
    assert detect_wash_sales([loss, repurchase]) == []


def test_year_end_report_splits_terms_and_totals():
    trades = [
        _trade(1, "AAPL", 500.0, "2026-01-05", "2026-02-01"),                  # short gain
        _trade(2, "MSFT", -200.0, "2025-01-01", "2026-03-01", holding_days=424),  # long loss
        _trade(3, "NVDA", 100.0, "2025-06-01", "2025-06-10"),                  # other year
    ]
    report = year_end_report(trades, 2026)
    assert report["num_trades"] == 2
    assert report["short_term_pnl"] == 500.0
    assert report["long_term_pnl"] == -200.0
    assert report["net_pnl"] == 300.0
    assert report["gross_gains"] == 500.0
    assert report["gross_losses"] == -200.0
    assert report["wash_sale_disallowed"] == 0.0


def test_year_end_report_carries_disallowed_losses():
    loss = _trade(1, "AAPL", -300.0, "2026-03-01", "2026-03-10")
    rebuy = _trade(2, "AAPL", 50.0, "2026-03-20", "2026-04-01")
    report = year_end_report([loss, rebuy], 2026)
    assert report["wash_sale_disallowed"] == 300.0
    assert len(report["wash_sale_violations"]) == 1
    assert "not for filing" in report["note"].lower()


def test_form_8949_csv_shape_and_wash_code():
    loss = _trade(1, "AAPL", -300.0, "2026-03-01", "2026-03-10",
                  qty=10, entry_price=100.0, exit_price=70.0)
    rebuy = _trade(2, "AAPL", 50.0, "2026-03-20", "2026-04-01",
                   qty=10, entry_price=70.0, exit_price=75.0)
    label, _, table = form_8949_csv([loss, rebuy], 2026).partition("\n")
    assert "NOT FOR FILING" in label  # external audit JR-4
    rows = list(csv.DictReader(io.StringIO(table)))
    assert len(rows) == 2
    wash_row = next(r for r in rows if r["gain_loss"] == "-300.00")
    assert wash_row["code"] == "W"
    assert wash_row["adjustment"] == "300.00"
    assert wash_row["proceeds"] == "700.00"
    assert wash_row["cost_basis"] == "1000.00"
    clean_row = next(r for r in rows if r["gain_loss"] == "50.00")
    assert clean_row["code"] == "" and clean_row["term"] == "short"


def test_paper_rebuy_does_not_wash_a_live_loss():
    """External audit JR-2."""
    loss = {**_trade(1, "AAPL", -500.0, "2026-05-01", "2026-06-01"), "paper": False}
    rebuy = {**_trade(2, "AAPL", 100.0, "2026-06-10", "2026-06-20"), "paper": True}
    assert detect_wash_sales([loss, rebuy]) == []
    assert len(detect_wash_sales([loss, {**rebuy, "paper": False}])) == 1
