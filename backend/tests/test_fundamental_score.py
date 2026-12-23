

def test_perfect_metrics_scores_near_100():
    from analysis.fundamental_score import score_fundamentals
    record = {
        "eps_beat_pct": 15.0,      # max beat
        "gross_margin": 0.80,       # max
        "operating_margin": 0.35,   # max
        "pe_ratio": 10.0,           # best (low P/E)
        "ev_ebitda": 5.0,           # best (low EV/EBITDA)
        "debt_to_equity": 0.0,      # best (no debt)
    }
    score = score_fundamentals(record)
    assert score >= 95.0


def test_terrible_metrics_scores_near_0():
    from analysis.fundamental_score import score_fundamentals
    record = {
        "eps_beat_pct": -10.0,     # max miss
        "gross_margin": 0.0,        # no margin
        "operating_margin": -0.05,  # loss
        "pe_ratio": 40.0,           # expensive
        "ev_ebitda": 30.0,          # expensive
        "debt_to_equity": 3.0,      # highly levered
    }
    score = score_fundamentals(record)
    assert score <= 5.0


def test_empty_record_returns_50():
    from analysis.fundamental_score import score_fundamentals
    assert score_fundamentals({}) == 50.0


def test_none_values_return_50():
    from analysis.fundamental_score import score_fundamentals
    record = {"eps_beat_pct": None, "gross_margin": None}
    assert score_fundamentals(record) == 50.0


def test_partial_record_uses_available_fields():
    from analysis.fundamental_score import score_fundamentals
    # Only EPS beat — perfect value should return high score
    record = {"eps_beat_pct": 15.0}
    score = score_fundamentals(record)
    assert score == 100.0


def test_score_is_clipped_to_0_100():
    from analysis.fundamental_score import score_fundamentals
    # Extreme values should be clipped, not produce out-of-range scores
    record = {"eps_beat_pct": 999.0, "pe_ratio": -999.0}
    score = score_fundamentals(record)
    assert 0.0 <= score <= 100.0


def test_decimal_inputs_work():
    from decimal import Decimal

    from analysis.fundamental_score import score_fundamentals
    record = {"eps_beat_pct": Decimal("5.0"), "gross_margin": Decimal("0.45")}
    score = score_fundamentals(record)
    assert 0.0 <= score <= 100.0


def test_eps_beat_is_a_percent():
    """External audit DQ-2: the beat is stored as a percent but was scored as a
    fraction, so a 0.2% beat got the top score."""
    from analysis.fundamental_score import score_fundamentals
    assert score_fundamentals({"eps_beat_pct": 0.2}) == 40.8


def test_negative_multiples_do_not_count_as_cheap():
    """A loss-maker's P/E is negative (INTC: -24.9), which is not a bargain."""
    from analysis.fundamental_score import score_fundamentals
    base = {"gross_margin": 0.40}
    assert score_fundamentals({**base, "pe_ratio": -24.9, "ev_ebitda": -3.0}) == score_fundamentals(base)
