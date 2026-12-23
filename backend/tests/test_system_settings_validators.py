"""Unit tests for the AI_PROVIDER / OPENAI_API_KEY / AI_MODEL validators in
app/api/system_settings.py. No DB — the resolver and provider SDK clients are
stubbed (the HTTP round-trip cases live in test_system_settings.py)."""
import anthropic
import httpx
import openai
import pytest
from fastapi import HTTPException


def _auth_error(cls, url):
    request = httpx.Request("GET", url)
    response = httpx.Response(401, request=request, json={"error": {"message": "bad key"}})
    # The OpenAI SDK passes the inner error object as body; Anthropic keeps the wrapper.
    body = response.json()["error"] if cls is openai.AuthenticationError else response.json()
    return cls("bad key", response=response, body=body)


def _stub_settings(monkeypatch, **values):
    monkeypatch.setattr("app.api.system_settings.get_effective_setting",
                        lambda key: values.get(key, ""))


def _stub_openai(monkeypatch, *, models_error=None, create_error=None):
    calls = {}

    class _Models:
        def list(self, **kwargs):
            calls["models_list"] = kwargs
            if models_error:
                raise models_error

    class _Completions:
        def create(self, **kwargs):
            calls["create"] = kwargs
            if create_error:
                raise create_error

    class _Client:
        def __init__(self, **kwargs):
            calls["init"] = kwargs
            self.models = _Models()
            self.chat = type("Chat", (), {"completions": _Completions()})()

    monkeypatch.setattr(openai, "OpenAI", _Client)
    return calls


def _stub_anthropic(monkeypatch, *, create_error=None):
    calls = {}

    class _Messages:
        def create(self, **kwargs):
            calls["create"] = kwargs
            if create_error:
                raise create_error

    class _Client:
        def __init__(self, **kwargs):
            calls["init"] = kwargs
            self.messages = _Messages()

    monkeypatch.setattr(anthropic, "Anthropic", _Client)
    return calls


# ─── AI_PROVIDER ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("value", ["anthropic", "openai", "OpenAI", " ANTHROPIC "])
def test_ai_provider_accepts_known_providers(value):
    from app.api.system_settings import _validate_value
    _validate_value("AI_PROVIDER", value)


@pytest.mark.parametrize("value", ["gemini", "", "open-ai"])
def test_ai_provider_rejects_unknown_provider(value):
    from app.api.system_settings import _validate_value
    with pytest.raises(HTTPException) as exc:
        _validate_value("AI_PROVIDER", value)
    assert exc.value.status_code == 422


# ─── OPENAI_API_KEY ──────────────────────────────────────────────────────────

def test_openai_key_valid_passes_and_lists_models_without_limit(monkeypatch):
    from app.api.system_settings import _validate_value
    calls = _stub_openai(monkeypatch)
    _validate_value("OPENAI_API_KEY", " sk-good ")
    assert calls["init"] == {"api_key": "sk-good"}
    assert calls["models_list"] == {"timeout": 10.0}


def test_openai_key_auth_failure_is_422_invalid(monkeypatch):
    from app.api.system_settings import _validate_value
    _stub_openai(monkeypatch, models_error=_auth_error(
        openai.AuthenticationError, "https://api.openai.com/v1/models"))
    with pytest.raises(HTTPException) as exc:
        _validate_value("OPENAI_API_KEY", "sk-bad")
    assert exc.value.status_code == 422
    assert "invalid" in exc.value.detail.lower()
    assert "bad key" in exc.value.detail


def test_openai_key_network_failure_is_422(monkeypatch):
    from app.api.system_settings import _validate_value
    _stub_openai(monkeypatch, models_error=RuntimeError("timeout"))
    with pytest.raises(HTTPException) as exc:
        _validate_value("OPENAI_API_KEY", "sk-x")
    assert exc.value.status_code == 422
    assert "OPENAI_API_KEY" in exc.value.detail


def test_openai_key_rejects_empty():
    from app.api.system_settings import _validate_value
    with pytest.raises(HTTPException) as exc:
        _validate_value("OPENAI_API_KEY", "   ")
    assert exc.value.status_code == 422


# ─── AI_MODEL ────────────────────────────────────────────────────────────────

def test_ai_model_rejects_blank():
    from app.api.system_settings import _validate_value
    with pytest.raises(HTTPException) as exc:
        _validate_value("AI_MODEL", "  ")
    assert exc.value.status_code == 422


def test_ai_model_skips_live_check_when_active_provider_key_missing(monkeypatch):
    from app.api.system_settings import _validate_value
    _stub_settings(monkeypatch, AI_PROVIDER="openai", OPENAI_API_KEY="",
                   ANTHROPIC_API_KEY="sk-ant")
    calls = _stub_openai(monkeypatch)
    anthropic_calls = _stub_anthropic(monkeypatch)
    _validate_value("AI_MODEL", "gpt-x")
    assert "create" not in calls and "create" not in anthropic_calls


def test_ai_model_live_checks_openai_with_one_token(monkeypatch):
    from app.api.system_settings import _validate_value
    _stub_settings(monkeypatch, AI_PROVIDER="openai", OPENAI_API_KEY="sk-oai")
    calls = _stub_openai(monkeypatch)
    _validate_value("AI_MODEL", " gpt-x ")
    assert calls["init"] == {"api_key": "sk-oai"}
    assert calls["create"]["model"] == "gpt-x"
    assert calls["create"]["max_completion_tokens"] == 1
    assert calls["create"]["messages"][0]["role"] == "user"


def test_ai_model_live_checks_anthropic_when_provider_anthropic(monkeypatch):
    from app.api.system_settings import _validate_value
    _stub_settings(monkeypatch, AI_PROVIDER="", ANTHROPIC_API_KEY="sk-ant")
    calls = _stub_anthropic(monkeypatch)
    _validate_value("AI_MODEL", "claude-x")
    assert calls["create"]["model"] == "claude-x"
    assert calls["create"]["max_tokens"] == 1


def test_ai_model_live_failure_is_422_with_provider_message(monkeypatch):
    from app.api.system_settings import _validate_value
    _stub_settings(monkeypatch, AI_PROVIDER="openai", OPENAI_API_KEY="sk-oai")
    request = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
    response = httpx.Response(404, request=request,
                              json={"error": {"message": "The model `nope` does not exist"}})
    _stub_openai(monkeypatch, create_error=openai.NotFoundError(
        "not found", response=response, body=response.json()))
    with pytest.raises(HTTPException) as exc:
        _validate_value("AI_MODEL", "nope")
    assert exc.value.status_code == 422
    assert "does not exist" in exc.value.detail
