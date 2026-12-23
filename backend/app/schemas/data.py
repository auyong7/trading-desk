from typing import Literal

from pydantic import BaseModel, Field


class OhlcvRefresh(BaseModel):
    symbol: str = Field(min_length=1, max_length=10)
    timeframe: str = "1d"


class WatchlistCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class WatchlistSymbolCreate(BaseModel):
    symbol: str = Field(min_length=1, max_length=10)


class WatchlistReorder(BaseModel):
    symbols: list[str]


class AlertCreate(BaseModel):
    symbol: str = Field(min_length=1, max_length=10)
    kind: Literal["price_above", "price_below", "score_above", "score_below"]
    threshold: float = Field(gt=0)
