import uuid
from types import SimpleNamespace

import anthropic
import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.deps import get_current_admin_user
from app.main import app
from tests.user_helpers import create_test_user


class _FakeModelsOk:
    def list(self, **_kwargs):
        return []


class _FakeModelsAuthFail:
    def list(self, **_kwargs):
        request = httpx.Request("GET", "https://api.anthropic.com/v1/models")
        response = httpx.Response(401, request=request, json={"error": {"message": "invalid x-api-key"}})
        raise anthropic.AuthenticationError("invalid x-api-key", response=response, body=response.json())


def _stub_anthropic_client(monkeypatch, models):
    """Stand in for the real Anthropic SDK client so PUT /settings/system/
    ANTHROPIC_API_KEY's live validation call (_validate_anthropic_key) never
    hits the network in tests."""
    class _FakeClient:
        def __init__(self, **_kwargs):
            self.models = models

    monkeypatch.setattr(anthropic, "Anthropic", _FakeClient)


class _FakeAlpacaSession:
    def mount(self, *_args, **_kwargs):
        pass


def _stub_alpaca_client(monkeypatch, *, fail=False):
    """Stand in for alpaca-py's TradingClient so PUT /settings/system/
    ALPACA_API_KEY|ALPACA_SECRET_KEY's live validation call
    (_validate_alpaca_credentials) never hits the network in tests."""
    import alpaca.trading.client as alpaca_client_module
    from alpaca.common.exceptions import APIError

    class _FakeClient:
        def __init__(self, *_args, **_kwargs):
            self._session = _FakeAlpacaSession()

        def get_account(self):
            if fail:
                raise APIError("access key verification failed")
            return object()

    monkeypatch.setattr(alpaca_client_module, "TradingClient", _FakeClient)


def _auth_headers(client, admin=True):
    """System Settings requires admin privileges (bug #16). The platform is
    single-administrator (a second is_admin row is rejected by a unique
    index), so an "admin" caller is a regular test account with the admin
    dependency overridden; admin=False exercises the real 403 path."""
    email = create_test_user(f"sysset-{uuid.uuid4().hex[:8]}@example.com")
    if admin:
        app.dependency_overrides[get_current_admin_user] = lambda: SimpleNamespace(email=email)
    login = client.post("/auth/login", data={"username": email, "password": "secret123"}).json()
    return {"Authorization": f"Bearer {login['access_token']}"}


@pytest.fixture(autouse=True)
def _clear_admin_override():
    yield
    app.dependency_overrides.pop(get_current_admin_user, None)


@pytest.fixture(autouse=True)
def _restore_system_settings(db_ok):
    """The system_settings rows are a shared, singleton table (not scoped
    per test) — PUT/DELETE against the real ANTHROPIC_API_KEY/ALPACA_*/etc.
    keys in these tests mutates state every other test, session, and manual
    run on this machine reads. Snapshot before, restore exactly after, so no
    test leaks a permanent override into the shared dev database."""
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from app.core.database import sync_engine
    from app.core.system_settings import SETTING_KEYS
    from app.models.system_setting import SystemSetting

    with Session(sync_engine) as session:
        snapshot = {
            row.key: (row.encrypted_value, row.updated_by)
            for row in session.execute(select(SystemSetting)).scalars()
        }
    yield
    with Session(sync_engine) as session:
        for key in SETTING_KEYS:
            row = session.get(SystemSetting, key)
            if key in snapshot:
                encrypted_value, updated_by = snapshot[key]
                if row is None:
                    session.add(SystemSetting(key=key, encrypted_value=encrypted_value,
                                              updated_by=updated_by))
                else:
                    row.encrypted_value = encrypted_value
                    row.updated_by = updated_by
            elif row is not None:
                session.delete(row)
        session.commit()


def test_list_settings_requires_auth():
    client = TestClient(app)
    assert client.get("/settings/system").status_code == 401


def test_non_admin_forbidden_from_reading_or_writing(db_ok):
    """bug #16: any authenticated user could previously read/write real
    trading credentials here — must now require is_admin."""
    client = TestClient(app)
    headers = _auth_headers(client, admin=False)
    assert client.get("/settings/system", headers=headers).status_code == 403
    assert client.put("/settings/system/ALPACA_PAPER", json={"value": "true"}, headers=headers).status_code == 403
    assert client.delete("/settings/system/ALPACA_PAPER", headers=headers).status_code == 403


def test_put_get_delete_roundtrip_for_secret_key(db_ok, monkeypatch):
    client = TestClient(app)
    headers = _auth_headers(client)
    _stub_anthropic_client(monkeypatch, _FakeModelsOk())

    secret_value = "sk-ant-abcdEFGH1234"
    put = client.put("/settings/system/ANTHROPIC_API_KEY",
                     json={"value": secret_value}, headers=headers)
    assert put.status_code == 200
    assert put.json()["masked_value"] == "•" * (len(secret_value) - 4) + secret_value[-4:]
    assert secret_value not in put.text

    listing = client.get("/settings/system", headers=headers).json()
    row = next(r for r in listing if r["key"] == "ANTHROPIC_API_KEY")
    assert row["configured"] is True
    assert row["has_db_row"] is True
    assert secret_value not in str(row)

    client.delete("/settings/system/ANTHROPIC_API_KEY", headers=headers)
    listing2 = client.get("/settings/system", headers=headers).json()
    row2 = next(r for r in listing2 if r["key"] == "ANTHROPIC_API_KEY")
    assert row2["has_db_row"] is False
    assert row2["masked_value"] is None or row2["configured"] is False


def test_delete_anthropic_key_disables_live_auto_execute_when_unconfigured(db_ok, redis_ok, monkeypatch):
    """Removing the only configured ANTHROPIC_API_KEY (no env fallback) must
    also flip the live auto-execute toggle off, so the dashboard doesn't keep
    reading "Enabled" for a feature that can no longer generate AI setups."""
    from app.core.config import settings
    from app.core.redis_client import redis_client
    from execution.circuit_breaker import AUTO_EXECUTE_KEY, auto_execute_ai_setups_enabled

    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "")  # no env fallback
    client = TestClient(app)
    headers = _auth_headers(client)
    _stub_anthropic_client(monkeypatch, _FakeModelsOk())

    # Pin the provider: the live dev DB may have AI_PROVIDER=openai, which
    # would make ai_enabled() look at the OpenAI key instead (restored by the
    # autouse snapshot fixture).
    client.put("/settings/system/AI_PROVIDER", json={"value": "anthropic"}, headers=headers)
    client.put("/settings/system/ANTHROPIC_API_KEY",
              json={"value": "sk-ant-abcdEFGH1234"}, headers=headers)
    redis_client.set(AUTO_EXECUTE_KEY, "1")
    try:
        resp = client.delete("/settings/system/ANTHROPIC_API_KEY", headers=headers)
        assert resp.status_code == 200
        assert auto_execute_ai_setups_enabled() is False
    finally:
        redis_client.delete(AUTO_EXECUTE_KEY)


def test_has_db_row_distinct_from_configured_via_env_fallback(db_ok, monkeypatch):
    """A key with no DB row but a non-empty env fallback must report
    has_db_row=False (nothing for DELETE to clear) even though configured
    is True (there is an effective value)."""
    from app.core.config import settings
    client = TestClient(app)
    headers = _auth_headers(client)
    monkeypatch.setattr(settings, "ALPACA_PAPER", True)

    client.delete("/settings/system/ALPACA_PAPER", headers=headers)
    listing = client.get("/settings/system", headers=headers).json()
    row = next(r for r in listing if r["key"] == "ALPACA_PAPER")
    assert row["has_db_row"] is False
    assert row["configured"] is True


def test_put_non_secret_key_returns_plain_value(db_ok):
    client = TestClient(app)
    headers = _auth_headers(client)
    put = client.put("/settings/system/ALPACA_PAPER", json={"value": "true"}, headers=headers)
    assert put.status_code == 200
    assert put.json()["value"] == "true"


def test_put_rejects_unknown_key(db_ok):
    client = TestClient(app)
    headers = _auth_headers(client)
    resp = client.put("/settings/system/NOT_A_REAL_KEY", json={"value": "x"}, headers=headers)
    assert resp.status_code == 422
    # pydantic's default validation-error body echoes the submitted value
    # back via each error's "input" field — for this router that must be
    # stripped (see main.py's scoped RequestValidationError handler).
    assert "NOT_A_REAL_KEY" not in resp.text
    for error in resp.json()["detail"]:
        assert "input" not in error


def test_put_rejects_malformed_body_without_echoing_it(db_ok):
    client = TestClient(app)
    headers = _auth_headers(client)
    secret_payload = "sk-ant-should-not-be-echoed"
    resp = client.put("/settings/system/ALPACA_PAPER", json={"value": {"nested": secret_payload}}, headers=headers)
    assert resp.status_code == 422
    assert secret_payload not in resp.text


def test_put_rejects_invalid_bool_for_alpaca_paper(db_ok):
    client = TestClient(app)
    headers = _auth_headers(client)
    resp = client.put("/settings/system/ALPACA_PAPER", json={"value": "flase"}, headers=headers)
    assert resp.status_code == 422


def test_put_rejects_invalid_bool_for_auto_execute(db_ok):
    client = TestClient(app)
    headers = _auth_headers(client)
    resp = client.put("/settings/system/AUTO_EXECUTE_AI_SETUPS", json={"value": "enabled"}, headers=headers)
    assert resp.status_code == 422


def test_put_accepts_valid_bool_values(db_ok):
    # AUTO_EXECUTE_AI_SETUPS, not ALPACA_PAPER: this test is only about the
    # shared _BOOL_STRINGS parsing for a _BOOL_KEYS member — using
    # ALPACA_PAPER would toggle live trading mid-loop and trip the admin 2FA
    # gate (get_current_admin_user) on later iterations once a "false" value
    # lands, which is unrelated to what this test is checking.
    client = TestClient(app)
    headers = _auth_headers(client)
    for value in ("true", "FALSE", "1", "0", "yes", "no", "on", "off"):
        resp = client.put("/settings/system/AUTO_EXECUTE_AI_SETUPS", json={"value": value}, headers=headers)
        assert resp.status_code == 200, value


def test_put_rejects_non_numeric_rate_limit(db_ok):
    client = TestClient(app)
    headers = _auth_headers(client)
    resp = client.put("/settings/system/AI_RATE_LIMIT_PER_MINUTE",
                      json={"value": "twenty"}, headers=headers)
    assert resp.status_code == 422


def test_put_rejects_negative_rate_limit(db_ok):
    client = TestClient(app)
    headers = _auth_headers(client)
    resp = client.put("/settings/system/AI_RATE_LIMIT_PER_MINUTE",
                      json={"value": "-5"}, headers=headers)
    assert resp.status_code == 422


def test_put_accepts_valid_rate_limit(db_ok):
    client = TestClient(app)
    headers = _auth_headers(client)
    resp = client.put("/settings/system/AI_RATE_LIMIT_PER_MINUTE",
                      json={"value": "30"}, headers=headers)
    assert resp.status_code == 200
    assert resp.json()["value"] == "30"


def test_put_rejects_empty_secret_value(db_ok):
    client = TestClient(app)
    headers = _auth_headers(client)
    resp = client.put("/settings/system/ANTHROPIC_API_KEY", json={"value": ""}, headers=headers)
    assert resp.status_code == 422


def test_put_accepts_nonempty_secret_value(db_ok, monkeypatch):
    client = TestClient(app)
    headers = _auth_headers(client)
    _stub_alpaca_client(monkeypatch)
    resp = client.put("/settings/system/ALPACA_API_KEY", json={"value": "AKIAEXAMPLE"}, headers=headers)
    assert resp.status_code == 200


def test_put_rejects_invalid_anthropic_key_and_does_not_save(db_ok, monkeypatch):
    """An ANTHROPIC_API_KEY that fails Anthropic's own auth check must be
    rejected (422) and never persisted — whatever was there before (a real
    row, or none) stays exactly as it was."""
    client = TestClient(app)
    headers = _auth_headers(client)
    before = next(r for r in client.get("/settings/system", headers=headers).json()
                  if r["key"] == "ANTHROPIC_API_KEY")

    _stub_anthropic_client(monkeypatch, _FakeModelsAuthFail())
    resp = client.put("/settings/system/ANTHROPIC_API_KEY", json={"value": "sk-ant-bad-key"}, headers=headers)
    assert resp.status_code == 422
    assert "invalid" in resp.text.lower()

    after = next(r for r in client.get("/settings/system", headers=headers).json()
                 if r["key"] == "ANTHROPIC_API_KEY")
    assert after["has_db_row"] == before["has_db_row"]
    assert after["masked_value"] == before["masked_value"]
    assert after["updated_at"] == before["updated_at"]


def test_put_accepts_valid_anthropic_key(db_ok, monkeypatch):
    client = TestClient(app)
    headers = _auth_headers(client)
    _stub_anthropic_client(monkeypatch, _FakeModelsOk())

    resp = client.put("/settings/system/ANTHROPIC_API_KEY", json={"value": "sk-ant-good-key"}, headers=headers)
    assert resp.status_code == 200

    listing = client.get("/settings/system", headers=headers).json()
    row = next(r for r in listing if r["key"] == "ANTHROPIC_API_KEY")
    assert row["has_db_row"] is True


def _stub_openai_client(monkeypatch, *, models_error=None):
    """Stand in for the real OpenAI SDK client so PUT OPENAI_API_KEY / AI_MODEL
    live validation never hits the network in tests."""
    import openai

    class _Models:
        def list(self, **_kwargs):
            if models_error:
                raise models_error

    class _Completions:
        def create(self, **_kwargs):
            return object()

    class _FakeClient:
        def __init__(self, **_kwargs):
            self.models = _Models()
            self.chat = SimpleNamespace(completions=_Completions())

    monkeypatch.setattr(openai, "OpenAI", _FakeClient)


def test_put_get_delete_roundtrip_for_openai_key(db_ok, monkeypatch):
    client = TestClient(app)
    headers = _auth_headers(client)
    _stub_openai_client(monkeypatch)

    secret_value = "sk-openai-abcdEFGH1234"
    put = client.put("/settings/system/OPENAI_API_KEY", json={"value": secret_value}, headers=headers)
    assert put.status_code == 200
    assert put.json()["masked_value"] == "•" * (len(secret_value) - 4) + secret_value[-4:]
    assert put.json()["value"] is None
    assert secret_value not in put.text

    row = next(r for r in client.get("/settings/system", headers=headers).json()
               if r["key"] == "OPENAI_API_KEY")
    assert row["configured"] is True and row["has_db_row"] is True
    assert secret_value not in str(row)

    assert client.delete("/settings/system/OPENAI_API_KEY", headers=headers).status_code == 200
    row2 = next(r for r in client.get("/settings/system", headers=headers).json()
                if r["key"] == "OPENAI_API_KEY")
    assert row2["has_db_row"] is False


def test_put_rejects_invalid_openai_key_and_does_not_save(db_ok, monkeypatch):
    import openai
    client = TestClient(app)
    headers = _auth_headers(client)
    before = next(r for r in client.get("/settings/system", headers=headers).json()
                  if r["key"] == "OPENAI_API_KEY")

    request = httpx.Request("GET", "https://api.openai.com/v1/models")
    response = httpx.Response(401, request=request, json={"error": {"message": "Incorrect API key"}})
    _stub_openai_client(monkeypatch, models_error=openai.AuthenticationError(
        "Incorrect API key", response=response, body=response.json()))
    resp = client.put("/settings/system/OPENAI_API_KEY", json={"value": "sk-bad"}, headers=headers)
    assert resp.status_code == 422
    assert "invalid" in resp.text.lower()

    after = next(r for r in client.get("/settings/system", headers=headers).json()
                 if r["key"] == "OPENAI_API_KEY")
    assert after["has_db_row"] == before["has_db_row"]
    assert after["updated_at"] == before["updated_at"]


def test_put_ai_provider_accepts_known_and_rejects_unknown(db_ok):
    client = TestClient(app)
    headers = _auth_headers(client)

    ok = client.put("/settings/system/AI_PROVIDER", json={"value": "openai"}, headers=headers)
    assert ok.status_code == 200
    assert ok.json()["value"] == "openai"

    bad = client.put("/settings/system/AI_PROVIDER", json={"value": "gemini"}, headers=headers)
    assert bad.status_code == 422

    assert client.delete("/settings/system/AI_PROVIDER", headers=headers).status_code == 200


def _setting_row(client, headers, key):
    return next(r for r in client.get("/settings/system", headers=headers).json() if r["key"] == key)


@pytest.mark.parametrize("new_provider,stored,expected", [
    ("openai", "claude-sonnet-5", "gpt-5.6-terra"),       # leftover Claude model -> OpenAI default
    ("anthropic", "gpt-5.6-sol", "claude-sonnet-5"),      # leftover OpenAI model -> Anthropic default
    ("openai", "gpt-4.1", "gpt-4.1"),                       # the user's own preference for that provider is kept
])
def test_switching_provider_updates_the_saved_model(db_ok, db_setting, new_provider, stored, expected):
    client = TestClient(app)
    headers = _auth_headers(client)
    db_setting.set("AI_MODEL", stored)

    assert client.put("/settings/system/AI_PROVIDER", json={"value": new_provider},
                      headers=headers).status_code == 200

    assert _setting_row(client, headers, "AI_MODEL")["value"] == expected


def test_switching_provider_does_not_create_a_model_row_when_none_was_chosen(db_ok, db_setting):
    client = TestClient(app)
    headers = _auth_headers(client)
    db_setting.clear("AI_MODEL")

    assert client.put("/settings/system/AI_PROVIDER", json={"value": "openai"},
                      headers=headers).status_code == 200

    assert _setting_row(client, headers, "AI_MODEL")["has_db_row"] is False


def test_reverting_provider_to_env_default_updates_the_saved_model(db_ok, db_setting, monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "AI_PROVIDER", "anthropic")
    client = TestClient(app)
    headers = _auth_headers(client)
    db_setting.set("AI_PROVIDER", "openai")
    db_setting.set("AI_MODEL", "gpt-5.6-terra")

    assert client.delete("/settings/system/AI_PROVIDER", headers=headers).status_code == 200

    assert _setting_row(client, headers, "AI_MODEL")["value"] == "claude-sonnet-5"


def test_put_ai_model_saves_after_successful_live_check(db_ok, monkeypatch):
    client = TestClient(app)
    headers = _auth_headers(client)
    _stub_openai_client(monkeypatch)
    values = {"AI_PROVIDER": "openai", "OPENAI_API_KEY": "sk-oai"}
    monkeypatch.setattr("app.api.system_settings.get_effective_setting", lambda k: values.get(k, ""))

    resp = client.put("/settings/system/AI_MODEL", json={"value": "gpt-x"}, headers=headers)
    assert resp.status_code == 200
    assert resp.json()["value"] == "gpt-x"


def test_put_ai_model_rejected_when_live_check_fails_and_does_not_save(db_ok, monkeypatch):
    import openai
    client = TestClient(app)
    headers = _auth_headers(client)
    before = next(r for r in client.get("/settings/system", headers=headers).json()
                  if r["key"] == "AI_MODEL")

    class _BadCompletions:
        def create(self, **_kwargs):
            raise RuntimeError("model does not exist")

    class _FakeClient:
        def __init__(self, **_kwargs):
            self.chat = SimpleNamespace(completions=_BadCompletions())

    monkeypatch.setattr(openai, "OpenAI", _FakeClient)
    values = {"AI_PROVIDER": "openai", "OPENAI_API_KEY": "sk-oai"}
    monkeypatch.setattr("app.api.system_settings.get_effective_setting", lambda k: values.get(k, ""))

    resp = client.put("/settings/system/AI_MODEL", json={"value": "nope"}, headers=headers)
    assert resp.status_code == 422
    monkeypatch.undo()

    after = next(r for r in client.get("/settings/system", headers=headers).json()
                 if r["key"] == "AI_MODEL")
    assert after["has_db_row"] == before["has_db_row"]
    assert after["updated_at"] == before["updated_at"]


@pytest.mark.parametrize("key", ["ANTHROPIC_API_KEY", "OPENAI_API_KEY", "AI_PROVIDER"])
def test_clearing_ai_key_or_provider_disables_auto_execute_only_when_ai_unavailable(
        db_ok, mocker, key):
    """Any of the three can change whether ai_enabled() is true; when it ends
    up false the live auto-execute toggle must be switched off too."""
    client = TestClient(app)
    headers = _auth_headers(client)
    set_flag = mocker.patch("execution.circuit_breaker.set_auto_execute_ai_setups")

    mocker.patch("ai.base.ai_enabled", return_value=False)
    assert client.delete(f"/settings/system/{key}", headers=headers).status_code == 200
    set_flag.assert_called_once_with(False)

    set_flag.reset_mock()
    mocker.patch("ai.base.ai_enabled", return_value=True)
    assert client.delete(f"/settings/system/{key}", headers=headers).status_code == 200
    set_flag.assert_not_called()


def test_put_rejects_invalid_alpaca_credentials_and_does_not_save(db_ok, monkeypatch):
    """An ALPACA_API_KEY/ALPACA_SECRET_KEY pair that Alpaca itself rejects
    must not be persisted — whatever was there before stays as it was.

    The live check only runs once both halves of the pair are configured
    (see _validate_alpaca_credentials), so ALPACA_SECRET_KEY must be set up
    first here — otherwise this test would pass vacuously by hitting the
    incomplete-pair skip path instead of the rejection path it's meant to
    exercise."""
    client = TestClient(app)
    headers = _auth_headers(client)

    _stub_alpaca_client(monkeypatch)
    client.put("/settings/system/ALPACA_SECRET_KEY", json={"value": "existing-secret"}, headers=headers)

    before = next(r for r in client.get("/settings/system", headers=headers).json()
                  if r["key"] == "ALPACA_API_KEY")

    _stub_alpaca_client(monkeypatch, fail=True)
    resp = client.put("/settings/system/ALPACA_API_KEY", json={"value": "bad-key"}, headers=headers)
    assert resp.status_code == 422
    assert "invalid" in resp.text.lower()

    after = next(r for r in client.get("/settings/system", headers=headers).json()
                 if r["key"] == "ALPACA_API_KEY")
    assert after["has_db_row"] == before["has_db_row"]
    assert after["masked_value"] == before["masked_value"]
    assert after["updated_at"] == before["updated_at"]


def test_put_accepts_valid_alpaca_credentials(db_ok, monkeypatch):
    client = TestClient(app)
    headers = _auth_headers(client)
    _stub_alpaca_client(monkeypatch)

    resp = client.put("/settings/system/ALPACA_SECRET_KEY", json={"value": "good-secret"}, headers=headers)
    assert resp.status_code == 200

    listing = client.get("/settings/system", headers=headers).json()
    row = next(r for r in listing if r["key"] == "ALPACA_SECRET_KEY")
    assert row["has_db_row"] is True


def test_put_skips_live_alpaca_check_when_pair_is_incomplete(db_ok, monkeypatch):
    """Alpaca can only authenticate the two credentials together — with the
    other half never configured, there's nothing to pair-test, so the save
    must go through on the plain non-empty check alone (no network call)."""
    from sqlalchemy import delete
    from sqlalchemy.orm import Session

    from app.core.config import settings
    from app.core.database import sync_engine
    from app.core.system_settings import invalidate_effective_setting_cache
    from app.models.system_setting import SystemSetting

    with Session(sync_engine) as session:
        session.execute(delete(SystemSetting).where(SystemSetting.key == "ALPACA_SECRET_KEY"))
        session.commit()
    monkeypatch.setattr(settings, "ALPACA_SECRET_KEY", "")
    invalidate_effective_setting_cache("ALPACA_SECRET_KEY")

    client = TestClient(app)
    headers = _auth_headers(client)

    def _fail_if_called(*_args, **_kwargs):
        raise AssertionError("TradingClient should not be constructed when the pair is incomplete")
    import alpaca.trading.client as alpaca_client_module
    monkeypatch.setattr(alpaca_client_module, "TradingClient", _fail_if_called)

    resp = client.put("/settings/system/ALPACA_API_KEY", json={"value": "half-of-a-pair"}, headers=headers)
    assert resp.status_code == 200


def test_ai_job_keys_are_listed_and_toggleable(db_ok):
    client = TestClient(app)
    headers = _auth_headers(client)
    listing = client.get("/settings/system", headers=headers).json()
    keys = {r["key"] for r in listing}
    assert {"AI_JOB_AUTO_TRADE_SETUPS_ENABLED", "AI_JOB_WEEKLY_DIGEST_ENABLED"} <= keys
    # Brief / playbooks / sector rotation are click-only now — no toggles.
    assert not {"AI_JOB_DAILY_BRIEF_ENABLED", "AI_JOB_EARNINGS_PLAYBOOKS_ENABLED",
                "AI_JOB_SECTOR_ROTATION_ENABLED"} & keys

    resp = client.put("/settings/system/AI_JOB_WEEKLY_DIGEST_ENABLED",
                      json={"value": "false"}, headers=headers)
    assert resp.status_code == 200
    assert resp.json()["value"] == "false"


def test_ai_job_keys_reject_invalid_bool(db_ok):
    client = TestClient(app)
    headers = _auth_headers(client)
    resp = client.put("/settings/system/AI_JOB_WEEKLY_DIGEST_ENABLED",
                      json={"value": "sometimes"}, headers=headers)
    assert resp.status_code == 422


def test_removed_ai_job_keys_rejected(db_ok):
    client = TestClient(app)
    headers = _auth_headers(client)
    for key in ["AI_JOB_DAILY_BRIEF_ENABLED", "AI_JOB_EARNINGS_PLAYBOOKS_ENABLED",
                "AI_JOB_SECTOR_ROTATION_ENABLED"]:
        resp = client.put(f"/settings/system/{key}", json={"value": "true"}, headers=headers)
        assert resp.status_code == 422, key


def test_ai_jobs_status_reports_active_and_reserved_tasks(db_ok, mocker):
    client = TestClient(app)
    headers = _auth_headers(client)

    fake_inspect = SimpleNamespace(
        active=lambda: {"celery@host": [
            {"id": "t1", "name": "app.tasks.journal_tasks.weekly_performance_digest"},
        ]},
        reserved=lambda: {"celery@host": [
            {"id": "t2", "name": "app.tasks.ai_tasks.auto_trade_setups"},
            {"id": "t3", "name": "app.tasks.ingest_tasks.hourly_news_sentiment"},  # unrelated, ignored
        ]},
    )
    mocker.patch("app.worker.celery_app.control.inspect", return_value=fake_inspect)

    resp = client.get("/settings/system/ai-jobs/status", headers=headers)
    assert resp.status_code == 200
    assert resp.json()["running"] == {"weekly_digest": "t1", "auto_trade_setups": "t2"}


def test_ai_jobs_status_empty_when_nothing_running(db_ok, mocker):
    client = TestClient(app)
    headers = _auth_headers(client)
    mocker.patch("app.worker.celery_app.control.inspect",
                 return_value=SimpleNamespace(active=lambda: {}, reserved=lambda: {}))

    resp = client.get("/settings/system/ai-jobs/status", headers=headers)
    assert resp.status_code == 200
    assert resp.json()["running"] == {}


def test_ai_jobs_status_requires_admin(db_ok):
    client = TestClient(app)
    headers = _auth_headers(client, admin=False)
    resp = client.get("/settings/system/ai-jobs/status", headers=headers)
    assert resp.status_code == 403


def test_ai_jobs_status_surfaces_inspect_failure(db_ok, mocker):
    client = TestClient(app)
    headers = _auth_headers(client)
    mocker.patch("app.worker.celery_app.control.inspect", side_effect=RuntimeError("no workers reachable"))

    resp = client.get("/settings/system/ai-jobs/status", headers=headers)
    assert resp.status_code == 502


def test_run_ai_job_requires_admin(db_ok):
    client = TestClient(app)
    headers = _auth_headers(client, admin=False)
    resp = client.post("/settings/system/ai-jobs/auto_trade_setups/run", headers=headers)
    assert resp.status_code == 403


def test_run_ai_job_enqueues_task_with_manual_flag_and_admin_email(db_ok, monkeypatch):
    client = TestClient(app)
    headers = _auth_headers(client)

    from app.tasks import ai_tasks
    calls = []

    def _fake_delay(**kw):
        calls.append(kw)
        return SimpleNamespace(id="fake-task-id-123")
    monkeypatch.setattr(ai_tasks.auto_trade_setups, "delay", _fake_delay)

    resp = client.post("/settings/system/ai-jobs/auto_trade_setups/run", headers=headers)
    assert resp.status_code == 200
    assert resp.json()["task_id"] == "fake-task-id-123"
    assert len(calls) == 1
    assert calls[0]["manual"] is True
    assert calls[0]["user_email"]  # the admin's own email from this test run


def test_cancel_ai_job_revokes_task(db_ok, mocker):
    client = TestClient(app)
    headers = _auth_headers(client)
    revoke = mocker.patch("app.worker.celery_app.control.revoke")

    resp = client.delete("/settings/system/ai-jobs/tasks/some-task-id", headers=headers)
    assert resp.status_code == 200
    revoke.assert_called_once_with("some-task-id", terminate=True)


def test_cancel_ai_job_requires_admin(db_ok):
    client = TestClient(app)
    headers = _auth_headers(client, admin=False)
    resp = client.delete("/settings/system/ai-jobs/tasks/some-task-id", headers=headers)
    assert resp.status_code == 403


def test_cancel_ai_job_surfaces_revoke_failure(db_ok, mocker):
    client = TestClient(app)
    headers = _auth_headers(client)
    mocker.patch("app.worker.celery_app.control.revoke", side_effect=RuntimeError("broker down"))

    resp = client.delete("/settings/system/ai-jobs/tasks/some-task-id", headers=headers)
    assert resp.status_code == 502


def test_run_ai_job_rejects_unknown_job_name(db_ok):
    client = TestClient(app)
    headers = _auth_headers(client)
    resp = client.post("/settings/system/ai-jobs/not_a_real_job/run", headers=headers)
    assert resp.status_code == 422


def test_run_ai_job_rejects_removed_jobs(db_ok):
    client = TestClient(app)
    headers = _auth_headers(client)
    for job in ["daily_brief", "earnings_playbooks", "sector_rotation"]:
        resp = client.post(f"/settings/system/ai-jobs/{job}/run", headers=headers)
        assert resp.status_code == 422, job


def test_run_ai_job_surfaces_enqueue_failure(db_ok, monkeypatch):
    client = TestClient(app)
    headers = _auth_headers(client)

    from app.tasks import ai_tasks
    def _boom(**_kw):
        raise RuntimeError("broker unreachable")
    monkeypatch.setattr(ai_tasks.auto_trade_setups, "delay", _boom)

    resp = client.post("/settings/system/ai-jobs/auto_trade_setups/run", headers=headers)
    assert resp.status_code == 502
