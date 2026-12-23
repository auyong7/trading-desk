"""Alpaca market-data fallback for today's daily close.

Polygon's EOD-only plan can't deliver the current trading day's bar until
the next calendar day (confirmed live: still 403s hours after close — see
app.tasks.ingest_tasks._last_completed_trading_day), but Alpaca's data API
already has it shortly after the close. Used only as a same-day placeholder
for the Overview/watchlist priority symbol set (see
app.tasks.ingest_tasks.same_day_close_backfill); the next morning's
Polygon-sourced official consolidated close overwrites this row via the
same upsert (ingest.ohlcv_store.upsert_bars), so the placeholder never
lingers as the permanent value.

Alpaca's free-tier feed is IEX-only, not the full consolidated tape, so the
close/volume here are a close approximation of the official print, not a
penny-identical match."""
from datetime import date, datetime, timezone
from typing import cast


def _normalize_bar(symbol: str, bar) -> dict:
    return {
        "time": bar.timestamp,
        "symbol": symbol,
        "timeframe": "1d",
        "open": bar.open,
        "high": bar.high,
        "low": bar.low,
        "close": bar.close,
        "volume": int(bar.volume) if bar.volume is not None else None,
        "vwap": bar.vwap,
    }


async def fetch_daily_bars(symbols: list[str], day: date, session) -> int:
    """One Alpaca call covering every symbol's bar on `day`, upserted as
    timeframe='1d' rows. No-ops if Alpaca isn't configured or nothing comes
    back (e.g. called before Alpaca has processed the close yet)."""
    from execution.broker import broker_enabled

    if not symbols or not broker_enabled():
        return 0

    from alpaca.data.historical import StockHistoricalDataClient
    from alpaca.data.models import BarSet
    from alpaca.data.requests import StockBarsRequest
    from alpaca.data.timeframe import TimeFrame

    from app.core.system_settings import get_effective_setting
    from ingest.ohlcv_store import upsert_bars
    from ingest.polygon_rest import in_session

    client = StockHistoricalDataClient(
        get_effective_setting("ALPACA_API_KEY"), get_effective_setting("ALPACA_SECRET_KEY"),
    )
    start = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
    end = datetime(day.year, day.month, day.day, 23, 59, tzinfo=timezone.utc)
    request = StockBarsRequest(symbol_or_symbols=symbols, timeframe=TimeFrame.Day, start=start, end=end)
    # get_stock_bars is annotated as returning BarSet | dict[str, Any] (the
    # dict branch only applies when raw_data=True, which isn't used here).
    bar_set = cast(BarSet, client.get_stock_bars(request))

    bars = [
        _normalize_bar(symbol, bar)
        for symbol, day_bars in bar_set.data.items()
        for bar in day_bars
    ]
    # Same Nasdaq overnight-session guard as Polygon: no non-market-day rows
    return await upsert_bars([b for b in bars if in_session(b)], session, source="alpaca")
