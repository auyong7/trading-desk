from pydantic import BaseModel, Field


class StressPosition(BaseModel):
    symbol: str = Field(min_length=1, max_length=10)
    market_value: float = Field(gt=0)


class StressRequest(BaseModel):
    scenario: str | None = None  # one of SCENARIOS, or None with custom shock
    custom_shock_pct: float | None = Field(default=None, ge=-95, le=50)
    positions: list[StressPosition] | None = None  # default: live broker positions


class HedgeRequest(BaseModel):
    positions: list[StressPosition] | None = None
