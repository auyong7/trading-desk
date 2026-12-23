"""
Live risk monitor (master plan §10.1): assembles the portfolio risk snapshot,
evaluates alert thresholds, fires deduplicated alerts, invokes the Phase 5
circuit-breaker checks (the automated protection), and persists an equity
snapshot per cycle — the history behind the portfolio-vs-SPY chart.
"""
import json
import logging
from datetime import date, datetime, timedelta, timezone

import pandas as pd
from sqlalchemy import text

from analysis.returns import daily_returns_frame
from app.core.alerting import send_alert
from app.core.database import sync_engine
from app.core.redis_client import redis_client
from backtest.slippage import liquidity_tier
from execution import circuit_breaker
from risk import metrics

logger = logging.getLogger(__name__)

SNAPSHOT_KEY = "risk:snapshot"
SNAPSHOT_TTL = 300           # 5 minutes — the loop refreshes every 60s
ALERT_DEDUP_TTL = 3600       # one alert per metric per hour
RETURN_WINDOW = 120          # trading days of history for VaR/beta/correlation

# §10.1 alert thresholds: metric key → (threshold, breach when value ...)
THRESHOLDS = {
    "var_95_pct": (3.0, "above"),
    "portfolio_beta": (1.5, "above"),
    "drawdown_pct": (10.0, "above"),
    "sector_concentration_pct": (40.0, "above"),
    "avg_correlation": (0.70, "above"),
    "liquidity_risk_pct": (20.0, "above"),
    "earnings_exposure_pct": (30.0, "above"),
    "buying_power_pct": (10.0, "below"),   # margin cushion (trading-audit 2026-09-05)
}
FAT_TAIL_RATIO = 1.5         # CVaR/VaR above this → fat-tailed loss distribution


def _returns_frame(symbols: list[str], window: int = RETURN_WINDOW) -> pd.DataFrame:
    return daily_returns_frame(symbols, window)


def _position_sectors(symbols: list[str]) -> dict[str, str]:
    from ingest.sectors import get_sectors
    with sync_engine.connect() as conn:
        return get_sectors(conn, symbols)


def _dollar_volume_tiers(symbols: list[str]) -> dict[str, str]:
    if not symbols:
        return {}
    with sync_engine.connect() as conn:
        rows = conn.execute(text("""
            SELECT symbol, AVG(close * volume) FROM ohlcv
            WHERE symbol = ANY(:syms) AND timeframe = '1d'
              AND time > NOW() - INTERVAL '20 days'
            GROUP BY symbol
        """), {"syms": symbols}).fetchall()
    adv_by_symbol = {symbol: float(adv) if adv is not None else 0.0 for symbol, adv in rows}
    return {symbol: liquidity_tier(adv_by_symbol.get(symbol, 0.0)) for symbol in symbols}


def _metric(value, threshold_key: str | None = None, note: str | None = None) -> dict:
    entry: dict = {"value": value}
    if threshold_key and threshold_key in THRESHOLDS:
        threshold, direction = THRESHOLDS[threshold_key]
        entry["threshold"] = threshold
        entry["breached"] = bool(
            value is not None
            and (value > threshold if direction == "above" else value < threshold)
        )
    if note:
        entry["note"] = note
    return entry


def compute_risk_snapshot(broker) -> dict:
    """Full §10.1/§10.2/§10.3 snapshot from live broker + platform data."""
    account = broker.get_account()
    positions = broker.get_positions()
    equity = account.get("equity") or 0.0
    buying_power = account.get("buying_power") or 0.0
    buying_power_pct = round(buying_power / equity * 100, 4) if equity else 0.0
    symbols = [p["symbol"] for p in positions]
    weights = {p["symbol"]: (p.get("market_value") or 0.0) for p in positions}

    returns_df = _returns_frame(sorted({*symbols, "SPY"}))
    port_returns = metrics.portfolio_return_series(returns_df, weights)

    var_p = metrics.parametric_var(port_returns) * 100
    var_h = metrics.historical_var(port_returns) * 100
    es = metrics.cvar(port_returns) * 100
    var_pct = round(max(var_p, var_h), 4)

    beta = metrics.portfolio_beta(returns_df, weights)
    correlation = metrics.avg_pairwise_correlation(returns_df, symbols)

    # live drawdown from the tracked peak (Phase 5 breaker state)
    peak = circuit_breaker.equity_peak(account)
    drawdown_pct = round((1 - equity / peak) * 100, 4) if peak and equity else 0.0

    sectors = _position_sectors(symbols)
    sector_pct, top_sector = metrics.sector_concentration(positions, sectors,
                                                          total_value=equity)
    unmapped = sorted(s for s in symbols if s not in sectors)

    tiers = _dollar_volume_tiers(symbols)
    liquidity_pct = metrics.liquidity_risk_pct(positions, tiers)

    calendar = redis_client.hgetall("earnings:calendar") or {}
    earnings_pct = metrics.earnings_exposure_pct(positions, calendar, date.today())

    snapshot = {
        "computed_at": datetime.now(timezone.utc).isoformat(),
        "equity": equity,
        "last_equity": account.get("last_equity"),
        "cash": account.get("cash"),
        "positions_count": len(positions),
        "paper": account.get("paper"),
        "history_days": int(len(port_returns)),
        "metrics": {
            "var_95_pct": _metric(var_pct, "var_95_pct",
                                  note=f"parametric {round(var_p, 4)} / historical {round(var_h, 4)}"),
            "cvar_95_pct": _metric(round(es, 4)),
            "cvar_var_ratio": _metric(
                round(es / var_pct, 4) if var_pct else None,
                note=f"fat-tailed above {FAT_TAIL_RATIO}"),
            "portfolio_beta": _metric(beta, "portfolio_beta"),
            "drawdown_pct": _metric(drawdown_pct, "drawdown_pct"),
            "sector_concentration_pct": _metric(
                sector_pct, "sector_concentration_pct",
                note=((f"largest sector: {top_sector}"
                       + (f"; unmapped: {', '.join(unmapped[:5])}" if unmapped else ""))
                      if sectors else
                      "data_unavailable: no sector metadata — rollup unenforced")),
            "avg_correlation": _metric(correlation, "avg_correlation"),
            "liquidity_risk_pct": _metric(liquidity_pct, "liquidity_risk_pct"),
            "earnings_exposure_pct": _metric(
                earnings_pct, "earnings_exposure_pct",
                note=None if calendar else "data_unavailable: earnings calendar not cached"),
            "buying_power_pct": _metric(
                buying_power_pct, "buying_power_pct",
                note=f"${buying_power:,.2f} buying power vs ${equity:,.2f} equity"),
        },
        "greeks": {**metrics.portfolio_greeks([]),
                   "note": "no options positions (equity-only execution)"},
        "halted": circuit_breaker.is_halted(),
        "trading_blocked": bool(account.get("trading_blocked", False)),
    }
    return snapshot


def _fire_alerts(snapshot: dict) -> list[str]:
    """Alert each breached threshold, deduplicated to once per hour per metric."""
    fired = []
    for name, entry in snapshot["metrics"].items():
        if not entry.get("breached"):
            continue
        dedup_key = f"risk:alerted:{name}"
        if redis_client.get(dedup_key):
            continue
        redis_client.setex(dedup_key, ALERT_DEDUP_TTL, "1")
        send_alert(
            f"Risk threshold breached: {name} = {entry['value']} "
            f"(limit {entry['threshold']})",
            level="warning",
        )
        fired.append(name)
    ratio = snapshot["metrics"]["cvar_var_ratio"]["value"]
    if ratio is not None and ratio > FAT_TAIL_RATIO and not redis_client.get("risk:alerted:fat_tail"):
        redis_client.setex("risk:alerted:fat_tail", ALERT_DEDUP_TTL, "1")
        send_alert(f"Loss distribution is fat-tailed: CVaR/VaR = {ratio} "
                   f"(> {FAT_TAIL_RATIO}) — consider reducing leverage or hedging",
                   level="warning")
        fired.append("fat_tail")
    if snapshot.get("trading_blocked") and not redis_client.get("risk:alerted:trading_blocked"):
        redis_client.setex("risk:alerted:trading_blocked", ALERT_DEDUP_TTL, "1")
        send_alert("Broker reports trading_blocked=True on this account — orders "
                   "will be rejected until this is resolved with the broker.",
                   level="critical")
        fired.append("trading_blocked")
    return fired


def _persist_equity_snapshot(snapshot: dict) -> None:
    with sync_engine.connect() as conn:
        spy = conn.execute(text("""
            SELECT close FROM ohlcv
            WHERE symbol = 'SPY' AND timeframe = '1d' AND close IS NOT NULL
            ORDER BY time DESC LIMIT 1
        """)).fetchone()
    spy_close = float(spy[0]) if spy and spy[0] is not None else None
    positions_value = (snapshot["equity"] or 0) - (snapshot["cash"] or 0)
    with sync_engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO equity_snapshots (time, equity, cash, positions_value, spy_close, paper)
            VALUES (NOW(), :equity, :cash, :pv, :spy, :paper)
        """), {"equity": snapshot["equity"], "cash": snapshot["cash"],
               "pv": positions_value, "spy": spy_close, "paper": snapshot["paper"]})


def run_monitor_cycle(broker) -> dict:
    """One 60-second monitor cycle: breakers → snapshot → alerts → cache → history."""
    # automated protection: the Phase 5 breakers run first, on the broker account
    # alone, so an analytics failure below can't leave them unevaluated
    account = broker.get_account()
    # first, so that a close that fails below waits a cycle before its retry
    circuit_breaker.follow_up_flatten(account, broker)
    split_adjustment = circuit_breaker.split_phantom_loss(broker)  # once for both breakers
    circuit_breaker.check_daily_loss(account, broker=broker, split_adjustment=split_adjustment)
    circuit_breaker.check_drawdown(account, broker=broker, split_adjustment=split_adjustment)

    snapshot = compute_risk_snapshot(broker)
    snapshot["alerts_fired"] = _fire_alerts(snapshot)

    redis_client.setex(SNAPSHOT_KEY, SNAPSHOT_TTL, json.dumps(snapshot, default=str))
    try:
        _persist_equity_snapshot(snapshot)
    except Exception as exc:
        logger.warning("Equity snapshot insert failed: %s", exc)
    return snapshot


CATCH_UP_STALE_AFTER = timedelta(hours=20)      # startup: roughly one trading session
ON_DEMAND_STALE_AFTER = timedelta(minutes=30)   # page-load: keep off-hours refreshes cheap


def catch_up_equity_snapshot(broker, stale_after: timedelta = CATCH_UP_STALE_AFTER) -> None:
    """Backfill one equity snapshot if the history has gone stale (e.g. the
    local celery beat/worker stack was down through a session), so the
    portfolio-vs-SPY chart doesn't sit frozen for days while waiting for the
    next market-hours monitor cycle. Called on backend startup (with the
    default multi-hour threshold) and on-demand from GET /risk/history when
    the market is closed (with a short threshold, so repeat page loads
    don't each trigger a broker call)."""
    with sync_engine.connect() as conn:
        last = conn.execute(text(
            "SELECT time FROM equity_snapshots WHERE paper = :paper ORDER BY time DESC LIMIT 1"
        ), {"paper": broker.paper}).fetchone()
    if last is not None and datetime.now(timezone.utc) - last[0] < stale_after:
        return
    run_monitor_cycle(broker)
