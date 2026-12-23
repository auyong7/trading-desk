"""
Portfolio risk math (master plan §10.1–10.3). Pure functions, no I/O.
All loss measures are returned as positive decimals (0.042 = 4.2% loss).
"""
from statistics import NormalDist

import numpy as np
import pandas as pd


def parametric_var(returns: np.ndarray, confidence: float = 0.95) -> float:
    """Parametric (normal) 1-day VaR from the mean/σ of daily returns."""
    returns = np.asarray(returns, dtype=float)
    if len(returns) < 2:
        return 0.0
    z = NormalDist().inv_cdf(confidence)
    var = -(returns.mean() - z * returns.std(ddof=1))
    return float(max(var, 0.0))


def historical_var(returns: np.ndarray, confidence: float = 0.95) -> float:
    """Historical-simulation VaR: the empirical (1-confidence) percentile loss."""
    returns = np.asarray(returns, dtype=float)
    if len(returns) < 2:
        return 0.0
    return float(max(-np.percentile(returns, (1 - confidence) * 100), 0.0))


def cvar(returns: np.ndarray, confidence: float = 0.95) -> float:
    """Expected Shortfall: average loss in the worst (1-confidence)% of days (§10.2)."""
    returns = np.asarray(returns, dtype=float)
    if len(returns) < 2:
        return 0.0
    var_threshold = np.percentile(returns, (1 - confidence) * 100)
    tail = returns[returns <= var_threshold]
    return float(max(-tail.mean(), 0.0)) if len(tail) else 0.0


def portfolio_return_series(returns_df: pd.DataFrame, weights: dict[str, float]) -> np.ndarray:
    """Weighted daily portfolio returns from a per-symbol returns frame."""
    usable = {s: w for s, w in weights.items() if s in returns_df.columns}
    if not usable or returns_df.empty:
        return np.array([])
    total = sum(usable.values())
    if total <= 0:
        return np.array([])
    series = sum(returns_df[s] * (w / total) for s, w in usable.items())
    return series.dropna().to_numpy()


def portfolio_beta(returns_df: pd.DataFrame, weights: dict[str, float],
                   benchmark: str = "SPY") -> float | None:
    """Value-weighted portfolio beta vs the benchmark column."""
    if benchmark not in returns_df.columns or len(returns_df) < 20:
        return None
    bench = returns_df[benchmark]
    bench_var = float(bench.var())
    if bench_var == 0:
        return None
    total = sum(w for s, w in weights.items() if s in returns_df.columns)
    if total <= 0:
        return None
    beta = 0.0
    for symbol, weight in weights.items():
        if symbol not in returns_df.columns:
            continue
        beta += (weight / total) * float(returns_df[symbol].cov(bench) / bench_var)
    return round(beta, 4)


def avg_pairwise_correlation(returns_df: pd.DataFrame, symbols: list[str]) -> float | None:
    """Average pairwise correlation across the held symbols (§10.1 correlation risk)."""
    held = [s for s in symbols if s in returns_df.columns]
    if len(held) < 2 or len(returns_df) < 20:
        return None
    corr = returns_df[held].corr().to_numpy()
    upper = corr[np.triu_indices(len(held), k=1)]
    upper = upper[~np.isnan(upper)]
    return round(float(upper.mean()), 4) if len(upper) else None


def liquidity_risk_pct(positions: list[dict], tiers: dict[str, str]) -> float:
    """% of portfolio value in small/micro liquidity tiers (§10.1 liquidity risk)."""
    total = sum(p.get("market_value") or 0 for p in positions)
    if total <= 0:
        return 0.0
    illiquid = sum(
        p.get("market_value") or 0
        for p in positions
        if tiers.get(p["symbol"], "micro_cap") in ("small_cap", "micro_cap")
    )
    return round(illiquid / total * 100, 2)


def sector_concentration(positions: list[dict], sectors: dict[str, str],
                         total_value: float | None = None) -> tuple[float, str]:
    """Largest mapped sector as % of portfolio value (§10.1) — pass equity as
    total_value to match the RiskGate's denominator; defaults to invested
    value. Unmapped positions are excluded from the rollup — a metadata gap is
    not concentration; callers surface the unmapped share in the metric note."""
    total = total_value or sum(p.get("market_value") or 0 for p in positions)
    if total <= 0:
        return 0.0, "none"
    by_sector: dict[str, float] = {}
    for p in positions:
        sector = sectors.get(p["symbol"])
        if sector is not None:
            by_sector[sector] = by_sector.get(sector, 0.0) + (p.get("market_value") or 0)
    if not by_sector:
        return 0.0, "none"
    top_sector = max(by_sector, key=lambda s: by_sector[s])
    return round(by_sector[top_sector] / total * 100, 2), top_sector


def earnings_exposure_pct(positions: list[dict], calendar: dict[str, str],
                          today, window_days: int = 7) -> float:
    """% of portfolio value reporting earnings within `window_days` (§10.1)."""
    from datetime import date as date_cls
    total = sum(p.get("market_value") or 0 for p in positions)
    if total <= 0:
        return 0.0
    exposed = 0.0
    for p in positions:
        raw = calendar.get(p["symbol"])
        if not raw:
            continue
        try:
            report = date_cls.fromisoformat(raw)
        except ValueError:
            continue
        if 0 <= (report - today).days <= window_days:
            exposed += p.get("market_value") or 0
    return round(exposed / total * 100, 2)


def portfolio_greeks(option_positions: list[dict]) -> dict:
    """
    Net portfolio Greeks (§10.3): Σ greek × multiplier × quantity per option
    position ({delta, gamma, theta, vega, multiplier?, quantity}).
    The platform is equity-only today, so this typically sums an empty list.
    """
    net = {"delta": 0.0, "gamma": 0.0, "theta": 0.0, "vega": 0.0}
    for p in option_positions:
        mult = float(p.get("multiplier") or 100)
        qty = float(p.get("quantity") or 0)
        for greek in net:
            value = p.get(greek)
            if value is not None:
                net[greek] += float(value) * mult * qty
    return {k: round(v, 4) for k, v in net.items()}
