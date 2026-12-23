"""Stress-test engine arithmetic."""
import numpy as np
import pandas as pd
import pytest

from risk.stress import SCENARIOS, position_betas, stress_test

POSITIONS = [
    {"symbol": "AAPL", "market_value": 10_000.0},
    {"symbol": "HIBETA", "market_value": 5_000.0},
]
BETAS = {"AAPL": 1.0, "HIBETA": 2.0}


def test_scenarios_defined():
    assert set(SCENARIOS) == {"2008_financial_crisis", "2020_covid_crash",
                              "2022_rate_hike_cycle", "2000_dotcom_bust"}


def test_covid_scenario_arithmetic():
    result = stress_test(POSITIONS, BETAS, scenario="2020_covid_crash")
    # AAPL: 10k * 1.0 * -34% = -3400; HIBETA: 5k * 2.0 * -34% = -3400
    assert result["portfolio_pnl"] == pytest.approx(-6800.0)
    assert result["portfolio_pnl_pct"] == pytest.approx(-6800 / 15000 * 100, abs=0.01)
    worst = result["positions"][0]
    assert worst["pnl"] == pytest.approx(-3400.0)


def test_custom_scenario():
    result = stress_test(POSITIONS, BETAS, custom_shock_pct=-10.0)
    assert result["scenario"] == "custom"
    assert result["portfolio_pnl"] == pytest.approx(-(10_000 * 0.1 + 5_000 * 2 * 0.1))


def test_unknown_scenario_and_missing_args():
    with pytest.raises(KeyError):
        stress_test(POSITIONS, BETAS, scenario="1929")
    with pytest.raises(ValueError):
        stress_test(POSITIONS, BETAS)


def test_position_betas_defaults_to_one_without_history():
    betas = position_betas(pd.DataFrame(), ["AAPL"])
    assert betas == {"AAPL": 1.0}


def test_position_betas_known_multiplier():
    rng = np.random.default_rng(4)
    spy = rng.normal(0.001, 0.01, 100)
    df = pd.DataFrame({"SPY": spy, "X2": spy * 2})
    betas = position_betas(df, ["X2", "MISSING"])
    assert betas["X2"] == pytest.approx(2.0, abs=0.01)
    assert betas["MISSING"] == 1.0
