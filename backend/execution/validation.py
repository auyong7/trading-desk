"""
Paper trading validation protocol (master plan §8.7) — the mandatory gate
before any live automation. Pure function over paper vs backtest metrics.
"""

MIN_PAPER_DAYS = 60
MAX_DEVIATION_PCT = 15.0   # paper must match backtest within 15%
INITIAL_LIVE_SIZE_PCT = 25.0


def _within(paper_value: float | None, backtest_value: float | None,
            tolerance_pct: float = MAX_DEVIATION_PCT) -> tuple[bool, str]:
    if paper_value is None or backtest_value is None:
        return False, "metric missing"
    if backtest_value == 0:
        return False, "backtest value is 0 — cannot compare"
    deviation = abs(paper_value - backtest_value) / abs(backtest_value) * 100
    return deviation <= tolerance_pct, f"deviation {deviation:.1f}% (max {tolerance_pct}%)"


def paper_validation_checklist(paper_metrics: dict, backtest_metrics: dict,
                               paper_days: int) -> dict:
    """
    §8.7 protocol:
      1. ≥ 60 trading days of paper trading
      2. paper performance within 15% of backtest (return + Sharpe)
      3. sign-off reminder items for the operator
    """
    checks = [
        {"check": f"Paper traded ≥ {MIN_PAPER_DAYS} trading days",
         "passed": paper_days >= MIN_PAPER_DAYS,
         "detail": f"{paper_days} days"},
    ]
    for key, label in [("total_return_pct", "Total return"),
                       ("sharpe_ratio", "Sharpe ratio")]:
        passed, detail = _within(paper_metrics.get(key), backtest_metrics.get(key))
        checks.append({"check": f"{label} within {MAX_DEVIATION_PCT}% of backtest",
                       "passed": passed,
                       "detail": f"paper={paper_metrics.get(key)} "
                                 f"backtest={backtest_metrics.get(key)} — {detail}"})

    return {
        "ready_for_live": all(c["passed"] for c in checks),
        "checks": checks,
        "go_live_protocol": [
            f"Start live at {INITIAL_LIVE_SIZE_PCT}% of intended position sizes "
            f"for the first 30 days",
            "Full position sizing only after live performance validates expectations",
            "Keep the daily-loss and drawdown circuit breakers armed",
        ],
    }
