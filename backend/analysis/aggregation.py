from decimal import Decimal

import pandas as pd
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.market import OHLCV

_FREQ_MAP = {"1h": "1h", "1d": "1D"}


def aggregate_bars(df: pd.DataFrame, target_tf: str) -> pd.DataFrame:
    """
    Aggregate 5m OHLCV bars to a larger timeframe using pandas resample.

    df columns: time (tz-aware datetime), open, high, low, close, volume.
    target_tf: '1h' or '1d'
    Returns aggregated DataFrame with same columns; time is the bucket start.
    """
    if target_tf not in _FREQ_MAP:
        raise ValueError(f"Unsupported target timeframe: {target_tf!r}. Use '1h' or '1d'.")
    if df.empty:
        return df.copy()

    freq = _FREQ_MAP[target_tf]
    work = df.copy()
    if "time" in work.columns:
        work = work.set_index("time")

    agg = work.resample(freq, label="left", closed="left").agg({
        "open": "first",
        "high": "max",
        "low": "min",
        "close": "last",
        "volume": "sum",
    }).dropna(subset=["open"])

    return agg.reset_index().rename(columns={"index": "time"})


async def derive_and_persist(
    symbol: str,
    source_df: pd.DataFrame,
    target_tf: str,
    session: AsyncSession,
) -> int:
    """
    Aggregate source_df (5m bars) to target_tf and upsert into ohlcv table.
    Returns count of new rows inserted (0 if all already existed).
    """
    agg = aggregate_bars(source_df, target_tf)
    if agg.empty:
        return 0

    rows = []
    for _, row in agg.iterrows():
        rows.append({
            "time": row["time"].to_pydatetime() if hasattr(row["time"], "to_pydatetime") else row["time"],
            "symbol": symbol,
            "timeframe": target_tf,
            "open": Decimal(str(round(float(row["open"]), 6))),
            "high": Decimal(str(round(float(row["high"]), 6))),
            "low": Decimal(str(round(float(row["low"]), 6))),
            "close": Decimal(str(round(float(row["close"]), 6))),
            "volume": int(row["volume"]) if not pd.isna(row["volume"]) else None,
            "vwap": None,
        })

    stmt = insert(OHLCV).values(rows).on_conflict_do_nothing(
        index_elements=["time", "symbol", "timeframe"]
    )
    result = await session.execute(stmt)
    await session.commit()
    return result.rowcount or 0
