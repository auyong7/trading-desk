"""
Backtest data access: OHLCV frames plus the two bias-prevention primitives
from master plan §7.3 — point-in-time universe reconstruction (survivorship)
and filing-date-bounded fundamentals (look-ahead).
"""
import logging
from datetime import date, timedelta

import pandas as pd
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.database import sync_engine
from ingest.universe import get_tradeable_universe

logger = logging.getLogger(__name__)

LIQUIDITY_DAYS = 30


def load_ohlcv(symbols: list[str], start: date, end: date,
               timeframe: str = "1d") -> dict[str, pd.DataFrame]:
    """
    Load OHLCV frames per symbol, indexed by date, float columns
    [open, high, low, close, volume]. Symbols without data are omitted.
    """
    frames: dict[str, pd.DataFrame] = {}
    normalized = sorted({symbol.upper() for symbol in symbols})
    if not normalized:
        return frames
    with sync_engine.connect() as conn:
        rows = conn.execute(text("""
            SELECT symbol, time, open, high, low, close, volume
            FROM ohlcv
            WHERE symbol = ANY(:symbols) AND timeframe = :tf
              AND time >= :start AND time <= :end AND close IS NOT NULL
            ORDER BY symbol ASC, time ASC
        """), {"symbols": normalized, "tf": timeframe,
               "start": start.isoformat(), "end": end.isoformat()}).fetchall()
        by_symbol: dict[str, list] = {}
        for row in rows:
            by_symbol.setdefault(row[0], []).append(row[1:])
        for symbol, symbol_rows in by_symbol.items():
            df = pd.DataFrame(symbol_rows, columns=["time", "open", "high", "low", "close", "volume"])
            df["time"] = pd.to_datetime(df["time"], utc=True).dt.tz_localize(None).dt.normalize()
            df = df.set_index("time")
            df = df[~df.index.duplicated(keep="last")]
            df = df.astype({"open": float, "high": float, "low": float,
                            "close": float, "volume": float})
            frames[symbol.upper()] = df
    return frames


def point_in_time_universe(as_of: date) -> list[str]:
    """Symbols actively listed on `as_of` (survivorship-bias fix, Phase 1 universe_events)."""
    with Session(sync_engine) as session:
        return get_tradeable_universe(as_of, session)


def liquid_universe(as_of: date, limit: int) -> list[str]:
    """The `limit` symbols listed on `as_of` with the most money traded in the
    LIQUIDITY_DAYS days before it. Symbols without bars in that period are
    left out; later bars aren't used, that would be look-ahead."""
    with sync_engine.connect() as conn:
        return list(conn.execute(text("""
            SELECT symbol FROM ohlcv
            WHERE symbol = ANY(:symbols) AND timeframe = '1d'
              AND time >= :since AND time < :d
            GROUP BY symbol
            HAVING SUM(close * volume) > 0
            ORDER BY SUM(close * volume) DESC, symbol
            LIMIT :limit
        """), {"symbols": point_in_time_universe(as_of), "d": as_of,
               "since": as_of - timedelta(days=LIQUIDITY_DAYS), "limit": limit}).scalars())


def _fetch_earnings_rows(symbols: list[str]) -> dict[str, list[tuple]]:
    with sync_engine.connect() as conn:
        rows = conn.execute(text("""
            SELECT symbol, report_date, eps_beat_pct FROM fundamentals
            WHERE symbol = ANY(:symbols) AND period IS NOT NULL
            ORDER BY symbol ASC, report_date ASC
        """), {"symbols": symbols}).fetchall()
    by_symbol: dict[str, list[tuple]] = {}
    for symbol, report_date, beat in rows:
        by_symbol.setdefault(symbol, []).append((report_date, beat))
    return by_symbol


def _apply_earnings_events(df: pd.DataFrame, rows: list[tuple]) -> pd.DataFrame:
    df = df.copy()
    df["earnings_report"] = False
    df["eps_beat_pct"] = float("nan")
    df["days_to_earnings"] = float("nan")
    if not rows:
        return df

    report_dates = pd.to_datetime([r[0] for r in rows])
    beats = [float(r[1]) if r[1] is not None else float("nan") for r in rows]

    for report_date, beat in zip(report_dates, beats):
        if report_date in df.index:
            df.loc[report_date, "earnings_report"] = True
            df.loc[report_date, "eps_beat_pct"] = beat

    # days until next report, per bar
    bars = pd.DataFrame({"bar": df.index})
    reports = pd.DataFrame({"report": report_dates.sort_values()})
    aligned = pd.merge_asof(bars, reports, left_on="bar", right_on="report",
                            direction="forward")
    df["days_to_earnings"] = (aligned["report"] - aligned["bar"]).dt.days.to_numpy()
    return df


def attach_earnings_events(df: pd.DataFrame, symbol: str) -> pd.DataFrame:
    """
    Add earnings-event columns for the event-driven strategy templates:
      earnings_report  — True on the bar of a fiscal quarter-end, which is NOT
                         the announcement date (why both templates are withdrawn)
      eps_beat_pct     — beat % on that bar, NaN elsewhere
      days_to_earnings — calendar days until the next known report date
                         (earnings dates are scheduled in advance, so using
                         the next filing date is not look-ahead)
    Missing fundamentals leave the columns empty (event strategies stay flat).

    Single-symbol convenience wrapper. A multi-symbol backtest should use
    attach_earnings_events_batch instead, to fetch every symbol's rows in
    one query rather than one round trip each.
    """
    try:
        rows = _fetch_earnings_rows([symbol.upper()]).get(symbol.upper(), [])
    except Exception as exc:
        logger.warning("Earnings events query failed for %s: %s", symbol, exc)
        rows = []
    return _apply_earnings_events(df, rows)


def attach_earnings_events_batch(frames: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    """attach_earnings_events for every symbol in `frames`, using one query
    for the whole batch instead of one per symbol."""
    symbols = sorted(frames)
    if not symbols:
        return frames
    try:
        by_symbol = _fetch_earnings_rows(symbols)
    except Exception as exc:
        logger.warning("Earnings events query failed for %s: %s", symbols, exc)
        by_symbol = {}
    return {symbol: _apply_earnings_events(df, by_symbol.get(symbol, []))
            for symbol, df in frames.items()}


def _fetch_score_rows(symbols: list[str]) -> dict[str, list[tuple]]:
    with sync_engine.connect() as conn:
        rows = conn.execute(text("""
            SELECT symbol, day, composite FROM score_history
            WHERE symbol = ANY(:symbols) ORDER BY symbol ASC, day ASC
        """), {"symbols": symbols}).fetchall()
    by_symbol: dict[str, list[tuple]] = {}
    for symbol, day, composite in rows:
        by_symbol.setdefault(symbol, []).append((day, composite))
    return by_symbol


def _apply_score_history(df: pd.DataFrame, rows: list[tuple]) -> pd.DataFrame:
    df = df.copy()
    df["composite_score"] = float("nan")
    if not rows:
        return df
    series = pd.Series([float(r[1]) for r in rows],
                       index=pd.to_datetime([r[0] for r in rows]))
    df["composite_score"] = series.reindex(df.index).ffill()
    return df


def attach_score_history(df: pd.DataFrame, symbol: str) -> pd.DataFrame:
    """
    Add a `composite_score` column from the nightly score_history table for
    the score-driven strategy templates. Scores are written once per trading
    day; gaps forward-fill. Rows before history began stay NaN — the
    templates fall back to the rolling technical score there.

    Single-symbol convenience wrapper. A multi-symbol backtest should use
    attach_score_history_batch instead, to fetch every symbol's rows in one
    query rather than one round trip each.
    """
    try:
        rows = _fetch_score_rows([symbol.upper()]).get(symbol.upper(), [])
    except Exception as exc:
        logger.warning("Score history query failed for %s: %s", symbol, exc)
        rows = []
    return _apply_score_history(df, rows)


def attach_score_history_batch(frames: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    """attach_score_history for every symbol in `frames`, using one query
    for the whole batch instead of one per symbol."""
    symbols = sorted(frames)
    if not symbols:
        return frames
    try:
        by_symbol = _fetch_score_rows(symbols)
    except Exception as exc:
        logger.warning("Score history query failed for %s: %s", symbols, exc)
        by_symbol = {}
    return {symbol: _apply_score_history(df, by_symbol.get(symbol, []))
            for symbol, df in frames.items()}


def risk_free_pct(start: date, end: date) -> float:
    """Average 2-year Treasury yield over the period, in percent a year: the
    shortest rate the platform stores. 0 when none is stored for the period."""
    with sync_engine.connect() as conn:
        value = conn.execute(text("""
            SELECT AVG(eps) FROM fundamentals
            WHERE symbol = 'DGS2' AND period = 'D' AND report_date BETWEEN :start AND :end
        """), {"start": start, "end": end}).scalar()
    return round(float(value or 0), 4)
