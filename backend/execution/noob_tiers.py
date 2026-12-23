"""
Noob-mode risk-tier knobs and deployed-capital cap check (master plan
noob-mode feature, task 2 of 6). Pure logic only, no DB/broker I/O — Task 3's
Celery task queries positions and calls into this module.

Unit convention — READ CAREFULLY, this package mixes two conventions:
- `risk_per_trade_pct` / `max_position_pct` below are FRACTIONS (0.02 = 2%),
  matching execution/sizing.py::fixed_fractional's kwargs of the same names.
  They are NOT the whole-number percentages used by execution/risk_gate.py's
  MAX_POSITION_PCT (10.0) or execution/circuit_breaker.py's
  DAILY_LOSS_LIMIT_PCT (3.0). max_position_pct here is clamped to never
  exceed risk_gate.MAX_POSITION_PCT once converted (10.0 / 100 == 0.10).
- `daily_loss_cooldown_pct` is a separate, standalone concept: a FRACTION of
  a noob-mode account's own `amount_usd` (e.g. -0.03 = -3% of amount_usd).
  It is NOT fed into fixed_fractional and is unrelated to circuit_breaker's
  platform-wide DAILY_LOSS_LIMIT_PCT.
"""

NOOB_TIERS = {
    "low": {
        "risk_per_trade_pct": 0.01,
        "max_position_pct": 0.05,
        "confidence_filter": {"High"},
        "max_concurrent_positions": 2,
        "daily_loss_cooldown_pct": -0.02,
    },
    "medium": {
        "risk_per_trade_pct": 0.02,
        "max_position_pct": 0.10,
        "confidence_filter": {"High", "Medium"},
        "max_concurrent_positions": 4,
        "daily_loss_cooldown_pct": -0.03,
    },
    "high": {
        "risk_per_trade_pct": 0.03,
        "max_position_pct": 0.10,  # clamped at the platform ceiling, not raised to 3%
        "confidence_filter": {"High", "Medium"},
        "max_concurrent_positions": 6,
        "daily_loss_cooldown_pct": -0.05,
    },
}


def get_tier(risk_tier: str) -> dict:
    """Look up the 5 risk knobs for a noob-mode risk tier. `risk_tier` must be
    one of NoobModeConfig.risk_tier's values: "low", "medium", or "high"."""
    try:
        return NOOB_TIERS[risk_tier]
    except KeyError:
        raise ValueError(f"unknown noob-mode risk tier: {risk_tier!r}") from None


def fits_under_cap(deployed_notional: float, amount_usd: float,
                   new_order_notional: float) -> bool:
    """Whether a new order fits under the noob-mode account's deployed-capital
    cap: True if `deployed_notional` (current open noob-mode positions'
    market value, summed by the caller) plus `new_order_notional` does not
    exceed `amount_usd`. Exactly at the cap fits."""
    return deployed_notional + new_order_notional <= amount_usd
