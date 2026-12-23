

def test_all_inputs_bull_scenario():
    from analysis.composite_score import compute_composite_score
    score = compute_composite_score(
        technical=85.0,
        fundamental=80.0,
        sentiment=75.0,
        regime="TRENDING_BULL",
    )
    assert score > 70.0
    assert score <= 100.0


def test_bear_regime_reduces_score():
    from analysis.composite_score import compute_composite_score
    bull_score = compute_composite_score(80.0, 80.0, 80.0, regime="TRENDING_BULL")
    bear_score = compute_composite_score(80.0, 80.0, 80.0, regime="TRENDING_BEAR")
    assert bear_score < bull_score


def test_high_volatility_dampens_score():
    from analysis.composite_score import compute_composite_score
    bull_score = compute_composite_score(80.0, 80.0, 80.0, regime="TRENDING_BULL")
    vol_score = compute_composite_score(80.0, 80.0, 80.0, regime="HIGH_VOLATILITY")
    assert vol_score < bull_score


def test_missing_sentiment_defaults_to_neutral():
    from analysis.composite_score import compute_composite_score
    score_with = compute_composite_score(70.0, 70.0, 50.0, regime="RANGE_BOUND")
    score_without = compute_composite_score(70.0, 70.0, None, regime="RANGE_BOUND")
    assert score_with == score_without  # None sentiment → 50 neutral, same result


def test_missing_technical_excluded_from_average():
    from analysis.composite_score import compute_composite_score
    score = compute_composite_score(None, 80.0, 70.0, regime="TRENDING_BULL")
    assert 0.0 <= score <= 100.0
    # Without technical (40% weight), fundamental + sentiment carry the score
    # Both are above 50, so result should be above 50
    assert score > 50.0


def test_all_none_returns_50():
    from analysis.composite_score import compute_composite_score
    score = compute_composite_score(None, None, None, regime="TRENDING_BULL")
    assert score == 50.0


def test_score_clipped_to_0_100():
    from analysis.composite_score import compute_composite_score
    score = compute_composite_score(100.0, 100.0, 100.0, regime="TRENDING_BULL")
    assert 0.0 <= score <= 100.0


def test_low_score_in_bear_stays_low():
    from analysis.composite_score import compute_composite_score
    score = compute_composite_score(20.0, 20.0, 20.0, regime="TRENDING_BEAR")
    # Bearish stock in bear market should score < 50
    assert score < 50.0


def test_default_regime_is_range_bound():
    from analysis.composite_score import compute_composite_score
    score_explicit = compute_composite_score(70.0, 70.0, 70.0, regime="RANGE_BOUND")
    score_default = compute_composite_score(70.0, 70.0, 70.0)
    assert score_explicit == score_default


# ─── sentiment aggregation (audit roadmap P1-9) ──────────────────────────────

def test_aggregate_sentiment_equal_weights_sources():
    from analysis.composite_score import aggregate_sentiment
    rows = [("polygon_news", 0.8), ("polygon_news", 0.6),   # mean 0.7
            ("apewisdom", 0.2),                             # mean 0.2
            ("options_flow", 0.5)]                          # mean 0.5
    # (0.7 + 0.2 + 0.5) / 3 = 0.4667 → 46.67
    assert aggregate_sentiment(rows) == 46.67


def test_aggregate_sentiment_empty_returns_none():
    from analysis.composite_score import aggregate_sentiment
    assert aggregate_sentiment([]) is None
    assert aggregate_sentiment([("polygon_news", None)]) is None


def test_aggregate_sentiment_clamped_to_0_100():
    from analysis.composite_score import aggregate_sentiment
    assert aggregate_sentiment([("apewisdom", 1.4)]) == 100.0
