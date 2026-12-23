"""Tests for ClaudeAnalyst — the anthropic client boundary is mocked."""
from types import SimpleNamespace

import pytest


def _fake_response(blocks):
    return SimpleNamespace(content=blocks)


def _text_block(text):
    return SimpleNamespace(type="text", text=text)


def _tool_block(tool_input):
    return SimpleNamespace(type="tool_use", name="submit_trade_setup", input=tool_input)


MODEL = "claude-test-model"


def _mock_settings(mocker):
    """Fake API key + a distinctive AI_MODEL so tests can tell it was read."""
    values = {"ANTHROPIC_API_KEY": "test-key", "AI_MODEL": MODEL}
    mocker.patch("app.core.system_settings.get_effective_setting",
                 side_effect=lambda key: values.get(key, ""))


@pytest.fixture
def analyst(mocker):
    """ClaudeAnalyst with a mocked anthropic client and a fake API key."""
    _mock_settings(mocker)
    mock_client = mocker.MagicMock()
    mocker.patch("ai.claude_client.anthropic.Anthropic", return_value=mock_client)
    from ai.claude_client import ClaudeAnalyst
    return ClaudeAnalyst(), mock_client


def test_analyst_requires_api_key(mock_effective_setting):
    mock_effective_setting(setting="")
    from ai.claude_client import ClaudeAnalyst
    with pytest.raises(RuntimeError):
        ClaudeAnalyst()


def test_trade_setup_forces_tool_and_returns_input(analyst):
    wrapper, mock_client = analyst
    setup_input = {"thesis": "Breakout", "entry_low": 100, "entry_high": 102,
                   "target_primary": 115, "stop_loss": 95, "risk_reward": 3.0,
                   "confidence": "High", "key_risks": ["macro"]}
    mock_client.messages.create.return_value = _fake_response([_tool_block(setup_input)])

    result = wrapper.get_trade_setup("NVDA", {"composite_score": 80})

    assert result == setup_input
    kwargs = mock_client.messages.create.call_args.kwargs
    assert kwargs["model"] == MODEL
    assert kwargs["tool_choice"] == {"type": "tool", "name": "submit_trade_setup"}
    assert kwargs["tools"][0]["name"] == "submit_trade_setup"


def test_system_prompt_is_cache_marked(analyst):
    wrapper, mock_client = analyst
    mock_client.messages.create.return_value = _fake_response([_text_block("brief")])
    wrapper.generate_daily_brief({"vix": 15})
    system = mock_client.messages.create.call_args.kwargs["system"]
    assert system[0]["cache_control"] == {"type": "ephemeral"}


def test_daily_brief_uses_configured_model_and_returns_text(analyst):
    wrapper, mock_client = analyst
    mock_client.messages.create.return_value = _fake_response(
        [_text_block("# Brief\n"), _text_block("Content")]
    )
    brief = wrapper.generate_daily_brief({"vix": 15})
    assert brief == "# Brief\nContent"
    assert mock_client.messages.create.call_args.kwargs["model"] == MODEL


def test_chat_uses_configured_model(analyst):
    wrapper, mock_client = analyst
    mock_client.messages.create.return_value = _fake_response([_text_block("hi")])
    wrapper.chat([{"role": "user", "content": "Compare MSFT vs GOOG fundamentals right now"}])
    assert mock_client.messages.create.call_args.kwargs["model"] == MODEL


def test_uses_provider_default_model_when_none_selected(mocker):
    mocker.patch("app.core.system_settings.get_effective_setting",
                 side_effect=lambda key: {"ANTHROPIC_API_KEY": "test-key"}.get(key, ""))
    mock_client = mocker.MagicMock()
    mocker.patch("ai.claude_client.anthropic.Anthropic", return_value=mock_client)
    mock_client.messages.create.return_value = _fake_response([_text_block("hi")])
    from ai.claude_client import ClaudeAnalyst
    ClaudeAnalyst().chat([{"role": "user", "content": "hi"}])
    assert mock_client.messages.create.call_args.kwargs["model"] == "claude-sonnet-5"


def test_post_mortem_uses_configured_model(analyst):
    wrapper, mock_client = analyst
    mock_client.messages.create.return_value = _fake_response([_text_block("pm")])
    wrapper.trade_post_mortem({"symbol": "AAPL"})
    assert mock_client.messages.create.call_args.kwargs["model"] == MODEL


def test_retries_on_rate_limit(analyst, mocker):
    import anthropic
    wrapper, mock_client = analyst
    err = anthropic.RateLimitError(
        message="rate limited",
        response=mocker.MagicMock(status_code=429, headers={}),
        body=None,
    )
    mock_client.messages.create.side_effect = [err, _fake_response([_text_block("recovered")])]
    assert wrapper.generate_daily_brief({}) == "recovered"
    assert mock_client.messages.create.call_count == 2


_logged: list[tuple] = []


def _read_ai_call_logs():
    return list(_logged)


@pytest.fixture(autouse=True)
def _capture_ai_call_logs(mocker):
    """ai_call_logs is the permanent API-usage audit trail (append-only, guarded
    by a DB trigger) — tests must never write to it. Capture what ClaudeAnalyst
    would have logged instead."""
    _logged.clear()

    def _record(method, model, request_data, response_data, user_email, source):
        _logged.append((method, model, source, user_email, request_data, response_data))

    mocker.patch("ai.claude_client.log_ai_call", side_effect=_record)


def test_defaults_to_celery_beat_source_with_no_user(analyst):
    wrapper, mock_client = analyst
    mock_client.messages.create.return_value = _fake_response([_text_block("brief")])
    wrapper.generate_daily_brief({"vix": 15})
    rows = _read_ai_call_logs()
    assert len(rows) == 1
    method, model, source, user_email, request_data, response_data = rows[0]
    assert method == "generate_daily_brief"
    assert model == MODEL
    assert source == "celery_beat"
    assert user_email is None
    assert request_data == {"market_context": {"vix": 15}}
    assert response_data == "brief"


def test_logs_user_email_and_source_when_provided(mocker):
    _mock_settings(mocker)
    mock_client = mocker.MagicMock()
    mocker.patch("ai.claude_client.anthropic.Anthropic", return_value=mock_client)
    mock_client.messages.create.return_value = _fake_response([_text_block("reply")])
    from ai.claude_client import ClaudeAnalyst
    wrapper = ClaudeAnalyst(user_email="trader@example.com", source="http")
    wrapper.chat([{"role": "user", "content": "hi"}])
    rows = _read_ai_call_logs()
    assert len(rows) == 1
    _, _, source, user_email, _, _ = rows[0]
    assert source == "http"
    assert user_email == "trader@example.com"


def test_logging_failure_does_not_break_the_call(analyst, mocker):
    """A logging failure (e.g. a DB hiccup) must never break an already-
    computed AI result that's about to be returned."""
    from ai.base import log_ai_call
    wrapper, mock_client = analyst
    mock_client.messages.create.return_value = _fake_response([_text_block("brief")])
    mocker.patch("ai.claude_client.log_ai_call", log_ai_call)  # the real one, not the recorder
    mocker.patch("sqlalchemy.orm.Session.commit", side_effect=RuntimeError("db down"))
    assert wrapper.generate_daily_brief({"vix": 15}) == "brief"
