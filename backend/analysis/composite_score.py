_WEIGHTS = {"technical": 0.40, "fundamental": 0.30, "sentiment": 0.30}

_REGIME_MULTIPLIERS = {
    "TRENDING_BULL": 1.00,
    "RANGE_BOUND": 0.85,
    "HIGH_VOLATILITY": 0.75,
    "TRENDING_BEAR": 0.70,
}


def compute_composite_score(
    technical: float | None,
    fundamental: float | None,
    sentiment: float | None = None,
    regime: str = "RANGE_BOUND",
) -> float:
    """
    Compute a 0–100 composite bull/bear score.

    Weights: technical 40%, fundamental 30%, sentiment 30%.
    Sentiment defaults to 50.0 (neutral) if None.
    Missing technical or fundamental are excluded and weights are redistributed.

    Regime multiplier adjusts deviation from 50 (neutral):
      TRENDING_BULL  = 1.00 (no adjustment)
      RANGE_BOUND    = 0.85 (15% pull toward neutral)
      HIGH_VOLATILITY = 0.75 (25% pull toward neutral)
      TRENDING_BEAR  = 0.70 (30% pull toward neutral)

    Returns 50.0 if no technical or fundamental data is available.
    """
    components: dict[str, float] = {}
    if technical is not None:
        components["technical"] = float(technical)
    if fundamental is not None:
        components["fundamental"] = float(fundamental)
    # Sentiment always present (defaults to neutral)
    components["sentiment"] = float(sentiment) if sentiment is not None else 50.0

    if "technical" not in components and "fundamental" not in components:
        return 50.0

    total_weight = sum(_WEIGHTS[k] for k in components if k in _WEIGHTS)
    if total_weight == 0:
        return 50.0

    base_score = sum(components[k] * _WEIGHTS[k] for k in components if k in _WEIGHTS) / total_weight
    multiplier = _REGIME_MULTIPLIERS.get(regime, 0.85)
    adjusted = 50.0 + (base_score - 50.0) * multiplier
    return round(max(0.0, min(100.0, adjusted)), 2)


def aggregate_sentiment(rows: list[tuple[str, float]]) -> float | None:
    """
    Collapse sentiment table rows into the 0–100 sentiment component.

    rows: (source, score) pairs; all ingest sources (polygon_news, apewisdom,
    alpha_vantage_news, marketaux_news, options_flow) persist scores
    normalized to 0..1.
    Each source is averaged first, then sources are equal-weighted, so a
    chatty source can't drown out a sparse one. Returns None when there are
    no rows (composite falls back to neutral 50).
    """
    by_source: dict[str, list[float]] = {}
    for source, score in rows:
        if score is not None:
            by_source.setdefault(source, []).append(float(score))
    if not by_source:
        return None
    source_means = [sum(v) / len(v) for v in by_source.values()]
    value = sum(source_means) / len(source_means) * 100.0
    return round(max(0.0, min(100.0, value)), 2)
