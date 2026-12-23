"""
OpenAI integration for the AI intelligence layer — the alternative provider
to ai/claude_client.py, selected via the AI_PROVIDER system setting.

Uses the Chat Completions API. Every call uses the single model configured
in the AI_MODEL system setting. The analyst system prompt is a plain system
message: OpenAI caches long shared prefixes automatically server-side, so
there is no cache_control equivalent to annotate (an intentional difference
from ClaudeAnalyst, not a gap). max_completion_tokens is used instead of the
deprecated max_tokens because AI_MODEL is free-text and may name a reasoning
model that rejects max_tokens. Transient failures are retried with
exponential backoff via tenacity, same as ClaudeAnalyst.
"""
import json
import logging
import time

import openai
from anthropic.types import MessageParam
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from ai.base import effective_model, fresh_setting, log_ai_call
from ai.prompts import (
    ANALYST_SYSTEM_PROMPT,
    TRADE_SETUP_SCHEMA,
    TRADE_SETUP_TOOL_DESCRIPTION,
    TRADE_SETUP_TOOL_NAME,
    build_daily_brief_prompt,
    build_earnings_playbook_prompt,
    build_hedge_prompt,
    build_portfolio_risk_prompt,
    build_post_mortem_prompt,
    build_sector_rotation_prompt,
    build_trade_setup_prompt,
    build_weekly_digest_prompt,
)

TRADE_SETUP_TOOL = {
    "type": "function",
    "function": {
        "name": TRADE_SETUP_TOOL_NAME,
        "description": TRADE_SETUP_TOOL_DESCRIPTION,
        "parameters": TRADE_SETUP_SCHEMA,
    },
}

logger = logging.getLogger(__name__)

_RETRYABLE = (
    openai.APIConnectionError,
    openai.RateLimitError,        # 429
    openai.InternalServerError,   # 5xx
)

# Models that rejected function tools at default reasoning effort, mapped to the
# monotonic time the workaround expires. Remembered per process so only the first
# trade setup pays for the rejected request; expiry lets us re-probe in case
# OpenAI fixes the model.
_REASONING_NONE_TTL_SECONDS = 6 * 3600
_NEEDS_REASONING_NONE: dict[str, float] = {}


def _needs_reasoning_none(model: str) -> bool:
    expires = _NEEDS_REASONING_NONE.get(model)
    if expires is None:
        return False
    if time.monotonic() >= expires:
        del _NEEDS_REASONING_NONE[model]
        return False
    return True

_retryable = retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(min=1, max=10),
    retry=retry_if_exception_type(_RETRYABLE),
    reraise=True,
)


class OpenAiAnalyst:
    """Thin wrapper over the OpenAI SDK for all platform AI features."""

    def __init__(self, user_email: str | None = None, source: str = "celery_beat", language: str = "en"):
        api_key = fresh_setting("OPENAI_API_KEY")
        if not api_key:
            raise RuntimeError("OPENAI_API_KEY is not configured")
        self._client = openai.OpenAI(api_key=api_key)
        self._model = effective_model("openai")
        self._user_email = user_email
        self._source = source
        self._system_prompt = ANALYST_SYSTEM_PROMPT + (
            "\n\nRespond in Traditional Chinese (Taiwan), while preserving ticker symbols, numeric values, and required schema enums."
            if language == "zh-TW" else "")

    def _log(self, method: str, model: str, request_data: dict, response_data) -> None:
        log_ai_call(method, model, request_data, response_data, self._user_email, self._source)

    def _complete(self, messages: list, max_tokens: int, **kwargs):
        return self._client.chat.completions.create(
            model=self._model,
            max_completion_tokens=max_tokens,
            messages=[{"role": "system", "content": self._system_prompt}, *messages],
            **kwargs,
        )

    def _text(self, response) -> str:
        return response.choices[0].message.content or ""

    def _ask(self, method: str, prompt: str, max_tokens: int, request_data: dict) -> str:
        response = self._complete([{"role": "user", "content": prompt}], max_tokens)
        text = self._text(response)
        self._log(method, self._model, request_data, text)
        return text

    @_retryable
    def get_trade_setup(self, symbol: str, context: dict) -> dict:
        messages = [{"role": "user", "content": build_trade_setup_prompt(symbol, context)}]
        kwargs = {
            "tools": [TRADE_SETUP_TOOL],
            "tool_choice": {"type": "function", "function": {"name": TRADE_SETUP_TOOL_NAME}},
        }
        if _needs_reasoning_none(self._model):
            kwargs["reasoning_effort"] = "none"
        try:
            response = self._complete(messages, 6000, **kwargs)
        except openai.BadRequestError as exc:
            # Some reasoning models (e.g. gpt-5.6-terra) default to a reasoning
            # effort that Chat Completions rejects alongside function tools.
            if getattr(exc, "param", None) != "reasoning_effort" or "reasoning_effort" in kwargs:
                raise
            _NEEDS_REASONING_NONE[self._model] = time.monotonic() + _REASONING_NONE_TTL_SECONDS
            logger.warning("OpenAI model %s rejected function tools at default reasoning effort; "
                           "using reasoning_effort=none for %dh", self._model,
                           _REASONING_NONE_TTL_SECONDS // 3600)
            response = self._complete(messages, 6000, reasoning_effort="none", **kwargs)
        # tool_choice forces the function, so a tool call is guaranteed
        result = json.loads(response.choices[0].message.tool_calls[0].function.arguments)
        self._log("get_trade_setup", self._model, {"symbol": symbol, "context": context}, result)
        return result

    @_retryable
    def generate_daily_brief(self, market_context: dict) -> str:
        return self._ask("generate_daily_brief", build_daily_brief_prompt(market_context),
                         10000, {"market_context": market_context})

    @_retryable
    def generate_earnings_playbook(self, symbol: str, context: dict, earnings_event: dict) -> str:
        return self._ask("generate_earnings_playbook",
                         build_earnings_playbook_prompt(symbol, context, earnings_event), 8000,
                         {"symbol": symbol, "context": context, "earnings_event": earnings_event})

    @_retryable
    def analyze_portfolio_risk(self, positions: list[dict], market_context: dict) -> str:
        return self._ask("analyze_portfolio_risk",
                         build_portfolio_risk_prompt(positions, market_context), 8000,
                         {"positions": positions, "market_context": market_context})

    @_retryable
    def recommend_hedges(self, risk_snapshot: dict, positions: list[dict]) -> str:
        return self._ask("recommend_hedges", build_hedge_prompt(risk_snapshot, positions), 6000,
                         {"risk_snapshot": risk_snapshot, "positions": positions})

    @_retryable
    def generate_sector_rotation(self, market_context: dict) -> str:
        return self._ask("generate_sector_rotation", build_sector_rotation_prompt(market_context),
                         8000, {"market_context": market_context})

    @_retryable
    def trade_post_mortem(self, trade: dict, notes: str | None = None) -> str:
        """§11.4 three-paragraph post-mortem of a closed trade."""
        return self._ask("trade_post_mortem", build_post_mortem_prompt(trade, notes), 4000,
                         {"trade": trade, "notes": notes})

    @_retryable
    def weekly_digest(self, stats: dict, slices: dict, edge_findings: list[dict]) -> str:
        """Sunday performance digest over the whole journal."""
        return self._ask("weekly_digest",
                         build_weekly_digest_prompt(stats, slices, edge_findings), 8000,
                         {"stats": stats, "slices": slices, "edge_findings": edge_findings})

    @_retryable
    def chat(self, messages: list[MessageParam]) -> str:
        """Interactive trade chat."""
        response = self._complete(list(messages), 4000)
        text = self._text(response)
        self._log("chat", self._model, {"messages": messages}, text)
        return text
