"""
Claude API integration for the AI intelligence layer.

Every call uses the single model configured in the AI_MODEL system setting.

Cost/robustness patterns: the analyst system prompt is sent with
cache_control so eligible prefixes are served from the prompt cache, the
trade setup generator forces a tool so output is guaranteed-schema JSON, and
transient API failures (connection errors, 429, 5xx/529 overload) are retried
with exponential backoff via tenacity.
"""
import anthropic
from anthropic.types import MessageParam, TextBlockParam, ToolParam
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

TRADE_SETUP_TOOL: ToolParam = {
    "name": TRADE_SETUP_TOOL_NAME,
    "description": TRADE_SETUP_TOOL_DESCRIPTION,
    "input_schema": TRADE_SETUP_SCHEMA,
}

CACHED_SYSTEM: list[TextBlockParam] = [{
    "type": "text",
    "text": ANALYST_SYSTEM_PROMPT,
    "cache_control": {"type": "ephemeral"},
}]

_RETRYABLE = (
    anthropic.APIConnectionError,
    anthropic.RateLimitError,        # 429
    anthropic.InternalServerError,   # 5xx incl. 529 overloaded
)

_retryable = retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(min=1, max=10),
    retry=retry_if_exception_type(_RETRYABLE),
    reraise=True,
)


class ClaudeAnalyst:
    """Thin wrapper over the Anthropic SDK for all platform AI features."""

    def __init__(self, user_email: str | None = None, source: str = "celery_beat", language: str = "en"):
        api_key = fresh_setting("ANTHROPIC_API_KEY")
        if not api_key:
            raise RuntimeError("ANTHROPIC_API_KEY is not configured")
        self._client = anthropic.Anthropic(api_key=api_key)
        self._model = effective_model("anthropic")
        self._user_email = user_email
        self._source = source
        instruction = "\n\nRespond in Traditional Chinese (Taiwan), while preserving ticker symbols, numeric values, and required schema enums." if language == "zh-TW" else ""
        self._system: list[TextBlockParam] = [{
            "type": "text",
            "text": ANALYST_SYSTEM_PROMPT + instruction,
            "cache_control": {"type": "ephemeral"},
        }]

    def _text(self, response) -> str:
        return "".join(block.text for block in response.content if block.type == "text")

    def _log(self, method: str, model: str, request_data: dict, response_data) -> None:
        log_ai_call(method, model, request_data, response_data, self._user_email, self._source)

    @_retryable
    def get_trade_setup(self, symbol: str, context: dict) -> dict:
        response = self._client.messages.create(
            model=self._model,
            max_tokens=6000,
            system=self._system,
            tools=[TRADE_SETUP_TOOL],
            tool_choice={"type": "tool", "name": "submit_trade_setup"},
            messages=[{"role": "user", "content": build_trade_setup_prompt(symbol, context)}],
        )
        # tool_choice forces the tool, so a tool_use block is guaranteed
        block = next(b for b in response.content if b.type == "tool_use")
        result = dict(block.input)
        self._log("get_trade_setup", self._model, {"symbol": symbol, "context": context}, result)
        return result

    @_retryable
    def generate_daily_brief(self, market_context: dict) -> str:
        response = self._client.messages.create(
            model=self._model,
            max_tokens=10000,
            system=self._system,
            messages=[{"role": "user", "content": build_daily_brief_prompt(market_context)}],
        )
        text = self._text(response)
        self._log("generate_daily_brief", self._model, {"market_context": market_context}, text)
        return text

    @_retryable
    def generate_earnings_playbook(self, symbol: str, context: dict, earnings_event: dict) -> str:
        response = self._client.messages.create(
            model=self._model,
            max_tokens=8000,
            system=self._system,
            messages=[{"role": "user",
                       "content": build_earnings_playbook_prompt(symbol, context, earnings_event)}],
        )
        text = self._text(response)
        self._log("generate_earnings_playbook", self._model,
                   {"symbol": symbol, "context": context, "earnings_event": earnings_event}, text)
        return text

    @_retryable
    def analyze_portfolio_risk(self, positions: list[dict], market_context: dict) -> str:
        response = self._client.messages.create(
            model=self._model,
            max_tokens=8000,
            system=self._system,
            messages=[{"role": "user",
                       "content": build_portfolio_risk_prompt(positions, market_context)}],
        )
        text = self._text(response)
        self._log("analyze_portfolio_risk", self._model,
                   {"positions": positions, "market_context": market_context}, text)
        return text

    @_retryable
    def recommend_hedges(self, risk_snapshot: dict, positions: list[dict]) -> str:
        response = self._client.messages.create(
            model=self._model,
            max_tokens=6000,
            system=self._system,
            messages=[{"role": "user",
                       "content": build_hedge_prompt(risk_snapshot, positions)}],
        )
        text = self._text(response)
        self._log("recommend_hedges", self._model,
                   {"risk_snapshot": risk_snapshot, "positions": positions}, text)
        return text

    @_retryable
    def generate_sector_rotation(self, market_context: dict) -> str:
        response = self._client.messages.create(
            model=self._model,
            max_tokens=8000,
            system=self._system,
            messages=[{"role": "user", "content": build_sector_rotation_prompt(market_context)}],
        )
        text = self._text(response)
        self._log("generate_sector_rotation", self._model, {"market_context": market_context}, text)
        return text

    @_retryable
    def trade_post_mortem(self, trade: dict, notes: str | None = None) -> str:
        """§11.4 three-paragraph post-mortem of a closed trade."""
        response = self._client.messages.create(
            model=self._model,
            max_tokens=4000,
            system=self._system,
            messages=[{"role": "user", "content": build_post_mortem_prompt(trade, notes)}],
        )
        text = self._text(response)
        self._log("trade_post_mortem", self._model, {"trade": trade, "notes": notes}, text)
        return text

    @_retryable
    def weekly_digest(self, stats: dict, slices: dict, edge_findings: list[dict]) -> str:
        """Sunday performance digest over the whole journal."""
        response = self._client.messages.create(
            model=self._model,
            max_tokens=8000,
            system=self._system,
            messages=[{"role": "user",
                       "content": build_weekly_digest_prompt(stats, slices, edge_findings)}],
        )
        text = self._text(response)
        self._log("weekly_digest", self._model,
                   {"stats": stats, "slices": slices, "edge_findings": edge_findings}, text)
        return text

    @_retryable
    def chat(self, messages: list[MessageParam]) -> str:
        """Interactive trade chat."""
        response = self._client.messages.create(
            model=self._model,
            max_tokens=4000,
            system=self._system,
            messages=messages,
        )
        text = self._text(response)
        self._log("chat", self._model, {"messages": messages}, text)
        return text
