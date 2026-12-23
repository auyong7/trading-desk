from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import BigInteger, Date, DateTime, Index, Integer, Numeric, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class OHLCV(Base):
    __tablename__ = "ohlcv"

    time: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    symbol: Mapped[str] = mapped_column(String(20), primary_key=True)
    timeframe: Mapped[str] = mapped_column(String(5), primary_key=True)
    open: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    high: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    low: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    close: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    volume: Mapped[int | None] = mapped_column(BigInteger)
    vwap: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    # When we actually pulled this bar from the provider — distinct from
    # `time`, which is the bar's own trading-session identity, not a real
    # instant (Polygon timestamps a daily bar at session-start, exchange-local).
    ingested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)
    # "polygon" or "alpaca" — lets upsert_bars refuse to let Alpaca's
    # same-day placeholder overwrite Polygon's official close on conflict.
    source: Mapped[str] = mapped_column(String(10), server_default="polygon", nullable=False)

    __table_args__ = (
        Index("ix_ohlcv_symbol_time", "symbol", "time"),
    )


class OptionsChain(Base):
    __tablename__ = "options_chain"

    time: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    underlying: Mapped[str] = mapped_column(String(20), primary_key=True)
    expiration: Mapped[date] = mapped_column(Date, primary_key=True)
    strike: Mapped[Decimal] = mapped_column(Numeric(12, 4), primary_key=True)
    call_put: Mapped[str] = mapped_column(String(1), primary_key=True)
    bid: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    ask: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    last: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    volume: Mapped[int | None] = mapped_column(Integer)
    open_interest: Mapped[int | None] = mapped_column(Integer)
    implied_vol: Mapped[Decimal | None] = mapped_column(Numeric(8, 6))
    delta: Mapped[Decimal | None] = mapped_column(Numeric(8, 6))
    gamma: Mapped[Decimal | None] = mapped_column(Numeric(8, 6))
    theta: Mapped[Decimal | None] = mapped_column(Numeric(8, 6))
    vega: Mapped[Decimal | None] = mapped_column(Numeric(8, 6))


class Fundamentals(Base):
    __tablename__ = "fundamentals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    report_date: Mapped[date] = mapped_column(Date, nullable=False)
    filed_date: Mapped[date | None] = mapped_column(Date)  # SEC filing date; NULL for pre-fix rows
    period: Mapped[str] = mapped_column(String(1))  # 'Q' or 'A'
    revenue: Mapped[int | None] = mapped_column(BigInteger)
    net_income: Mapped[int | None] = mapped_column(BigInteger)
    eps: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    eps_estimate: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    eps_beat_pct: Mapped[Decimal | None] = mapped_column(Numeric(8, 4))
    gross_margin: Mapped[Decimal | None] = mapped_column(Numeric(8, 4))
    operating_margin: Mapped[Decimal | None] = mapped_column(Numeric(8, 4))
    debt_to_equity: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    pe_ratio: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    ev_ebitda: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    free_cash_flow: Mapped[int | None] = mapped_column(BigInteger)


class FmpRatiosCache(Base):
    """One row per symbol per UTC day, caching the FMP lookups
    (ingest/fmp_ratios.py) that fill pe_ratio/ev_ebitda/eps_beat_pct on the
    Fundamentals table. FMP's free tier caps at 250 requests/day, so a
    symbol already cached today is served from this table instead of
    spending another 3 calls."""
    __tablename__ = "fmp_ratios_cache"

    symbol: Mapped[str] = mapped_column(String(20), primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    pe_ratio: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    ev_ebitda: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    eps_estimate: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    eps_actual: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    eps_beat_pct: Mapped[Decimal | None] = mapped_column(Numeric(8, 4))
    report_date: Mapped[date | None] = mapped_column(Date)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Sentiment(Base):
    __tablename__ = "sentiment"

    time: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    symbol: Mapped[str] = mapped_column(String(20), primary_key=True)
    source: Mapped[str] = mapped_column(String(20), primary_key=True)
    score: Mapped[Decimal | None] = mapped_column(Numeric(5, 4))
    volume: Mapped[int | None] = mapped_column(Integer)
    raw_text: Mapped[str | None] = mapped_column(Text)
    source_url: Mapped[str | None] = mapped_column(Text)


class ScoreHistory(Base):
    """One row per symbol per day from the nightly score refresh — the
    point-in-time composite series that score-driven backtests replay."""
    __tablename__ = "score_history"

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    symbol: Mapped[str] = mapped_column(String(20), primary_key=True)
    technical: Mapped[Decimal | None] = mapped_column(Numeric(8, 2))
    fundamental: Mapped[Decimal | None] = mapped_column(Numeric(8, 2))
    sentiment: Mapped[Decimal | None] = mapped_column(Numeric(8, 2))
    composite: Mapped[Decimal] = mapped_column(Numeric(8, 2), nullable=False)


class EarningsCalendar(Base):
    """Upcoming earnings dates formerly persisted by refresh_earnings_calendar.
    No longer written or read (2026-11-13: its only reader, the scheduled
    earnings-playbooks job, was removed); the table and its rows are kept.
    The blackout check reads the earnings:calendar Redis hash instead."""
    __tablename__ = "earnings_calendar"

    symbol: Mapped[str] = mapped_column(String(20), primary_key=True)
    report_date: Mapped[date] = mapped_column(Date, primary_key=True)
    company: Mapped[str | None] = mapped_column(String(255))
    eps_estimate: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
