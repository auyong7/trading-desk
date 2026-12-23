from datetime import datetime
from decimal import Decimal

from sqlalchemy import Boolean, DateTime, Integer, Numeric, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class Trade(Base):
    """
    Closed round-trip trade — the journal row (master plan §11.1).
    Populated by journal.builder from FIFO-paired filled orders.
    """
    __tablename__ = "trades"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(10), nullable=False, index=True)
    strategy: Mapped[str | None] = mapped_column(String(64))
    side: Mapped[str] = mapped_column(String(5), nullable=False, default="long")
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    entry_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    entry_price: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    entry_order_id: Mapped[str] = mapped_column(String(64), nullable=False)
    exit_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    exit_price: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    exit_order_id: Mapped[str] = mapped_column(String(64), nullable=False)
    commission: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False, default=0)
    realized_pnl: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    pnl_pct: Mapped[Decimal] = mapped_column(Numeric(12, 4), nullable=False)
    annualized_pnl_pct: Mapped[Decimal | None] = mapped_column(Numeric(14, 4))
    holding_days: Mapped[int] = mapped_column(Integer, nullable=False)
    exit_reason: Mapped[str | None] = mapped_column(String(24))
    entry_score: Mapped[Decimal | None] = mapped_column(Numeric(8, 2))
    setup_id: Mapped[str | None] = mapped_column(String(64))  # AI setup provenance, from orders.setup_id
    market_regime: Mapped[str | None] = mapped_column(String(24))
    cap_tier: Mapped[str | None] = mapped_column(String(16))
    sector: Mapped[str | None] = mapped_column(String(48))
    paper: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    post_mortem: Mapped[str | None] = mapped_column(Text)
    # Set when a late fill or split changed the pairing; excluded from every total.
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
