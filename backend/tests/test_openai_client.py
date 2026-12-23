"""Tests for OpenAiAnalyst — the openai client boundary and the audit logger
are mocked (real logging is covered once in test_ai_base.py)."""
import json
from types import SimpleNamespace

import pytest

MODEL = "gpt-test-model"


def _response(content=None, tool_arguments=None):
    tool_calls = None
    if tool_arguments is not None:
        tool_calls = [SimpleNamespace(function=SimpleNamespace(arguments=tool_arguments))]
    message = SimpleNamespace(content=content, tool_calls=tool_calls)
    return SimpleNamespace(choices=[SimpleNamespace(message=message)])


def _mock_settings(mocker, **overrides):
    values = {"OPENAI_API_KEY": "test-key", "AI_MODEL": MODEL, **overrides}
    mocker.patch("app.core.system_settings.get_effective_setting",
                 side_effect=lambda key: values.get(key, ""))


@pytest.fixture(autouse=True)
def _reset_reasoning_none_cache(mocker):
    import ai.openai_client as oc

    mocker.patch.object(oc, "_NEEDS_REASONING_NONE", {})


@pytest.fixture
def analyst(mocker):
    """OpenAiAnalyst with a mocked openai client, a fake API key, and a
    captured audit logger."""
    _mock_settings(mocker)
    mock_client = mocker.MagicMock()
    mocker.patch("ai.openai_client.openai.OpenAI", return_value=mock_client)
    log = mocker.patch("ai.openai_client.log_ai_call")
    from ai.openai_client import OpenAiAnalyst
    wrapper = OpenAiAnalyst()
    wrapper.log = log  # type: ignore[attr-defined]
    return wrapper, mock_client


def test_analyst_requires_api_key(mocker):
    _mock_settings(mocker, OPENAI_API_KEY="")
    from ai.openai_client import OpenAiAnalyst
    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        OpenAiAnalyst()


def test_trade_setup_forces_function_and_parses_arguments(analyst):
    wrapper, mock_client = analyst
    setup_input = {"thesis": "Breakout", "entry_low": 100, "entry_high": 102,
                   "target_primary": 115, "stop_loss": 95, "risk_reward": 3.0,
                   "confidence": "High", "key_risks": ["macro"]}
    mock_client.chat.completions.create.return_value = _response(
        tool_arguments=json.dumps(setup_input))

    result = wrapper.get_trade_setup("NVDA", {"composite_score": 80})

    assert result == setup_input
    kwargs = mock_client.chat.completions.create.call_args.kwargs
    assert kwargs["model"] == MODEL
    assert kwargs["tool_choice"] == {"type": "function", "function": {"name": "submit_trade_setup"}}
    tool = kwargs["tools"][0]
    assert tool["type"] == "function"
    assert tool["function"]["name"] == "submit_trade_setup"
    assert "thesis" in tool["function"]["parameters"]["properties"]


def test_trade_setup_retries_with_reasoning_none_when_tools_rejected(analyst):
    import openai
    wrapper, mock_client = analyst
    err = openai.BadRequestError(
        "Function tools with reasoning_effort are not supported",
        response=SimpleNamespace(request=None, status_code=400, headers={}),
        body={"param": "reasoning_effort"})
    mock_client.chat.completions.create.side_effect = [
        err, _response(tool_arguments=json.dumps({"thesis": "x"}))]

    assert wrapper.get_trade_setup("NVDA", {}) == {"thesis": "x"}
    calls = mock_client.chat.completions.create.call_args_list
    assert "reasoning_effort" not in calls[0].kwargs
    assert calls[1].kwargs["reasoning_effort"] == "none"


def test_trade_setup_remembers_model_needs_reasoning_none(analyst):
    import openai
    wrapper, mock_client = analyst
    err = openai.BadRequestError(
        "Function tools with reasoning_effort are not supported",
        response=SimpleNamespace(request=None, status_code=400, headers={}),
        body={"param": "reasoning_effort"})
    mock_client.chat.completions.create.side_effect = [
        err, _response(tool_arguments=json.dumps({"thesis": "x"})),
        _response(tool_arguments=json.dumps({"thesis": "y"}))]

    wrapper.get_trade_setup("NVDA", {})
    assert wrapper.get_trade_setup("AAPL", {}) == {"thesis": "y"}
    calls = mock_client.chat.completions.create.call_args_list
    assert len(calls) == 3  # second setup skips the rejected request
    assert calls[2].kwargs["reasoning_effort"] == "none"


def test_system_prompt_is_plain_system_message(analyst):
    from ai.prompts import ANALYST_SYSTEM_PROMPT
    wrapper, mock_client = analyst
    mock_client.chat.completions.create.return_value = _response("brief")
    wrapper.generate_daily_brief({"vix": 15})
    messages = mock_client.chat.completions.create.call_args.kwargs["messages"]
    assert messages[0] == {"role": "system", "content": ANALYST_SYSTEM_PROMPT}
    assert messages[1]["role"] == "user"


def test_uses_max_completion_tokens_not_max_tokens(analyst):
    """Reasoning models (o1/o3-style) reject the deprecated max_tokens."""
    wrapper, mock_client = analyst
    mock_client.chat.completions.create.return_value = _response("brief")
    wrapper.generate_daily_brief({})
    kwargs = mock_client.chat.completions.create.call_args.kwargs
    assert kwargs["max_completion_tokens"] == 10000
    assert "max_tokens" not in kwargs


@pytest.mark.parametrize("method,args,tokens", [
    ("generate_daily_brief", ({"vix": 15},), 10000),
    ("generate_earnings_playbook", ("AAPL", {}, {"date": "2026-10-01"}), 8000),
    ("analyze_portfolio_risk", ([{"symbol": "AAPL"}], {}), 8000),
    ("recommend_hedges", ({}, [{"symbol": "AAPL"}]), 6000),
    ("generate_sector_rotation", ({},), 8000),
    ("trade_post_mortem", ({"symbol": "AAPL"}, "notes"), 4000),
    ("weekly_digest", ({}, {}, []), 8000),
])
def test_text_methods_return_content_with_configured_model(analyst, method, args, tokens):
    wrapper, mock_client = analyst
    mock_client.chat.completions.create.return_value = _response("the text")
    assert getattr(wrapper, method)(*args) == "the text"
    kwargs = mock_client.chat.completions.create.call_args.kwargs
    assert kwargs["model"] == MODEL
    assert kwargs["max_completion_tokens"] == tokens


def test_none_content_becomes_empty_string(analyst):
    wrapper, mock_client = analyst
    mock_client.chat.completions.create.return_value = _response(None)
    assert wrapper.generate_daily_brief({}) == ""


def test_chat_prepends_system_and_passes_history(analyst):
    wrapper, mock_client = analyst
    mock_client.chat.completions.create.return_value = _response("reply")
    history = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "yo"},
               {"role": "user", "content": "SPY?"}]
    assert wrapper.chat(history) == "reply"
    kwargs = mock_client.chat.completions.create.call_args.kwargs
    assert kwargs["model"] == MODEL
    assert kwargs["max_completion_tokens"] == 4000
    assert kwargs["messages"][0]["role"] == "system"
    assert kwargs["messages"][1:] == history


def test_retries_on_rate_limit(analyst, mocker):
    import openai
    wrapper, mock_client = analyst
    err = openai.RateLimitError(
        message="rate limited",
        response=mocker.MagicMock(status_code=429, headers={}),
        body=None,
    )
    mock_client.chat.completions.create.side_effect = [err, _response("recovered")]
    assert wrapper.generate_daily_brief({}) == "recovered"
    assert mock_client.chat.completions.create.call_count == 2


def test_logs_call_with_model_user_and_source(mocker):
    _mock_settings(mocker)
    mock_client = mocker.MagicMock()
    mocker.patch("ai.openai_client.openai.OpenAI", return_value=mock_client)
    log = mocker.patch("ai.openai_client.log_ai_call")
    mock_client.chat.completions.create.return_value = _response("reply")
    from ai.openai_client import OpenAiAnalyst
    OpenAiAnalyst(user_email="trader@example.com", source="http").chat(
        [{"role": "user", "content": "hi"}])
    log.assert_called_once_with(
        "chat", MODEL, {"messages": [{"role": "user", "content": "hi"}]}, "reply",
        "trader@example.com", "http")


def test_uses_provider_default_model_when_none_selected(mocker):
    _mock_settings(mocker, AI_MODEL="")
    mock_client = mocker.MagicMock()
    mocker.patch("ai.openai_client.openai.OpenAI", return_value=mock_client)
    mocker.patch("ai.openai_client.log_ai_call")
    mock_client.chat.completions.create.return_value = _response("x")
    from ai.openai_client import OpenAiAnalyst
    OpenAiAnalyst().generate_daily_brief({})
    assert mock_client.chat.completions.create.call_args.kwargs["model"] == "gpt-5.6-terra"


def test_model_setting_is_stripped(mocker):
    _mock_settings(mocker, AI_MODEL=f"  {MODEL}\n")
    mock_client = mocker.MagicMock()
    mocker.patch("ai.openai_client.openai.OpenAI", return_value=mock_client)
    mocker.patch("ai.openai_client.log_ai_call")
    mock_client.chat.completions.create.return_value = _response("x")
    from ai.openai_client import OpenAiAnalyst
    OpenAiAnalyst().generate_daily_brief({})
    assert mock_client.chat.completions.create.call_args.kwargs["model"] == MODEL


def test_reasoning_none_workaround_expires(analyst, mocker):
    import ai.openai_client as oc
    wrapper, mock_client = analyst
    oc._NEEDS_REASONING_NONE[wrapper._model] = 100.0
    mocker.patch.object(oc.time, "monotonic", return_value=99.0)
    assert oc._needs_reasoning_none(wrapper._model)
    mocker.patch.object(oc.time, "monotonic", return_value=100.0)
    assert not oc._needs_reasoning_none(wrapper._model)
    assert wrapper._model not in oc._NEEDS_REASONING_NONE
