"""
Wash-sale rule automation (master plan §11.3): detect journaled loss trades
with a repurchase within ±30 days of the loss exit, roll them into a year-end
tax report, and export a Form 8949-shaped CSV. Both are estimates, labelled
with NOT_FOR_FILING (external audit JR-4). Pure functions over trade
dicts (as returned by the /analytics API).
"""
import csv
import io
from datetime import datetime, timedelta
from typing import Any

NOT_FOR_FILING = (
    "NOT FOR FILING. An estimate from the trade journal: repurchases still held are missed, "
    "a wash sale always disallows the whole loss, exactly one year counts as long-term, fees "
    "are left out, only the latest 5000 trades are read, and only US rules are applied. "
    "File from your broker's tax statement.")

WASH_WINDOW_DAYS = 30
LONG_TERM_DAYS = 365

# "Substantially identical securities" has no fixed IRS list — these are the
# widely-accepted cases in broker/practitioner guidance: ETFs tracking the
# exact same index with the same holdings and weights, not merely similar
# exposure (e.g. SPY/QQQ are NOT substantially identical to each other).
SUBSTANTIALLY_IDENTICAL_GROUPS: list[frozenset[str]] = [
    frozenset({"SPY", "VOO", "IVV"}),   # S&P 500
    frozenset({"QQQ", "QQQM"}),         # Nasdaq-100
    frozenset({"VTI", "ITOT"}),         # total US market
]


def _security_group(symbol: str) -> frozenset[str]:
    for group in SUBSTANTIALLY_IDENTICAL_GROUPS:
        if symbol in group:
            return group
    return frozenset({symbol})


def _same_security(symbol_a: str, symbol_b: str) -> bool:
    return symbol_a == symbol_b or symbol_b in _security_group(symbol_a)


def _as_date(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return value.date() if isinstance(value, datetime) else value


def detect_wash_sales(trades: list[dict]) -> list[dict]:
    """
    §11.3 detection: for every realized-loss trade, find other trades in the
    same symbol — or a substantially identical one, e.g. SPY repurchased
    after a VOO loss — whose ENTRY falls within ±30 days of the loss exit.
    Each violation carries the disallowed loss and the offending repurchases.
    """
    violations = []
    loss_trades = [t for t in trades if float(t["realized_pnl"]) < 0]
    for loss in loss_trades:
        exit_day = _as_date(loss["exit_date"])
        window_start = exit_day - timedelta(days=WASH_WINDOW_DAYS)
        window_end = exit_day + timedelta(days=WASH_WINDOW_DAYS)
        repurchases = [
            t for t in trades
            if _same_security(loss["symbol"], t["symbol"])
            and t.get("id") != loss.get("id")
            and t.get("paper") == loss.get("paper")
            # split partial closes of one buy lot share an entry order —
            # that's the same acquisition, not a repurchase
            and not (t.get("entry_order_id")
                     and t.get("entry_order_id") == loss.get("entry_order_id"))
            and window_start <= _as_date(t["entry_date"]) <= window_end
        ]
        if repurchases:
            violations.append({
                "symbol": loss["symbol"],
                "loss_trade_id": loss.get("id"),
                "exit_date": str(exit_day),
                "disallowed_loss": round(float(loss["realized_pnl"]), 2),
                "repurchase_trade_ids": [t.get("id") for t in repurchases],
                "repurchase_dates": [str(_as_date(t["entry_date"]))
                                     for t in repurchases],
                "repurchase_symbols": [t["symbol"] for t in repurchases],
            })
    return violations


def year_end_report(trades: list[dict], year: int) -> dict:
    """
    Realized-P&L tax summary for one calendar year (by exit date):
    short/long-term split, gross gains/losses, and the wash-sale-disallowed
    portion from detect_wash_sales.
    """
    in_year = [t for t in trades if _as_date(t["exit_date"]).year == year]
    violations = [v for v in detect_wash_sales(trades)
                  if int(v["exit_date"][:4]) == year]
    disallowed_ids = {v["loss_trade_id"] for v in violations}

    report: dict[str, Any] = {"year": year, "note": NOT_FOR_FILING, "num_trades": len(in_year),
              "short_term_pnl": 0.0, "long_term_pnl": 0.0,
              "gross_gains": 0.0, "gross_losses": 0.0,
              "net_pnl": 0.0, "wash_sale_disallowed": 0.0,
              "wash_sale_violations": violations}
    for t in in_year:
        pnl = float(t["realized_pnl"])
        term = "long_term_pnl" if (t.get("holding_days") or 0) >= LONG_TERM_DAYS \
            else "short_term_pnl"
        report[term] += pnl
        report["gross_gains" if pnl > 0 else "gross_losses"] += pnl
        if t.get("id") in disallowed_ids:
            report["wash_sale_disallowed"] += abs(pnl)
    report["net_pnl"] = report["short_term_pnl"] + report["long_term_pnl"]
    for key in ("short_term_pnl", "long_term_pnl", "gross_gains",
                "gross_losses", "net_pnl", "wash_sale_disallowed"):
        report[key] = round(report[key], 2)
    return report


def form_8949_csv(trades: list[dict], year: int) -> str:
    """
    Form 8949-shaped CSV for the year's closed trades: one row per round
    trip with code W + adjustment on wash-sale rows. The first line is the
    NOT_FOR_FILING label, above the header.
    """
    in_year = sorted(
        (t for t in trades if _as_date(t["exit_date"]).year == year),
        key=lambda t: _as_date(t["exit_date"]))
    disallowed_ids = {v["loss_trade_id"] for v in detect_wash_sales(trades)
                      if int(v["exit_date"][:4]) == year}

    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow([NOT_FOR_FILING])
    writer.writerow(["description", "date_acquired", "date_sold", "proceeds",
                     "cost_basis", "gain_loss", "code", "adjustment", "term"])
    for t in in_year:
        qty = float(t["quantity"])
        proceeds = round(qty * float(t["exit_price"]), 2)
        basis = round(qty * float(t["entry_price"]), 2)
        pnl = round(float(t["realized_pnl"]), 2)
        wash = t.get("id") in disallowed_ids and pnl < 0
        writer.writerow([
            f"{qty:g} {t['symbol']}",
            str(_as_date(t["entry_date"])), str(_as_date(t["exit_date"])),
            f"{proceeds:.2f}", f"{basis:.2f}", f"{pnl:.2f}",
            "W" if wash else "", f"{abs(pnl):.2f}" if wash else "",
            "long" if (t.get("holding_days") or 0) >= LONG_TERM_DAYS else "short",
        ])
    return out.getvalue()
