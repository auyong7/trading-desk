"""Risk math on hand-computed inputs."""
from datetime import date

import numpy as np
import pandas as pd
import pytest

from risk.metrics import (
    avg_pairwise_correlation,
    cvar,
    earnings_exposure_pct,
    historical_var,
    liquidity_risk_pct,
    parametric_var,
    portfolio_beta,
    portfolio_greeks,
    portfolio_return_series,
)


def test_historical_var_matches_normal_quantile():
    # large normal sample: the empirical 5% loss quantile ≈ 1.645σ
    rng = np.random.default_rng(0)
    returns = rng.normal(0, 0.01, 50_000)
    assert historical_var(returns, 0.95) == pytest.approx(0.01645, abs=0.001)


def test_cvar_is_the_tail_mean():
    # 100 returns: 95 zeros and 5 losses → the worst-5% tail is the losses
    returns = np.array([0.0] * 95 + [-0.01, -0.02, -0.03, -0.04, -0.10])
    # CVaR = mean of the worst 5%: (0.01+0.02+0.03+0.04+0.10)/5 = 0.04
    assert cvar(returns, 0.95) == pytest.approx(0.04, abs=1e-3)
    # CVaR always ≥ VaR (severity beyond the quantile)
    assert cvar(returns, 0.95) >= historical_var(returns, 0.95)


def test_parametric_var_scales_with_volatility():
    rng = np.random.default_rng(1)
    calm = rng.normal(0, 0.005, 500)
    wild = rng.normal(0, 0.03, 500)
    assert parametric_var(wild) > parametric_var(calm) * 3


def test_var_functions_safe_on_tiny_input():
    assert parametric_var(np.array([0.01])) == 0.0
    assert historical_var(np.array([])) == 0.0
    assert cvar(np.array([])) == 0.0


def test_portfolio_return_series_weights():
    df = pd.DataFrame({"A": [0.01, 0.02], "B": [0.03, 0.04]})
    series = portfolio_return_series(df, {"A": 3000, "B": 1000})
    # 75/25 blend: day1 = 0.75*0.01 + 0.25*0.03 = 0.015
    assert series[0] == pytest.approx(0.015)


def test_portfolio_beta_known_multiplier():
    rng = np.random.default_rng(2)
    spy = rng.normal(0.001, 0.01, 100)
    df = pd.DataFrame({"SPY": spy, "HOT": spy * 2.0})  # beta exactly 2
    assert portfolio_beta(df, {"HOT": 10_000}) == pytest.approx(2.0, abs=0.01)
    # 50/50 with SPY itself (beta 1) → 1.5
    assert portfolio_beta(df, {"HOT": 5_000, "SPY": 5_000}) == pytest.approx(1.5, abs=0.01)


def test_avg_pairwise_correlation():
    rng = np.random.default_rng(3)
    base = rng.normal(0, 0.01, 100)
    df = pd.DataFrame({"A": base, "B": base * 1.5, "C": rng.normal(0, 0.01, 100)})
    high = avg_pairwise_correlation(df[["A", "B"]], ["A", "B"])
    mixed = avg_pairwise_correlation(df, ["A", "B", "C"])
    assert high == pytest.approx(1.0, abs=0.01)
    assert mixed < high
    assert avg_pairwise_correlation(df, ["A"]) is None  # need ≥2 holdings


def test_liquidity_risk_pct():
    positions = [
        {"symbol": "BIG", "market_value": 8000},
        {"symbol": "TINY", "market_value": 2000},
    ]
    tiers = {"BIG": "mega_cap", "TINY": "micro_cap"}
    assert liquidity_risk_pct(positions, tiers) == pytest.approx(20.0)
    assert liquidity_risk_pct([], {}) == 0.0


def test_earnings_exposure_pct():
    today = date(2026, 7, 10)
    positions = [
        {"symbol": "SOON", "market_value": 3000},
        {"symbol": "LATER", "market_value": 7000},
    ]
    calendar = {"SOON": "2026-07-14", "LATER": "2026-09-01"}
    assert earnings_exposure_pct(positions, calendar, today) == pytest.approx(30.0)
    assert earnings_exposure_pct(positions, {}, today) == 0.0


def test_portfolio_greeks():
    options = [
        {"delta": 0.5, "gamma": 0.02, "theta": -0.05, "vega": 0.10,
         "multiplier": 100, "quantity": 2},
        {"delta": -0.3, "gamma": 0.01, "theta": -0.02, "vega": 0.05,
         "multiplier": 100, "quantity": 1},
    ]
    greeks = portfolio_greeks(options)
    assert greeks["delta"] == pytest.approx(0.5 * 100 * 2 - 0.3 * 100)
    assert greeks["theta"] == pytest.approx(-0.05 * 100 * 2 - 0.02 * 100)
    assert portfolio_greeks([]) == {"delta": 0.0, "gamma": 0.0, "theta": 0.0, "vega": 0.0}
