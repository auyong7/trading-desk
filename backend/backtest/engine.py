"""
Daily portfolio backtesting engine.

Execution model (no look-ahead):
  - Strategy signals are computed on bar close t and filled at bar t+1's open,
    with slippage per symbol and day and commission applied on both sides.
  - While a position is open, the stop loss and take profit are checked
    against each bar's low/high, from the entry bar on. A gap through the
    level fills at the open. If one bar reaches both, the stop counts.
  - Position sizing is fixed-fractional (`position_size` × current equity),
    bounded by `max_positions` and available cash.
  - Open positions at the end of data are closed at the final close
    (exit_reason "end_of_data") so metrics reflect realized results.
"""
from dataclasses import dataclass, field

import pandas as pd

from backtest.slippage import BacktestConfig, slippage_series


@dataclass
class BacktestResult:
    equity_curve: pd.Series          # daily mark-to-market portfolio value
    trades: list[dict]               # closed trades
    config: BacktestConfig
    params: dict = field(default_factory=dict)
    strategy: str = ""


def _close_position(pos: dict, exit_date, exit_price: float, reason: str,
                    commission: float) -> tuple[dict, float]:
    proceeds = pos["shares"] * exit_price * (1 - commission)
    cost = pos["shares"] * pos["entry_price"] * (1 + commission)
    pnl = proceeds - cost
    trade = {
        "symbol": pos["symbol"],
        "entry_date": pos["entry_date"],
        "exit_date": exit_date,
        "entry_price": round(pos["entry_price"], 4),
        "exit_price": round(exit_price, 4),
        "shares": pos["shares"],
        "pnl": round(pnl, 2),
        "pnl_pct": round(pnl / cost * 100, 4) if cost else 0.0,
        "holding_days": (exit_date - pos["entry_date"]).days,
        "exit_reason": reason,
    }
    return trade, proceeds


def _bar_exit(bar, pos: dict, slip: float) -> tuple[float, str] | None:
    """Exit price and reason if the bar reaches the stop or the target."""
    if bar["low"] <= pos["stop"]:
        # gap below the stop fills at the open
        return min(bar["open"], pos["stop"]) * (1 - slip), "stop_loss"
    if bar["high"] >= pos["target"]:
        return max(bar["open"], pos["target"]) * (1 - slip), "take_profit"
    return None


def run_backtest(frames: dict[str, pd.DataFrame], strategy_fn, config: BacktestConfig,
                 params: dict | None = None, strategy_name: str = "",
                 trade_start: pd.Timestamp | None = None) -> BacktestResult:
    """Run a long/flat portfolio backtest of one strategy across symbols.
    Bars before `trade_start` only warm up the indicators."""
    params = params or {}

    signals: dict[str, tuple[pd.Series, pd.Series]] = {}
    slip: dict[str, pd.Series] = {}
    for symbol, df in frames.items():
        entries, exits = strategy_fn(df, **params)
        signals[symbol] = (entries.fillna(False).astype(bool),
                           exits.fillna(False).astype(bool))
        slip[symbol] = slippage_series(df, config)

    all_dates = sorted(set().union(*[df.index for df in frames.values()])) if frames else []
    if trade_start is not None:
        all_dates = [t for t in all_dates if t >= trade_start]

    cash = config.initial_capital
    positions: dict[str, dict] = {}
    entry_pending: set[str] = set()
    exit_pending: set[str] = set()
    trades: list[dict] = []
    equity_points: dict = {}

    for t in all_dates:
        # 1. process exits for open positions with a bar today
        for symbol in list(positions):
            df = frames[symbol]
            if t not in df.index:
                continue
            bar = df.loc[t]
            pos = positions[symbol]
            s = slip[symbol].loc[t]
            hit: tuple[float, str] | None
            hit = ((bar["open"] * (1 - s), "signal") if symbol in exit_pending
                   else _bar_exit(bar, pos, s))
            if hit is not None:
                trade, proceeds = _close_position(pos, t, *hit, config.commission)
                trades.append(trade)
                cash += proceeds
                del positions[symbol]
            exit_pending.discard(symbol)

        # 2. process pending entries at today's open
        # current equity for sizing: cash + open positions at last known close
        equity_now = cash + sum(
            p["shares"] * frames[sym]["close"].asof(t)
            for sym, p in positions.items()
        )
        for symbol in sorted(entry_pending):
            df = frames[symbol]
            if t not in df.index or symbol in positions:
                continue
            if len(positions) >= config.max_positions:
                break
            s = slip[symbol].loc[t]
            fill_price = df.loc[t, "open"] * (1 + s)
            budget = config.position_size * equity_now
            shares = int(budget / (fill_price * (1 + config.commission)))
            cost = shares * fill_price * (1 + config.commission)
            if shares <= 0 or cost > cash:
                continue
            cash -= cost
            positions[symbol] = {
                "symbol": symbol,
                "shares": shares,
                "entry_price": fill_price,
                "entry_date": t,
                "stop": fill_price * (1 - config.stop_loss_pct),
                "target": fill_price * (1 + config.take_profit_pct),
            }
        entry_pending.clear()

        # new positions can also be stopped out on their first bar; done after
        # all entries, because that cash wasn't there at the open
        for symbol, pos in list(positions.items()):
            if pos["entry_date"] != t:
                continue
            hit = _bar_exit(frames[symbol].loc[t], pos, slip[symbol].loc[t])
            if hit is not None:
                trade, proceeds = _close_position(pos, t, *hit, config.commission)
                trades.append(trade)
                cash += proceeds
                del positions[symbol]

        # 3. read today's close signals → orders for the next bar
        for symbol, (entries, exits) in signals.items():
            if t not in entries.index:
                continue
            if entries.loc[t] and symbol not in positions:
                entry_pending.add(symbol)
            if exits.loc[t] and symbol in positions:
                exit_pending.add(symbol)

        # 4. mark to market
        equity_points[t] = cash + sum(
            p["shares"] * frames[sym]["close"].asof(t)
            for sym, p in positions.items()
        )

    # close whatever is still open at the final available close
    for symbol in list(positions):
        df = frames[symbol]
        last_t = df.index[-1]
        pos = positions.pop(symbol)
        exit_price = df["close"].iloc[-1] * (1 - slip[symbol].iloc[-1])
        trade, proceeds = _close_position(pos, last_t, exit_price, "end_of_data",
                                          config.commission)
        trades.append(trade)
        cash += proceeds
    if all_dates:
        equity_points[all_dates[-1]] = cash

    equity_curve = pd.Series(equity_points, dtype=float).sort_index()
    return BacktestResult(equity_curve=equity_curve, trades=trades, config=config,
                          params=params, strategy=strategy_name)
