from datetime import datetime
from decimal import Decimal

from sqlalchemy import Boolean, DateTime, Numeric, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class Order(Base):
    """Execution audit trail: one row per broker order, kept in sync by sync_order_status."""
    __tablename__ = "orders"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    # Created before the broker call, so an ambiguous network failure is
    # recoverable instead of becoming an untracked live order.
    broker_order_id: Mapped[str | None] = mapped_column(String(64), unique=True, index=True)
    client_order_id: Mapped[str | None] = mapped_column(String(64))
    idempotency_key: Mapped[str | None] = mapped_column(String(64), unique=True, index=True)
    submission_state: Mapped[str] = mapped_column(String(32), nullable=False, default="submitted")
    symbol: Mapped[str] = mapped_column(String(10), nullable=False, index=True)
    side: Mapped[str] = mapped_column(String(4), nullable=False)
    qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    filled_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False, default=0)
    order_type: Mapped[str] = mapped_column(String(16), nullable=False)
    order_class: Mapped[str | None] = mapped_column(String(16))
    limit_price: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    stop_price: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    take_profit_price: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    stop_loss_price: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    status: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    strategy: Mapped[str | None] = mapped_column(String(64))
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="manual")  # "manual" | "automation"
    entry_score: Mapped[Decimal | None] = mapped_column(Numeric(8, 2))  # composite at submission
    setup_id: Mapped[str | None] = mapped_column(String(64))            # AI setup provenance
    paper: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    filled_avg_price: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    submitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    # Broker's fill timestamp; the journal orders fills by it (updated_at is poll time).
    filled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Bracket parent only: set once every exit leg is final, so the leg poll skips it.
    legs_settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
