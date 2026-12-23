from typing import Literal

from pydantic import BaseModel, Field


class NoobModeConfigRequest(BaseModel):
    amount_usd: float = Field(gt=0)
    risk_tier: Literal["low", "medium", "high"]
    horizon: Literal["day", "week", "month"]
