"""Position sizing math (fixed fractional + Kelly)."""
import pytest

from execution.sizing import fixed_fractional, kelly_fraction, kelly_size


def test_fixed_fractional_master_plan_example():
    # 100k portfolio, 2% risk = $2000; entry 100, stop 95 → $5 risk/share → 400 shares
    # cap: 10% of 100k / 100 = 100 shares → capped at 100
    assert fixed_fractional(100_000, 100.0, 95.0) == 100


def test_fixed_fractional_wide_stop_under_cap():
    # $2000 risk / $20 stop distance = 100 shares; cap 10% → 100k*0.1/200 = 50
    assert fixed_fractional(100_000, 200.0, 180.0) == 50
    # narrower portfolio risk keeps it under the cap
    assert fixed_fractional(100_000, 200.0, 150.0, risk_per_trade_pct=0.01) == 20


def test_fixed_fractional_degenerate_inputs():
    assert fixed_fractional(0, 100, 95) == 0
    assert fixed_fractional(100_000, 100, 100) == 0   # zero stop distance
    assert fixed_fractional(100_000, 0, 95) == 0


def test_kelly_fraction():
    # W=0.6, R=2 → f* = 0.6 - 0.4/2 = 0.4
    assert kelly_fraction(0.6, 200.0, 100.0) == pytest.approx(0.4)
    # negative edge floors at 0
    assert kelly_fraction(0.3, 100.0, 100.0) == 0.0
    # cap applies
    assert kelly_fraction(0.9, 500.0, 100.0, cap=0.5) == 0.5


def test_kelly_fraction_invalid_inputs():
    assert kelly_fraction(0.0, 100, 100) == 0.0
    assert kelly_fraction(1.0, 100, 100) == 0.0
    assert kelly_fraction(0.5, 0, 100) == 0.0


def test_kelly_size_respects_position_cap():
    # kelly 0.4 but max_position_pct 0.10 → 100k*0.1/100 = 100 shares
    assert kelly_size(100_000, 100.0, 0.6, 200.0, 100.0, max_position_pct=0.10) == 100
