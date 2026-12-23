import uuid

import pytest

from tests.user_helpers import create_test_user


@pytest.fixture
def anthropic_provider(db_ok, db_setting):
    """These tests are about the Anthropic key; the live dev DB may have
    AI_PROVIDER=openai, which would make ai_enabled() look at the OpenAI key
    instead. Pin the provider and restore it afterwards."""
    snap = db_setting.snapshot("AI_PROVIDER")
    db_setting.set("AI_PROVIDER", "anthropic")
    yield
    db_setting.restore("AI_PROVIDER", snap)


def test_ai_enabled_true_from_db_with_env_blank(db_ok, anthropic_provider, db_setting, monkeypatch):
    from ai.base import ai_enabled
    from app.core.config import settings
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "")
    # ANTHROPIC_API_KEY is a real singleton row a live dev process also
    # reads — snapshot and restore rather than clear(), which would
    # permanently delete whatever was configured before this test ran (see
    # conftest.py's db_setting.snapshot/restore).
    snap = db_setting.snapshot("ANTHROPIC_API_KEY")
    db_setting.set("ANTHROPIC_API_KEY", "sk-ant-test-value")
    try:
        assert ai_enabled() is True
    finally:
        db_setting.restore("ANTHROPIC_API_KEY", snap)


def test_ai_chat_endpoint_stops_503ing_once_db_key_set(db_ok, redis_ok, anthropic_provider, db_setting, monkeypatch):
    from fastapi.testclient import TestClient

    from app.core.config import settings
    from app.main import app
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "")
    client = TestClient(app)
    email = f"aiwire-{uuid.uuid4().hex[:8]}@example.com"
    create_test_user(email)
    login = client.post("/auth/login", data={"username": email, "password": "secret123"}).json()
    headers = {"Authorization": f"Bearer {login['access_token']}"}

    before = client.post("/ai/chat", json={"messages": [{"role": "user", "content": "hi"}]}, headers=headers)
    assert before.status_code == 503

    snap = db_setting.snapshot("ANTHROPIC_API_KEY")
    db_setting.set("ANTHROPIC_API_KEY", "sk-ant-not-a-real-key-but-nonempty")
    try:
        after = client.post("/ai/chat", json={"messages": [{"role": "user", "content": "hi"}]}, headers=headers)
        # still fails downstream against the fake key, but must no longer be
        # the "not configured" 503 — proves the DB value is actually read
        assert not (after.status_code == 503 and "not configured" in after.text)
    finally:
        db_setting.restore("ANTHROPIC_API_KEY", snap)


def test_ai_rate_limit_reads_db_value(db_ok, redis_ok, db_setting, monkeypatch):
    from app.core.config import settings
    from app.core.rate_limiter import reset_rate_limit
    monkeypatch.setattr(settings, "AI_RATE_LIMIT_PER_MINUTE", 20)
    snap = db_setting.snapshot("AI_RATE_LIMIT_PER_MINUTE")
    db_setting.set("AI_RATE_LIMIT_PER_MINUTE", "1")
    try:
        from fastapi.testclient import TestClient

        from app.main import app
        client = TestClient(app)
        email = f"airatelimit-{uuid.uuid4().hex[:8]}@example.com"
        create_test_user(email)
        login = client.post("/auth/login", data={"username": email, "password": "secret123"}).json()
        headers = {"Authorization": f"Bearer {login['access_token']}"}
        reset_rate_limit(f"ai:{email}")
        client.post("/ai/chat", json={"messages": [{"role": "user", "content": "hi"}]}, headers=headers)
        second = client.post("/ai/chat", json={"messages": [{"role": "user", "content": "hi"}]}, headers=headers)
        assert second.status_code == 429
    finally:
        db_setting.restore("AI_RATE_LIMIT_PER_MINUTE", snap)


def test_ai_calls_see_a_provider_switch_immediately_despite_the_settings_cache(db_ok, db_setting):
    """A provider/model switch saved by the API process must reach every AI
    call in other processes (Celery worker/beat) at once, not up to the
    resolver's 5s cache TTL later."""
    import time

    from ai.base import _active_provider, effective_model
    from app.core import system_settings

    snap_provider = db_setting.snapshot("AI_PROVIDER")
    snap_model = db_setting.snapshot("AI_MODEL")
    try:
        db_setting.set("AI_PROVIDER", "openai")
        db_setting.clear("AI_MODEL")
        # what another process's cache would still hold from before the switch
        system_settings._cache["AI_PROVIDER"] = (time.monotonic(), "anthropic")
        system_settings._cache["AI_MODEL"] = (time.monotonic(), "claude-sonnet-5")
        assert _active_provider() == "openai"
        assert effective_model("openai") == "gpt-5.6-terra"
    finally:
        db_setting.restore("AI_PROVIDER", snap_provider)
        db_setting.restore("AI_MODEL", snap_model)
