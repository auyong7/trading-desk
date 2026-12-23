from typing import Literal

from pydantic import BaseModel, Field


class SymbolRequest(BaseModel):
    symbol: str = Field(min_length=1, max_length=10)


class Position(BaseModel):
    symbol: str = Field(min_length=1, max_length=10)
    quantity: float
    cost_basis: float | None = None


class PortfolioRiskRequest(BaseModel):
    positions: list[Position] = Field(min_length=1, max_length=50)


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=8000)


class ChatRequest(BaseModel):
    messages: list[ChatMessage] = Field(min_length=1, max_length=40)
