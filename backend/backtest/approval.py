"""
Strategy approval checklist (master plan §7.4).
Every threshold must pass before a strategy is eligible for live deployment.
"""

# (metric key, comparison, threshold, human label)
APPROVAL_THRESHOLDS = [
    ("sharpe_ratio", ">", 1.5, "Sharpe Ratio > 1.5"),
    ("sortino_ratio", ">", 2.0, "Sortino Ratio > 2.0"),
    ("max_drawdown_pct", "<", 20.0, "Maximum Drawdown < 20%"),
    ("win_rate_pct", ">", 45.0, "Win Rate > 45%"),
    ("profit_factor", ">", 1.5, "Profit Factor > 1.5"),
    ("calmar_ratio", ">", 1.0, "Calmar Ratio > 1.0"),
    ("avg_win_loss_ratio", ">", 2.0, "Avg Win / Avg Loss > 2.0"),
]

MIN_TRADES = 20  # below this the statistics are noise


def evaluate_approval(metrics: dict) -> dict:
    """Evaluate a metrics dict against the live-deployment checklist."""
    checks = []
    for key, op, threshold, label in APPROVAL_THRESHOLDS:
        value = metrics.get(key)
        passed = (value is not None
                  and (value > threshold if op == ">" else value < threshold))
        checks.append({"check": label, "metric": key, "threshold": threshold,
                       "value": value, "passed": bool(passed)})

    benchmark = metrics.get("benchmark_return_pct")
    if benchmark is not None:
        passed = metrics.get("total_return_pct", 0.0) > benchmark
        checks.append({"check": "Total Return > Benchmark (SPY)",
                       "metric": "total_return_pct", "threshold": benchmark,
                       "value": metrics.get("total_return_pct"), "passed": bool(passed)})

    sample_ok = metrics.get("num_trades", 0) >= MIN_TRADES
    checks.append({"check": f"Sample size ≥ {MIN_TRADES} trades", "metric": "num_trades",
                   "threshold": MIN_TRADES, "value": metrics.get("num_trades"),
                   "passed": bool(sample_ok)})

    return {"approved": all(c["passed"] for c in checks), "checks": checks}
