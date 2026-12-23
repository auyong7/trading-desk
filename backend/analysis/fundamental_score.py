def score_fundamentals(record: dict, valuation: float | None = None) -> float:
    """
    Score a fundamentals record on a 0–100 scale.

    record keys (all optional): eps_beat_pct, gross_margin, operating_margin,
    pe_ratio, ev_ebitda, debt_to_equity.

    `valuation` (0–100, from analysis.valuation.valuation_score) joins the
    weighted mix at 30% when provided (§5.2 "valuation vs intrinsic value").

    Scoring ranges:
      eps_beat_pct:     -10.0  (worst) → 15.0  (best), in percent
      gross_margin:       0.00 (worst) → 0.80 (best)
      operating_margin:  -0.05 (worst) → 0.35 (best)
      pe_ratio:          40.0  (worst) → 10.0  (best, lower is better)
      ev_ebitda:         30.0  (worst) →  5.0  (best, lower is better)
      debt_to_equity:     3.0  (worst) →  0.0  (best, lower is better)

    A zero or negative pe_ratio or ev_ebitda (a loss) is left out: it is not
    a cheap multiple, and the margins already score the loss.

    Returns 50.0 when no usable fields are present.
    """

    def _norm(v, lo, hi) -> float:
        return max(0.0, min(1.0, (float(v) - lo) / (hi - lo)))

    def _norm_inv(v, worst, best) -> float:
        return max(0.0, min(1.0, (worst - float(v)) / (worst - best)))

    components: list[tuple[float, float]] = []  # (score_0_to_1, weight)

    v = record.get("eps_beat_pct")
    if v is not None:
        components.append((_norm(v, -10.0, 15.0), 0.25))

    v = record.get("gross_margin")
    if v is not None:
        components.append((_norm(v, 0.0, 0.80), 0.20))

    v = record.get("operating_margin")
    if v is not None:
        components.append((_norm(v, -0.05, 0.35), 0.20))

    v = record.get("pe_ratio")
    if v is not None and v > 0:
        components.append((_norm_inv(v, 40.0, 10.0), 0.15))

    v = record.get("ev_ebitda")
    if v is not None and v > 0:
        components.append((_norm_inv(v, 30.0, 5.0), 0.10))

    v = record.get("debt_to_equity")
    if v is not None:
        components.append((_norm_inv(v, 3.0, 0.0), 0.10))

    if valuation is not None:
        components.append((max(0.0, min(1.0, valuation / 100.0)), 0.30))

    if not components:
        return 50.0

    total_weight = sum(w for _, w in components)
    if total_weight == 0:
        return 50.0
    return round(100.0 * sum(s * w for s, w in components) / total_weight, 2)
