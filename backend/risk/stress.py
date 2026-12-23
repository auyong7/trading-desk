"""
Stress-test engine (master plan §10.5): replay historical crisis shocks
against the current portfolio.

Model: beta-scaled index shock — each position loses
weight × beta × index_shock. Honest given the platform has no per-name
factor model; each scenario documents the index move it applies.
"""
import pandas as pd

# scenario → (index shock as a decimal, description)
SCENARIOS: dict[str, dict] = {
    "2008_financial_crisis": {"shock_pct": -57.0, "description": "S&P 500 peak-to-trough 2007-2009 (-57%)"},
    "2020_covid_crash": {"shock_pct": -34.0, "description": "S&P 500 in 5 weeks, Feb-Mar 2020 (-34%)"},
    "2022_rate_hike_cycle": {"shock_pct": -33.0, "description": "Nasdaq drawdown across 2022 (-33%)"},
    "2000_dotcom_bust": {"shock_pct": -78.0, "description": "Nasdaq peak-to-trough 2000-2002 (-78%)"},
}


def position_betas(returns_df: pd.DataFrame, symbols: list[str],
                   benchmark: str = "SPY") -> dict[str, float]:
    """Per-symbol beta vs the benchmark; 1.0 when history is missing."""
    betas: dict[str, float] = {}
    bench = returns_df[benchmark] if benchmark in returns_df.columns else None
    bench_var = float(bench.var()) if bench is not None and len(returns_df) >= 20 else 0.0
    for symbol in symbols:
        if bench is None or bench_var == 0 or symbol not in returns_df.columns:
            betas[symbol] = 1.0
        else:
            betas[symbol] = round(float(returns_df[symbol].cov(bench) / bench_var), 4)
    return betas


def stress_test(positions: list[dict], betas: dict[str, float],
                scenario: str | None = None,
                custom_shock_pct: float | None = None) -> dict:
    """
    Apply one scenario (or a custom index shock, in percent) to the portfolio.
    positions: [{symbol, market_value}]. Returns per-position and total impact.
    """
    if scenario is not None:
        if scenario not in SCENARIOS:
            raise KeyError(f"Unknown scenario '{scenario}'. Available: {sorted(SCENARIOS)}")
        shock_pct = SCENARIOS[scenario]["shock_pct"]
        description = SCENARIOS[scenario]["description"]
    elif custom_shock_pct is not None:
        shock_pct = float(custom_shock_pct)
        description = f"Custom index shock ({shock_pct:+.1f}%)"
        scenario = "custom"
    else:
        raise ValueError("Provide a scenario name or custom_shock_pct")

    shock = shock_pct / 100
    total_value = sum(p.get("market_value") or 0 for p in positions)
    impacts = []
    total_loss = 0.0
    for p in positions:
        value = p.get("market_value") or 0.0
        beta = betas.get(p["symbol"], 1.0)
        loss = value * beta * shock
        total_loss += loss
        impacts.append({
            "symbol": p["symbol"],
            "market_value": round(value, 2),
            "beta": beta,
            "pnl": round(loss, 2),
            "pnl_pct": round(beta * shock * 100, 2),
        })

    return {
        "scenario": scenario,
        "description": description,
        "index_shock_pct": shock_pct,
        "portfolio_value": round(total_value, 2),
        "portfolio_pnl": round(total_loss, 2),
        "portfolio_pnl_pct": round(total_loss / total_value * 100, 2) if total_value else 0.0,
        "positions": sorted(impacts, key=lambda x: x["pnl"]),
        "model": "beta-scaled index shock (no per-name factor model)",
    }
