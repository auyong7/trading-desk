"""Aligned daily close-to-close returns, shared by risk/monitor.py's live
portfolio-risk snapshot and execution/risk_gate.py's pre-trade beta/
correlation checks — previously duplicated in both (audit 2026-09-25 §3.3).
"""
from datetime import timedelta

import pandas as pd
from sqlalchemy import text

from app.core.database import sync_engine

MAX_LAG = timedelta(days=7)


def daily_returns_frame(symbols: list[str], window: int) -> pd.DataFrame:
    """One windowed query for all symbols instead of one query per symbol.
    Columns are symbols with at least 20 rows of history; short/missing
    symbols are simply absent, not NaN-filled. So are symbols that stopped
    updating: only days that every column has are kept."""
    if not symbols:
        return pd.DataFrame()
    with sync_engine.connect() as conn:
        rows = conn.execute(text("""
            SELECT symbol, time, close FROM (
                SELECT symbol, time, close,
                       ROW_NUMBER() OVER (PARTITION BY symbol ORDER BY time DESC) AS rn
                FROM ohlcv
                WHERE symbol = ANY(:syms) AND timeframe = '1d' AND close IS NOT NULL
            ) ranked
            WHERE rn <= :n
            ORDER BY symbol, time
        """), {"syms": symbols, "n": window + 1}).fetchall()
    grouped: dict[str, list] = {}
    for symbol, time_, close in rows:
        grouped.setdefault(symbol, []).append((time_, float(close)))
    series = {}
    newest = max((time_ for _, time_, _ in rows), default=None)
    for symbol, sym_rows in grouped.items():
        if len(sym_rows) >= 20 and newest - sym_rows[-1][0] <= MAX_LAG:
            closes = pd.Series([c for _, c in sym_rows], index=[t for t, _ in sym_rows])
            series[symbol] = closes.pct_change().dropna()
    return pd.DataFrame(series).dropna() if series else pd.DataFrame()
