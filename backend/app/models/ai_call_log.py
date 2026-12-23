from datetime import datetime

from sqlalchemy import Index, String, Text
from sqlalchemy.dialects.postgresql import TIMESTAMP
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.core.database import Base


class AiCallLog(Base):
    """Audit log of every AI-provider call made through ClaudeAnalyst,
    regardless of trigger (HTTP route, Celery beat schedule, or an admin's
    manual "Generate Now" click).

    request_data/response_data hold a Fernet token (ai.base.log_ai_call
    encrypts the JSON-serialized payload with the same
    SETTINGS_ENCRYPTION_KEY app/core/encryption.py uses) rather than plain
    JSONB — full prompts/context/responses can carry portfolio positions,
    market data, and the requesting user's email, and this table is an
    append-only audit trail (see the ai_call_logs_no_update_delete/
    ai_call_logs_no_truncate triggers) nothing in the app reads back today,
    so encrypting at rest costs nothing a reader depends on (audit
    2026-09-25 M-9)."""
    __tablename__ = "ai_call_logs"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    timestamp: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now(), nullable=False
    )
    method: Mapped[str] = mapped_column(String(64), nullable=False)
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    request_data: Mapped[str | None] = mapped_column(Text, nullable=True)
    response_data: Mapped[str | None] = mapped_column(Text, nullable=True)
    user_email: Mapped[str | None] = mapped_column(String(254), nullable=True)
    source: Mapped[str] = mapped_column(String(16), nullable=False)

    __table_args__ = (
        Index("ix_ai_call_logs_timestamp", "timestamp"),
        Index("ix_ai_call_logs_user_email", "user_email"),
    )
