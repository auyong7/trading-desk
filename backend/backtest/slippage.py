"""
Backtest configuration and the market-impact slippage model.

Slippage tiers follow master plan §7.3: illiquid names get materially worse
fills. Tier is classified from 20-day average daily dollar volume — market cap
isn't stored in the platform, and traded dollar volume is the quantity that
actually drives impact.
"""
from dataclasses import dataclass

import pandas as pd

# avg daily dollar volume lower bound → tier (checked in order)
_TIER_BOUNDS = [
    (500_000_000, "mega_cap"),
    (100_000_000, "large_cap"),
    (20_000_000, "mid_cap"),
    (2_000_000, "small_cap"),
    (0, "micro_cap"),
]

SLIPPAGE_TABLE = {
    "mega_cap": 0.001,
    "large_cap": 0.002,
    "mid_cap": 0.005,
    "small_cap": 0.015,
    "micro_cap": 0.030,
}


@dataclass
class BacktestConfig:
    """Master plan §7.4 configuration template defaults."""
    initial_capital: float = 100_000.0
    position_size: float = 0.05      # fraction of equity per trade
    max_positions: int = 10
    commission: float = 0.001        # 0.1% per side
    slippage: float = 0.002          # flat per-side slippage when tiers disabled
    stop_loss_pct: float = 0.07      # 7% hard stop
    take_profit_pct: float = 0.20    # 20% take profit
    use_tier_slippage: bool = True   # classify per symbol by liquidity
    risk_free_pct: float = 0.0       # yearly rate that Sharpe and Sortino subtract


def liquidity_tier(avg_dollar_volume: float) -> str:
    for bound, tier in _TIER_BOUNDS:
        if avg_dollar_volume >= bound:
            return tier
    return "micro_cap"


def slippage_series(df: pd.DataFrame, config: BacktestConfig) -> pd.Series:
    """Per-bar slippage: liquidity tier from the average dollar volume of the
    20 bars before it (the bar's own volume isn't known when it fills)."""
    if not config.use_tier_slippage:
        return pd.Series(config.slippage, index=df.index)
    dollar_volume = (df["close"] * df["volume"]).rolling(20, min_periods=1).mean().shift(1)
    return dollar_volume.map(lambda v: SLIPPAGE_TABLE[liquidity_tier(v)])
