import json

import pandas as pd
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

REGIME_REDIS_KEY = "market:regime"
REGIME_TTL = 3600  # 1 hour
HIGH_VOL_VIX_THRESHOLD = 30.0
_VALID_REGIMES = {"TRENDING_BULL", "TRENDING_BEAR", "RANGE_BOUND", "HIGH_VOLATILITY"}


def classify_regime(spy_closes: list[float], vix: float | None) -> str:
    """
    Classify the current market regime from SPY price history and VIX level.

    Rules (applied in priority order):
      1. VIX > 30 → HIGH_VOLATILITY
      2. Fewer than 200 closes → RANGE_BOUND (insufficient history)
      3. price > SMA50 > SMA200 → TRENDING_BULL
      4. price < SMA50 < SMA200 → TRENDING_BEAR
      5. Otherwise → RANGE_BOUND
    """
    if vix is not None and vix > HIGH_VOL_VIX_THRESHOLD:
        return "HIGH_VOLATILITY"

    if len(spy_closes) < 200:
        return "RANGE_BOUND"

    series = pd.Series(spy_closes)
    sma50 = series.rolling(50).mean().iloc[-1]
    sma200 = series.rolling(200).mean().iloc[-1]
    price = series.iloc[-1]

    if price > sma50 and sma50 > sma200:
        return "TRENDING_BULL"
    if price < sma50 and sma50 < sma200:
        return "TRENDING_BEAR"
    return "RANGE_BOUND"


def get_cached_regime(redis) -> str:
    """
    Read market regime from Redis. Returns "RANGE_BOUND" (neutral) if absent.
    """
    value = redis.get(REGIME_REDIS_KEY)
    if value is None:
        return "RANGE_BOUND"
    decoded = value if isinstance(value, str) else value.decode()
    return decoded if decoded in _VALID_REGIMES else "RANGE_BOUND"


async def refresh_regime(session: AsyncSession, redis) -> str:
    """
    Compute current market regime from DB and cache result in Redis.
    Reads SPY 1d closes from ohlcv table and VIXCLS from Redis macro cache.
    Returns the regime string.
    """
    rows = await session.execute(text("""
        SELECT close FROM ohlcv
        WHERE symbol = 'SPY' AND timeframe = '1d' AND close IS NOT NULL
        ORDER BY time DESC
        LIMIT 252
    """))
    spy_closes = list(reversed([float(r[0]) for r in rows.fetchall()]))

    vix: float | None = None
    raw_vix = redis.get("macro:VIXCLS")
    if raw_vix is not None:
        try:
            vix_data = json.loads(raw_vix if isinstance(raw_vix, str) else raw_vix.decode())
            vix = float(vix_data["value"])
        except (KeyError, ValueError, TypeError):
            pass

    regime = classify_regime(spy_closes, vix)
    redis.setex(REGIME_REDIS_KEY, REGIME_TTL, regime)
    return regime
