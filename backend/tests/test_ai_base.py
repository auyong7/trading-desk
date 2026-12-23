"""Tests for ai.base — provider dispatch, provider-aware ai_enabled, shared
error/logging helpers."""
from types import SimpleNamespace

import anthropic
import openai
import pytest


def _settings(mocker, **values):
    """Patch the resolver with a per-key map; unlisted keys resolve to ''."""
    mocker.patch("app.core.system_settings.get_effective_setting",
                 side_effect=lambda key: values.get(key, ""))


def test_ai_enabled_checks_anthropic_key_when_provider_anthropic(mocker):
    from ai.base import ai_enabled
    _settings(mocker, AI_PROVIDER="anthropic", ANTHROPIC_API_KEY="sk-ant", OPENAI_API_KEY="")
    assert ai_enabled() is True
    _settings(mocker, AI_PROVIDER="anthropic", ANTHROPIC_API_KEY="", OPENAI_API_KEY="sk-oai")
    assert ai_enabled() is False


def test_ai_enabled_checks_openai_key_when_provider_openai(mocker):
    from ai.base import ai_enabled
    _settings(mocker, AI_PROVIDER="openai", ANTHROPIC_API_KEY="sk-ant", OPENAI_API_KEY="")
    assert ai_enabled() is False
    _settings(mocker, AI_PROVIDER="OpenAI", ANTHROPIC_API_KEY="", OPENAI_API_KEY="sk-oai")
    assert ai_enabled() is True


def test_ai_enabled_false_when_settings_unresolvable(mocker):
    from ai.base import ai_enabled
    mocker.patch("app.core.system_settings.get_effective_setting",
                 side_effect=RuntimeError("db down"))
    assert ai_enabled() is False


@pytest.mark.parametrize("provider,expected", [("anthropic", "claude-sonnet-5"), ("openai", "gpt-5.6-terra")])
def test_effective_model_defaults_per_provider_when_none_selected(mocker, provider, expected):
    from ai.base import effective_model
    _settings(mocker, AI_MODEL="")
    assert effective_model(provider) == expected
    _settings(mocker, AI_MODEL="   ")
    assert effective_model(provider) == expected


@pytest.mark.parametrize("provider,stored,expected", [
    ("openai", "claude-sonnet-5", "gpt-5.6-terra"),        # Claude model left over from before the switch
    ("anthropic", "gpt-5.6-sol", "claude-sonnet-5"),       # OpenAI model left over from before the switch
    ("openai", "gpt-4.1", "gpt-4.1"),                       # own-provider preference outside the dropdown is kept
    ("anthropic", "claude-opus-5-5", "claude-opus-5-5"),
])
def test_effective_model_ignores_a_model_belonging_to_the_other_provider(mocker, provider, stored, expected):
    from ai.base import effective_model
    _settings(mocker, AI_MODEL=stored)
    assert effective_model(provider) == expected


def test_get_analyst_uses_provider_default_after_switching_with_a_stale_model(mocker):
    from ai.base import get_analyst
    _settings(mocker, AI_PROVIDER="openai", OPENAI_API_KEY="sk-oai", AI_MODEL="claude-sonnet-5")
    mocker.patch("ai.openai_client.openai.OpenAI")
    assert get_analyst()._model == "gpt-5.6-terra"  # type: ignore[attr-defined]


def test_effective_model_uses_selected_model_stripped(mocker):
    from ai.base import effective_model
    _settings(mocker, AI_MODEL="  gpt-6-astra\n")
    assert effective_model("openai") == "gpt-6-astra"


def test_get_analyst_returns_claude_analyst_for_anthropic(mocker):
    from ai.base import get_analyst
    _settings(mocker, AI_PROVIDER="anthropic", ANTHROPIC_API_KEY="sk-ant")
    mocker.patch("ai.claude_client.anthropic.Anthropic")
    from ai.claude_client import ClaudeAnalyst
    analyst = get_analyst(user_email="a@b.c", source="http")
    assert isinstance(analyst, ClaudeAnalyst)
    assert analyst._user_email == "a@b.c"
    assert analyst._source == "http"


def test_get_analyst_returns_openai_analyst_for_openai(mocker):
    from ai.base import get_analyst
    _settings(mocker, AI_PROVIDER="openai", OPENAI_API_KEY="sk-oai", AI_MODEL="gpt-x")
    mocker.patch("ai.openai_client.openai.OpenAI")
    from ai.openai_client import OpenAiAnalyst
    assert isinstance(get_analyst(), OpenAiAnalyst)


def test_get_analyst_defaults_to_anthropic_when_provider_blank(mocker):
    from ai.base import get_analyst
    _settings(mocker, AI_PROVIDER="", ANTHROPIC_API_KEY="sk-ant")
    mocker.patch("ai.claude_client.anthropic.Anthropic")
    from ai.claude_client import ClaudeAnalyst
    assert isinstance(get_analyst(), ClaudeAnalyst)


def test_ai_error_detail_extracts_message_from_body():
    from ai.base import ai_error_detail
    exc = SimpleNamespace(body={"error": {"message": "credit balance too low"}})
    assert ai_error_detail(exc) == "credit balance too low"  # type: ignore[arg-type]


def test_ai_error_detail_extracts_message_from_unwrapped_openai_body():
    """The OpenAI SDK sets exc.body to the inner error object itself (no
    {"error": ...} wrapper), so the raw str(exc) — 'Error code: 401 - {...}' —
    must not leak to the UI."""
    from ai.base import ai_error_detail
    exc = SimpleNamespace(body={"message": "Incorrect API key provided: abc.", "type": "invalid_request_error"})
    assert ai_error_detail(exc) == "Incorrect API key provided: abc."  # type: ignore[arg-type]


def test_ai_error_detail_falls_back_to_str():
    from ai.base import ai_error_detail
    assert ai_error_detail(RuntimeError("boom")) == "boom"  # type: ignore[arg-type]


def test_error_tuples_cover_both_providers():
    from ai.base import AI_API_ERRORS, AI_AUTH_ERRORS
    assert anthropic.AuthenticationError in AI_AUTH_ERRORS
    assert openai.AuthenticationError in AI_AUTH_ERRORS
    assert anthropic.APIError in AI_API_ERRORS
    assert openai.APIError in AI_API_ERRORS


def test_log_ai_call_writes_row(mocker):
    """request_data/response_data are encrypted at rest (audit 2026-09-25
    M-9) — assert on the decrypted content, the same way a legitimate
    reader with SETTINGS_ENCRYPTION_KEY would recover it."""
    import json

    from ai.base import log_ai_call
    from app.core.encryption import decrypt
    session = mocker.MagicMock()
    mocker.patch("sqlalchemy.orm.Session", return_value=mocker.MagicMock(
        __enter__=mocker.MagicMock(return_value=session), __exit__=mocker.MagicMock(return_value=False)))
    log_ai_call("chat", "m1", {"q": 1}, "answer", "u@x.y", "http")
    row = session.add.call_args.args[0]
    assert (row.method, row.model, row.source, row.user_email) == ("chat", "m1", "http", "u@x.y")
    assert json.loads(decrypt(row.request_data)) == {"q": 1}
    assert json.loads(decrypt(row.response_data)) == "answer"
    session.commit.assert_called_once()


def test_log_ai_call_skips_write_when_encryption_key_unset(mocker):
    """A misconfigured SETTINGS_ENCRYPTION_KEY must not fall back to
    storing the payload in the clear — the log write is skipped instead
    (caught by log_ai_call's best-effort try/except)."""
    from ai.base import log_ai_call
    mocker.patch("app.core.encryption.settings.SETTINGS_ENCRYPTION_KEY", "")
    session = mocker.MagicMock()
    mocker.patch("sqlalchemy.orm.Session", return_value=mocker.MagicMock(
        __enter__=mocker.MagicMock(return_value=session), __exit__=mocker.MagicMock(return_value=False)))
    log_ai_call("chat", "m1", {"q": 1}, "answer", "u@x.y", "http")
    session.add.assert_not_called()


def test_log_ai_call_failure_is_swallowed(mocker):
    """A logging failure (e.g. a DB hiccup) must never break an already-
    computed AI result that's about to be returned."""
    from ai.base import log_ai_call
    mocker.patch("sqlalchemy.orm.Session", side_effect=RuntimeError("db down"))
    log_ai_call("chat", "m1", {}, "x", None, "celery_beat")  # must not raise
