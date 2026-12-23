"""
Shared Alpha Vantage key rotation for the platform's ingest pipeline.

Two independent free-tier keys are configured (ALPHA_VANTAGE_API_KEY,
ALPHA_VANTAGE_API_KEY_2) so ingest keeps working once one key's
25-requests/day cap is hit. edgar.py's earnings calendar and
alpha_vantage_sentiment.py's news sentiment both draw from this same pool,
since Alpha Vantage's daily cap is per-key, not per-feature.

This pool is separate from the Alpha-Vantage-MCP-Server connector key used
by the claude.ai Momentum Desk routine (see ALPHA_VANTAGE_API_KEY_MOMENTUM_SCAN
in .env) — never reuse that key here, and never reuse either of these here
in the connector.
"""
from app.core.config import settings
from app.core.rate_limiter import check_daily_limit, record_daily_api_call

_FREE_TIER_DAILY_CAP = 25
_KEYS = [
    ("alpha_vantage_key1", "ALPHA_VANTAGE_API_KEY"),
    ("alpha_vantage_key2", "ALPHA_VANTAGE_API_KEY_2"),
]


def get_alpha_vantage_key() -> str | None:
    """
    Return the first configured Alpha Vantage key that still has daily
    budget remaining, claiming a slot for the caller. None if every
    configured key is unset or exhausted for the day.
    """
    for provider, attr in _KEYS:
        key = getattr(settings, attr)
        if not key:
            continue
        if check_daily_limit(provider, _FREE_TIER_DAILY_CAP):
            record_daily_api_call(provider)
            return key
    return None


def has_alpha_vantage_key() -> bool:
    """True if at least one Alpha Vantage key is configured, regardless of remaining budget."""
    return bool(settings.ALPHA_VANTAGE_API_KEY or settings.ALPHA_VANTAGE_API_KEY_2)
