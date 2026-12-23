from datetime import datetime
from decimal import Decimal

from sqlalchemy import DateTime, ForeignKey, Numeric, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class NoobModeConfig(Base):
    """Noob mode configuration for a user: trading amount, risk tolerance, horizon."""
    __tablename__ = "noob_mode_configs"
    __table_args__ = (UniqueConstraint("user_id", name="uq_noob_mode_configs_user_id"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    enabled: Mapped[bool] = mapped_column(nullable=False, default=False)
    amount_usd: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    risk_tier: Mapped[str] = mapped_column(String(16), nullable=False)  # "low", "medium", "high"
    horizon: Mapped[str] = mapped_column(String(16), nullable=False)  # "day", "week", "month"
    paused_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, onupdate=func.now()
    )
