from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, Index, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class UniverseEvent(Base):
    __tablename__ = "universe_events"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    event_date: Mapped[date] = mapped_column(Date, nullable=False)
    symbol: Mapped[str] = mapped_column(String(20), nullable=False)
    event_type: Mapped[str] = mapped_column(String(20), nullable=False)
    detail: Mapped[dict | None] = mapped_column(JSONB)
    processed: Mapped[bool] = mapped_column(Boolean, default=False)

    __table_args__ = (
        Index("ix_universe_events_symbol_date", "symbol", "event_date"),
    )


class TickerAlias(Base):
    __tablename__ = "ticker_aliases"

    old_symbol: Mapped[str] = mapped_column(String(20), primary_key=True)
    effective: Mapped[date] = mapped_column(Date, primary_key=True)
    new_symbol: Mapped[str] = mapped_column(String(20), nullable=False)


class SymbolMetadata(Base):
    """Per-symbol reference data (GICS-style sector, SEC EDGAR/FMP-sourced —
    see ingest/sectors.py). Consumed by the RiskGate sector check, risk
    monitor rollup, journal enrichment, and AI symbol context."""
    __tablename__ = "symbol_metadata"

    symbol: Mapped[str] = mapped_column(String(20), primary_key=True)
    name: Mapped[str | None] = mapped_column(String(200))
    sector: Mapped[str | None] = mapped_column(String(48))
    sic_code: Mapped[str | None] = mapped_column(String(10))
    exchange: Mapped[str | None] = mapped_column(String(32))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
