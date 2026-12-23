"""Valuation models (§5.2 / audit roadmap P1-8)."""
import pytest

from analysis.fundamental_score import score_fundamentals
from analysis.valuation import (
    altman_z,
    dcf_per_share,
    graham_number,
    peg_ratio,
    valuation_score,
)


def test_dcf_discounts_growing_fcf():
    # $5 FCF/share, defaults (8% growth, 10% discount, 2.5% terminal)
    value = dcf_per_share(5.0)
    assert value is not None
    # terminal value dominates: intrinsic well above 5 years of raw FCF
    assert value > 5 * 5.0
    # higher discount rate → lower value
    assert dcf_per_share(5.0, discount=0.15) < value


def test_dcf_rejects_bad_inputs():
    assert dcf_per_share(None) is None
    assert dcf_per_share(-2.0) is None
    assert dcf_per_share(5.0, discount=0.02, terminal_growth=0.025) is None


def test_peg_ratio():
    assert peg_ratio(30.0, 15.0) == 2.0
    assert peg_ratio(12.0, 24.0) == 0.5
    assert peg_ratio(None, 10.0) is None
    assert peg_ratio(30.0, -5.0) is None


def test_graham_number():
    # sqrt(22.5 × 4 × 20) = sqrt(1800) ≈ 42.43
    assert graham_number(4.0, 20.0) == pytest.approx(42.43, abs=0.01)
    assert graham_number(-1.0, 20.0) is None


def test_altman_z_zones():
    healthy = altman_z(working_capital=30, retained_earnings=50, ebit=25,
                       total_assets=100, total_liabilities=40,
                       market_cap=200, sales=120)
    assert healthy > 2.99
    distressed = altman_z(working_capital=-10, retained_earnings=-20, ebit=-5,
                          total_assets=100, total_liabilities=90,
                          market_cap=10, sales=30)
    assert distressed < 1.81
    assert altman_z(1, 1, 1, 0, 1, 1, 1) is None


def test_valuation_score_cheap_vs_expensive():
    # cheap: strong FCF vs derived price, fast growth for its P/E
    cheap = valuation_score({"eps": 10.0, "pe_ratio": 8.0, "net_income": 1e9,
                             "free_cash_flow": 1.2e9, "revenue_yoy_pct": 25.0})
    # expensive: thin FCF, high P/E, slow growth
    rich = valuation_score({"eps": 2.0, "pe_ratio": 60.0, "net_income": 1e9,
                            "free_cash_flow": 2e8, "revenue_yoy_pct": 4.0})
    assert cheap is not None and rich is not None
    assert cheap > 60 > rich
    assert 0 <= rich <= 100


def test_valuation_score_none_without_inputs():
    assert valuation_score({}) is None
    assert valuation_score({"gross_margin": 0.5}) is None


def test_score_fundamentals_folds_in_valuation():
    record = {"gross_margin": 0.40, "operating_margin": 0.15}
    base = score_fundamentals(record)
    assert score_fundamentals(record, valuation=90.0) > base
    assert score_fundamentals(record, valuation=10.0) < base
