from typing import Literal

from pydantic import BaseModel, Field, model_validator


class SignalRequest(BaseModel):
    symbol: str = Field(min_length=1, max_length=10)
    side: Literal["buy"] = "buy"  # long-only until shorting mechanics land
    entry_price: float = Field(gt=0)
    qty: int | None = Field(default=None, gt=0)
    order_type: Literal["market", "limit"] = "market"
    limit_price: float | None = Field(default=None, gt=0)
    stop_loss: float | None = Field(default=None, gt=0)
    take_profit: float | None = Field(default=None, gt=0)
    strategy: str | None = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def _limit_price_matches_order_type(self):
        if self.order_type == "limit" and self.limit_price is None:
            raise ValueError("limit_price is required for limit orders")
        if self.order_type == "market" and self.limit_price is not None:
            raise ValueError("limit_price is not allowed for market orders")
        return self


class SellRequest(BaseModel):
    symbol: str = Field(min_length=1, max_length=10)
    qty: int = Field(gt=0)
    order_type: Literal["market", "limit"] = "market"
    limit_price: float | None = Field(default=None, gt=0)


class CloseAllRequest(BaseModel):
    confirm: bool = False


class AutoExecuteRequest(BaseModel):
    enabled: bool


class PaperValidationRequest(BaseModel):
    paper_metrics: dict
    backtest_metrics: dict
    paper_days: int = Field(ge=0)
