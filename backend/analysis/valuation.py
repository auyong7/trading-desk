"""
Valuation models (master plan §5.2): DCF, PEG, Graham Number, Altman Z-Score.

All pure math. `valuation_score` combines whichever models the fundamentals
row can feed into a 0–100 component consumed by score_fundamentals. With the
current ingestion, DCF and PEG are computable (price and share count are
derived from pe_ratio × eps and net_income / eps); Graham and Altman Z
activate once book-value / balance-sheet fields are ingested.
"""


def dcf_per_share(fcf_per_share: float, growth: float = 0.08,
                  terminal_growth: float = 0.025, discount: float = 0.10,
                  years: int = 5) -> float | None:
    """5-year FCF projection + Gordon terminal value, discounted at WACC."""
    if fcf_per_share is None or fcf_per_share <= 0 or discount <= terminal_growth:
        return None
    value = 0.0
    fcf = fcf_per_share
    for t in range(1, years + 1):
        fcf *= (1 + growth)
        value += fcf / (1 + discount) ** t
    terminal = fcf * (1 + terminal_growth) / (discount - terminal_growth)
    value += terminal / (1 + discount) ** years
    return round(value, 2)


def peg_ratio(pe: float | None, growth_pct: float | None) -> float | None:
    """PEG = P/E ÷ growth rate (in %). ~1.0 fair, <1 cheap for the growth."""
    if pe is None or growth_pct is None or pe <= 0 or growth_pct <= 0:
        return None
    return round(pe / growth_pct, 2)


def graham_number(eps: float, book_value_per_share: float) -> float | None:
    """Conservative intrinsic value: sqrt(22.5 × EPS × BVPS)."""
    if eps is None or book_value_per_share is None or eps <= 0 or book_value_per_share <= 0:
        return None
    return round((22.5 * eps * book_value_per_share) ** 0.5, 2)


def altman_z(working_capital: float, retained_earnings: float, ebit: float,
             total_assets: float, total_liabilities: float,
             market_cap: float, sales: float) -> float | None:
    """Altman Z-Score (public manufacturer form). >2.99 safe, <1.81 distress."""
    values = [working_capital, retained_earnings, ebit, total_assets,
              total_liabilities, market_cap, sales]
    if any(v is None for v in values) or total_assets <= 0 or total_liabilities <= 0:
        return None
    z = (1.2 * working_capital / total_assets
         + 1.4 * retained_earnings / total_assets
         + 3.3 * ebit / total_assets
         + 0.6 * market_cap / total_liabilities
         + 1.0 * sales / total_assets)
    return round(z, 2)


def _derived_share_stats(record: dict) -> tuple[float, float] | None:
    """(price, fcf_per_share) derived from pe_ratio×eps and net_income/eps."""
    eps = record.get("eps")
    pe = record.get("pe_ratio")
    net_income = record.get("net_income")
    fcf = record.get("free_cash_flow")
    if not eps or not pe or not net_income or fcf is None:
        return None
    eps, pe, net_income, fcf = float(eps), float(pe), float(net_income), float(fcf)
    if eps <= 0 or pe <= 0 or net_income <= 0:
        return None
    shares = net_income / eps
    if shares <= 0:
        return None
    return pe * eps, fcf / shares


def valuation_score(record: dict) -> float | None:
    """
    0–100 valuation component from whichever models have inputs.

    record: a fundamentals row dict, optionally with `revenue_yoy_pct`
    (computed by the caller from the year-ago row). Returns None when no
    model is computable — the fundamental score then runs ratio-only.
    """
    parts: list[tuple[float, float]] = []  # (score 0..1, weight)

    # DCF upside: intrinsic vs derived price. -50% ↔ +100% upside → 0..1
    stats = _derived_share_stats(record)
    if stats is not None:
        price, fcf_ps = stats
        intrinsic = dcf_per_share(fcf_ps)
        if intrinsic is not None and price > 0:
            upside = (intrinsic - price) / price
            parts.append((max(0.0, min(1.0, (upside + 0.5) / 1.5)), 0.6))

    # PEG: 3.0 (expensive) → 0.5 (cheap for growth) mapped onto 0..1
    peg = peg_ratio(record.get("pe_ratio") and float(record["pe_ratio"]),
                    record.get("revenue_yoy_pct"))
    if peg is not None:
        parts.append((max(0.0, min(1.0, (3.0 - peg) / 2.5)), 0.4))

    if not parts:
        return None
    total = sum(w for _, w in parts)
    return round(100.0 * sum(s * w for s, w in parts) / total, 2)
