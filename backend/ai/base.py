"""
Provider-agnostic pieces of the AI layer: the analyst interface, the
get_analyst() factory that picks Anthropic or OpenAI from the AI_PROVIDER
system setting, ai_enabled(), the shared exception tuples, and the audit
logger both analysts delegate to.
"""
import logging
from typing import Protocol

import anthropic
import openai
from anthropic.types import MessageParam

logger = logging.getLogger(__name__)

AI_AUTH_ERRORS = (anthropic.AuthenticationError, openai.AuthenticationError)
AI_API_ERRORS = (anthropic.APIError, openai.APIError)


# Used when no AI_MODEL has been selected. Keep in sync with AI_MODELS' `default`
# entries in frontend/src/pages/Settings.tsx.
DEFAULT_MODELS = {"anthropic": "claude-sonnet-5", "openai": "gpt-5.6-terra"}


class AnalystProtocol(Protocol):
    """The methods every provider's analyst implements."""

    def get_trade_setup(self, symbol: str, context: dict) -> dict: ...
    def generate_daily_brief(self, market_context: dict) -> str: ...
    def generate_earnings_playbook(self, symbol: str, context: dict, earnings_event: dict) -> str: ...
    def analyze_portfolio_risk(self, positions: list[dict], market_context: dict) -> str: ...
    def recommend_hedges(self, risk_snapshot: dict, positions: list[dict]) -> str: ...
    def generate_sector_rotation(self, market_context: dict) -> str: ...
    def trade_post_mortem(self, trade: dict, notes: str | None = None) -> str: ...
    def weekly_digest(self, stats: dict, slices: dict, edge_findings: list[dict]) -> str: ...
    def chat(self, messages: list[MessageParam]) -> str: ...


def fresh_setting(key: str, fresh: bool = True) -> str:
    """Read a setting, bypassing the per-process cache when fresh is True. The
    provider/model/key can be switched from the API process at any time; AI
    calls are infrequent, so read them straight from the DB and every call
    (Celery worker/beat included) follows the user's latest selection at once
    instead of up to the cache TTL later."""
    from app.core.system_settings import get_effective_setting, invalidate_effective_setting_cache
    if fresh:
        invalidate_effective_setting_cache(key)
    return get_effective_setting(key)


def _active_provider(fresh: bool = True) -> str:
    return (fresh_setting("AI_PROVIDER", fresh=fresh) or "anthropic").strip().lower()


def ai_enabled(fresh: bool = True) -> bool:
    """True when the *active* provider's API key is configured.

    Historically a pure in-memory check that could never fail; callers
    rely on that to return a clean "not configured" response instead of
    handling an exception. get_effective_setting is DB-backed and can raise
    (OperationalError, RuntimeError, ValueError), so treat any failure to
    resolve the setting the same as "not configured" rather than crashing
    the caller."""
    try:
        key = "OPENAI_API_KEY" if _active_provider(fresh=fresh) == "openai" else "ANTHROPIC_API_KEY"
        return bool(fresh_setting(key, fresh=fresh))
    except Exception:
        logger.warning("ai_enabled: could not resolve settings, treating as disabled", exc_info=True)
        return False


def model_belongs_to(provider: str, model: str) -> bool:
    """Anthropic model ids all start with "claude"; no OpenAI id does."""
    return model.lower().startswith("claude") == (provider == "anthropic")


def effective_model(provider: str) -> str:
    """The single model used for every call: the AI_MODEL setting, or the
    provider's default when none has been selected. A model saved for the
    *other* provider (left over from before the user switched) doesn't count
    as a selection for this one."""
    model = (fresh_setting("AI_MODEL") or "").strip()
    return model if model and model_belongs_to(provider, model) else DEFAULT_MODELS[provider]


def get_analyst(user_email: str | None = None, source: str = "celery_beat") -> AnalystProtocol:
    language = response_language(user_email)
    if _active_provider() == "openai":
        from ai.openai_client import OpenAiAnalyst
        return OpenAiAnalyst(user_email=user_email, source=source, language=language)
    from ai.claude_client import ClaudeAnalyst
    return ClaudeAnalyst(user_email=user_email, source=source, language=language)


def response_language(user_email: str | None = None) -> str:
    """Return the requesting user's language, or the sole administrator's
    saved preference for scheduled jobs that have no HTTP caller."""
    try:
        from sqlalchemy import select
        from sqlalchemy.orm import Session

        from app.core.database import sync_engine
        from app.models.user import User
        with Session(sync_engine) as session:
            stmt = select(User.preferred_language)
            stmt = stmt.where(User.email == user_email) if user_email else stmt.where(User.is_admin.is_(True))
            language = session.execute(stmt.limit(1)).scalar_one_or_none()
        return "zh-TW" if language == "zh-TW" else "en"
    except Exception:
        logger.warning("Could not resolve AI response language; using English", exc_info=True)
        return "en"


def ai_error_detail(exc: Exception) -> str:
    """Pull the human-readable message out of a provider API error body,
    e.g. "Your credit balance is too low..." instead of just the exception
    class name. Anthropic nests it at body["error"]["message"]; the OpenAI SDK
    sets body to the inner error object, so the message is at body["message"]."""
    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict) and error.get("message"):
            return str(error["message"])
        if body.get("message"):
            return str(body["message"])
    return str(exc)


def log_ai_call(method: str, model: str, request_data: dict, response_data,
                user_email: str | None, source: str) -> None:
    """Best-effort audit log — a logging failure must never break the AI
    call whose result is already computed and about to be returned.

    request_data/response_data are encrypted at rest (see AiCallLog's
    docstring) — a missing/misconfigured SETTINGS_ENCRYPTION_KEY degrades
    to skipping the log entirely rather than falling back to storing the
    payload in the clear."""
    import json

    from sqlalchemy.orm import Session

    from app.core.database import sync_engine
    from app.core.encryption import encrypt
    from app.models.ai_call_log import AiCallLog

    try:
        safe_request = json.dumps(request_data, default=str)
        safe_response = (
            json.dumps(response_data, default=str) if response_data is not None else None
        )
        with Session(sync_engine) as session:
            session.add(AiCallLog(
                method=method, model=model,
                request_data=encrypt(safe_request),
                response_data=encrypt(safe_response) if safe_response is not None else None,
                user_email=user_email, source=source,
            ))
            session.commit()
    except Exception:
        logger.warning("AI call logging failed for %s", method, exc_info=True)
