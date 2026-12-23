"""
Data serving API: OHLCV, universe, screener, and macro endpoints.
All routes require a valid JWT bearer token.
"""
from fastapi import APIRouter

from app.api.data import fundamentals, macro, ohlcv, screener, sentiment, symbols, watchlists

router = APIRouter(prefix="/data", tags=["data"])
for _module in (ohlcv, screener, watchlists, macro, symbols, sentiment, fundamentals):
    router.include_router(_module.router)
