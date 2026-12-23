"""
Performance analytics (master plan §11.2): overall stats, P&L sliced across
every dimension, rolling metrics from the Phase 7 equity-snapshot series, and
the edge-identification report. Pure functions over trade dicts.
"""
from typing import Any

import numpy as np
import pandas as pd

TRADING_DAYS = 252

DIMENSIONS = ["strategy", "exit_reason", "symbol", "cap_tier", "market_regime",
              "holding_bucket", "entry_session", "day_of_week", "sector"]

EDGE_MIN_TRADES = 5
EDGE_WIN_RATE_DELTA = 15.0  # percentage points vs the base rate


def _bucket(trade: dict, dimension: str) -> str:
    if dimension == "holding_bucket":
        days = trade.get("holding_days") or 0
        return "day (<2d)" if days < 2 else "swing (2-15d)" if days <= 15 else "position (>15d)"
    if dimension == "entry_session":
        entry = trade.get("entry_date")
        hour = entry.hour if entry is not None and hasattr(entry, "hour") else 12
        return "morning" if hour < 12 else "afternoon"
    if dimension == "day_of_week":
        entry = trade.get("entry_date")
        return entry.strftime("%A") if entry is not None and hasattr(entry, "strftime") else "unknown"
    return str(trade.get(dimension) or "unknown")


def overall_stats(trades: list[dict]) -> dict:
    """Win rate, average win/loss, profit factor, expectancy, totals."""
    stats = {"num_trades": len(trades), "total_pnl": 0.0, "win_rate_pct": 0.0,
             "avg_win": 0.0, "avg_loss": 0.0, "profit_factor": 0.0,
             "expectancy": 0.0, "avg_holding_days": 0.0}
    if not trades:
        return stats
    pnls = np.array([float(t["realized_pnl"]) for t in trades])
    wins, losses = pnls[pnls > 0], pnls[pnls <= 0]
    stats["total_pnl"] = round(float(pnls.sum()), 2)
    stats["win_rate_pct"] = round(len(wins) / len(pnls) * 100, 2)
    stats["avg_win"] = round(float(wins.mean()), 2) if len(wins) else 0.0
    stats["avg_loss"] = round(float(losses.mean()), 2) if len(losses) else 0.0
    gross_loss = abs(losses.sum())
    stats["profit_factor"] = (round(float(wins.sum() / gross_loss), 4)
                              if gross_loss > 0 else 999.0 if wins.sum() > 0 else 0.0)
    stats["expectancy"] = round(float(pnls.mean()), 2)  # expected $ per trade
    stats["avg_holding_days"] = round(
        float(np.mean([t.get("holding_days") or 0 for t in trades])), 2)
    return stats


def slice_pnl(trades: list[dict], dimension: str) -> list[dict]:
    """Per-bucket stats for one §11.2 dimension, sorted by total P&L."""
    if dimension not in DIMENSIONS:
        raise KeyError(f"Unknown dimension '{dimension}'. Available: {DIMENSIONS}")
    buckets: dict[str, list[dict]] = {}
    for trade in trades:
        buckets.setdefault(_bucket(trade, dimension), []).append(trade)
    rows = [{"bucket": name, **overall_stats(group)} for name, group in buckets.items()]
    return sorted(rows, key=lambda r: r["total_pnl"], reverse=True)


def rolling_performance(points: list[dict], windows: list[int] | None = None,
                        risk_free_pct: float = 0.0) -> dict:
    """
    Rolling Sharpe/Sortino/Calmar + alpha/beta/information ratio vs SPY from
    the Phase 7 equity snapshots ([{time, equity, spy_close}], one+ per day).
    Sharpe and Sortino measure the return above `risk_free_pct` a year.
    Snapshots are resampled to daily closes before computing returns.
    """
    windows = windows or [63, 126, 252]
    result: dict = {"days": 0, "windows": {}, "alpha_pct": None, "beta": None,
                    "information_ratio": None}
    frame = pd.DataFrame([p for p in points if p.get("equity")])
    if len(frame) < 2:
        return result
    frame["time"] = pd.to_datetime(frame["time"])
    daily = frame.set_index("time").resample("1D").last().dropna(subset=["equity"])
    equity = daily["equity"].astype(float)
    returns = equity.pct_change().dropna()
    result["days"] = int(len(returns))
    if len(returns) < 2:
        return result

    spy = None
    if "spy_close" in daily.columns and daily["spy_close"].notna().sum() >= 3:
        spy = daily["spy_close"].astype(float).pct_change().dropna()
        aligned = pd.concat([returns, spy], axis=1, keys=["port", "spy"]).dropna()
        if len(aligned) >= 20 and float(aligned["spy"].var()) > 0:
            beta = float(aligned["port"].cov(aligned["spy"]) / aligned["spy"].var())
            ann_port = float(aligned["port"].mean()) * TRADING_DAYS * 100
            ann_spy = float(aligned["spy"].mean()) * TRADING_DAYS * 100
            result["beta"] = round(beta, 4)
            result["alpha_pct"] = round(ann_port - beta * ann_spy, 4)
            active = aligned["port"] - aligned["spy"]
            if float(active.std()) > 0:
                result["information_ratio"] = round(
                    float(active.mean() / active.std() * np.sqrt(TRADING_DAYS)), 4)

    for window in windows:
        tail = returns.tail(window)
        excess = tail - risk_free_pct / 100 / TRADING_DAYS
        entry: dict[str, Any] = {"days_used": int(len(tail)), "sharpe": None, "sortino": None,
                 "calmar": None}
        if len(tail) >= 20:
            if float(tail.std()) > 0:
                entry["sharpe"] = round(
                    float(excess.mean() / tail.std() * np.sqrt(TRADING_DAYS)), 4)
            downside = excess[excess < 0]
            if len(downside) and float(downside.std()) > 1e-12:
                entry["sortino"] = round(
                    float(excess.mean() / downside.std() * np.sqrt(TRADING_DAYS)), 4)
            curve = (1 + tail).cumprod()
            drawdown = abs(float(((curve - curve.cummax()) / curve.cummax()).min()))
            cagr = float(tail.mean()) * TRADING_DAYS
            if drawdown > 0:
                entry["calmar"] = round(cagr / drawdown, 4)
        result["windows"][f"{window}d"] = entry
    return result


def edge_report(trades: list[dict]) -> dict:
    """
    §11.4 pattern mining: per-dimension cohorts that deviate materially from
    the base win rate (≥5 trades, ≥15-pt delta) or carry negative expectancy.
    """
    base = overall_stats(trades)
    findings = []
    if base["num_trades"] >= EDGE_MIN_TRADES:
        for dimension in DIMENSIONS:
            if dimension == "exit_reason":
                continue  # a stop loses and a target wins by definition
            for row in slice_pnl(trades, dimension):
                if row["num_trades"] < EDGE_MIN_TRADES or row["bucket"] == "unknown":
                    continue
                delta = row["win_rate_pct"] - base["win_rate_pct"]
                if abs(delta) >= EDGE_WIN_RATE_DELTA:
                    kind = "edge" if delta > 0 else "leak"
                    findings.append({
                        "type": kind, "dimension": dimension, "bucket": row["bucket"],
                        "num_trades": row["num_trades"],
                        "win_rate_pct": row["win_rate_pct"],
                        "base_win_rate_pct": base["win_rate_pct"],
                        "expectancy": row["expectancy"],
                        "finding": (
                            f"{row['win_rate_pct']:.0f}% win rate in "
                            f"{dimension}={row['bucket']} vs {base['win_rate_pct']:.0f}% "
                            f"baseline over {row['num_trades']} trades — "
                            f"{'lean in' if delta > 0 else 'investigate or avoid'}"),
                    })
                elif row["expectancy"] < 0:
                    findings.append({
                        "type": "leak", "dimension": dimension, "bucket": row["bucket"],
                        "num_trades": row["num_trades"],
                        "win_rate_pct": row["win_rate_pct"],
                        "base_win_rate_pct": base["win_rate_pct"],
                        "expectancy": row["expectancy"],
                        "finding": (
                            f"Negative expectancy (${row['expectancy']:.2f}/trade) in "
                            f"{dimension}={row['bucket']} over {row['num_trades']} trades"),
                    })
    return {"base": base, "findings": findings,
            "note": (None if base["num_trades"] >= EDGE_MIN_TRADES
                     else f"Need at least {EDGE_MIN_TRADES} journaled trades for patterns")}
