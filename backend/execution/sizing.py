"""
Position sizing engine (master plan §8.3): fixed fractional risk-per-trade
sized by stop distance, plus a Kelly criterion variant. Pure math, no I/O.
"""


def fixed_fractional(portfolio_value: float, entry_price: float, stop_price: float,
                     risk_per_trade_pct: float = 0.02,
                     max_position_pct: float = 0.10) -> int:
    """
    Risk a fixed % of portfolio per trade, sized by stop distance, capped so
    no single position exceeds `max_position_pct` of the portfolio.
    """
    if portfolio_value <= 0 or entry_price <= 0:
        return 0
    stop_distance = abs(entry_price - stop_price)
    if stop_distance <= 0:
        return 0
    dollar_risk = portfolio_value * risk_per_trade_pct
    shares = int(dollar_risk / stop_distance)
    max_shares = int((portfolio_value * max_position_pct) / entry_price)
    return max(min(shares, max_shares), 0)


def kelly_fraction(win_rate: float, avg_win: float, avg_loss: float,
                   cap: float = 0.5) -> float:
    """
    Kelly criterion f* = W - (1-W)/R, R = avg_win/avg_loss.
    Returned as a fraction of capital, floored at 0 and capped (half-Kelly by
    default — full Kelly overbets badly when the edge estimate is noisy).
    """
    if not 0 < win_rate < 1 or avg_win <= 0 or avg_loss <= 0:
        return 0.0
    ratio = avg_win / avg_loss
    fraction = win_rate - (1 - win_rate) / ratio
    return round(max(0.0, min(fraction, cap)), 4)


def kelly_size(portfolio_value: float, entry_price: float, win_rate: float,
               avg_win: float, avg_loss: float, cap: float = 0.5,
               max_position_pct: float = 0.10) -> int:
    """Shares sized by the (capped) Kelly fraction, bounded by the position cap."""
    if portfolio_value <= 0 or entry_price <= 0:
        return 0
    fraction = min(kelly_fraction(win_rate, avg_win, avg_loss, cap), max_position_pct)
    return int((portfolio_value * fraction) / entry_price)
