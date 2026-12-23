"""
Per-symbol composite score computation, shared by the nightly batch refresh
(app/tasks/ingest_tasks/) and the on-demand fallback in app/api/data/.

Lives outside app/tasks/ on purpose: importing app.tasks.ingest_tasks
directly (before app.worker has bootstrapped it) is a circular import —
see that module's own _last_completed_trading_day docstring — so a
shared helper other packages import has to live somewhere else.
"""
import json

import pandas as pd
from sqlalchemy import text

from analysis.composite_score import aggregate_sentiment, compute_composite_score
from analysis.fundamental_score import score_fundamentals
from analysis.indicators import compute_indicators, latest_indicator_snapshot
from analysis.mtf import compute_mtf
from analysis.valuation import valuation_score
from app.core.redis_client import redis_client
from app.core.score_cache import store_score
from ingest.fmp_ratios import CACHE_RETENTION_DAYS

_SCORE_TTL_SECONDS = 60 * 60 * 26  # outlives the ~24h gap between nightly runs


async def compute_and_cache_score(symbol: str, regime: str) -> float | None:
    """
    Compute the composite bull/bear score for one symbol from data already
    in the DB (OHLCV/fundamentals/sentiment — no external API calls) and
    cache it: Redis 'score:{symbol}' + 'mtf:{symbol}', and a Postgres
    score_history row for the point-in-time series backtests replay.
    Returns None if there isn't enough OHLCV to score yet.
    """
    from app.core.database import AsyncSessionLocal

    async with AsyncSessionLocal() as session:
        price_rows = await session.execute(text("""
            SELECT time, open, high, low, close, volume
            FROM ohlcv
            WHERE symbol = :sym AND timeframe = '1d'
            ORDER BY time DESC
            LIMIT 1000
        """), {"sym": symbol})
        records = list(reversed(price_rows.fetchall()))

        hourly_rows = await session.execute(text("""
            SELECT time, open, high, low, close, volume
            FROM ohlcv
            WHERE symbol = :sym AND timeframe = '1h'
            ORDER BY time DESC
            LIMIT 600
        """), {"sym": symbol})
        hourly_records = list(reversed(hourly_rows.fetchall()))

    if not records:
        return None

    cols = ["time", "open", "high", "low", "close", "volume"]
    df = pd.DataFrame(records, columns=cols)
    df = df.astype({"open": float, "high": float, "low": float, "close": float})
    hourly_df = None
    if hourly_records:
        hourly_df = pd.DataFrame(hourly_records, columns=cols)
        hourly_df = hourly_df.astype(
            {"open": float, "high": float, "low": float, "close": float})

    mtf = compute_mtf(df, hourly_df)
    tech = mtf["composite"]
    redis_client.setex(f"mtf:{symbol}", _SCORE_TTL_SECONDS, json.dumps(
        {"by_timeframe": mtf["by_timeframe"], "alignment": mtf["alignment"]}))

    # Raw 1D RSI/MACD for the scanner's indicator-level filters (§9.5) —
    # the mtf composite above only exposes per-timeframe *scores*, not the
    # underlying indicator values.
    snapshot = latest_indicator_snapshot(compute_indicators(df))
    redis_client.setex(f"indicators:{symbol}", _SCORE_TTL_SECONDS, json.dumps({
        "rsi_14": snapshot.get("RSI_14"),
        "macd": snapshot.get("MACD_12_26_9"),
        "macd_signal": snapshot.get("MACDs_12_26_9"),
        "macd_hist": snapshot.get("MACDh_12_26_9"),
    }))

    async with AsyncSessionLocal() as session:
        fund_rows = await session.execute(text("""
            SELECT eps_beat_pct, gross_margin, operating_margin,
                   pe_ratio, ev_ebitda, debt_to_equity,
                   eps, net_income, free_cash_flow, revenue,
                   report_date, period
            FROM fundamentals
            WHERE symbol = :sym
            ORDER BY report_date DESC
            LIMIT 8
        """), {"sym": symbol})
        fund_records = fund_rows.fetchall()
        # EDGAR never has these three. Newest cached row, not today's: this
        # runs at 21:00 ET, when the cache's UTC day has already changed.
        ratios = (await session.execute(text("""
            SELECT eps_beat_pct, pe_ratio, ev_ebitda
            FROM fmp_ratios_cache
            WHERE symbol = :sym AND day >= CURRENT_DATE - CAST(:days AS int)
            ORDER BY day DESC
            LIMIT 1
        """), {"sym": symbol, "days": CACHE_RETENTION_DAYS})).fetchone() if fund_records else None

    fund = None
    if fund_records:
        keys = ["eps_beat_pct", "gross_margin", "operating_margin",
                "pe_ratio", "ev_ebitda", "debt_to_equity",
                "eps", "net_income", "free_cash_flow", "revenue"]
        fund_dict = {k: float(v) if v is not None else None
                     for k, v in zip(keys, fund_records[0])}
        if ratios:
            for k, v in zip(("eps_beat_pct", "pe_ratio", "ev_ebitda"), ratios):
                if fund_dict[k] is None and v is not None:
                    fund_dict[k] = float(v)
        # YoY revenue growth from the same period a year ago (PEG input);
        # 350-380 days covers 52/53-week fiscal years
        report_date, period = fund_records[0][10:]
        rev_now = fund_dict["revenue"]
        rev_prior = next((r[9] for r in fund_records[1:]
                          if r[11] == period and 350 <= (report_date - r[10]).days <= 380), None)
        if rev_now and rev_prior and float(rev_prior) > 0:
            fund_dict["revenue_yoy_pct"] = round(
                (rev_now / float(rev_prior) - 1) * 100, 2)
        fund = score_fundamentals(fund_dict, valuation_score(fund_dict))

    async with AsyncSessionLocal() as session:
        sent_rows = await session.execute(text("""
            SELECT source, score FROM sentiment
            WHERE symbol = :sym AND time > NOW() - INTERVAL '7 days'
        """), {"sym": symbol})
        sentiment = aggregate_sentiment(
            [(r[0], float(r[1])) for r in sent_rows.fetchall()])

    score = compute_composite_score(tech, fund, sentiment, regime=regime)
    store_score(symbol, score, _SCORE_TTL_SECONDS)

    async with AsyncSessionLocal() as session:
        await session.execute(text("""
            INSERT INTO score_history
                (day, symbol, technical, fundamental, sentiment, composite)
            VALUES (CURRENT_DATE, :sym, :tech, :fund, :sent, :comp)
            ON CONFLICT (day, symbol) DO UPDATE SET
                technical = EXCLUDED.technical,
                fundamental = EXCLUDED.fundamental,
                sentiment = EXCLUDED.sentiment,
                composite = EXCLUDED.composite
        """), {"sym": symbol, "tech": tech, "fund": fund,
               "sent": sentiment, "comp": score})
        await session.commit()

    return score
