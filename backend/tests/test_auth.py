import pytest
from fastapi import HTTPException

from app.core.auth import (
    create_access_token,
    decode_token,
    get_current_user,
    hash_password,
    verify_password,
)
from tests.user_helpers import create_test_user


def test_hash_and_verify_password():
    plain = "supersecret123"
    hashed = hash_password(plain)
    assert hashed != plain
    assert verify_password(plain, hashed)
    assert not verify_password("wrong", hashed)


def test_create_and_decode_token():
    token = create_access_token("user@example.com")
    subject = decode_token(token)
    assert subject == "user@example.com"


def test_decode_invalid_token_raises():
    with pytest.raises(HTTPException) as exc_info:
        decode_token("not.a.valid.token")
    assert exc_info.value.status_code == 401


def test_decode_tampered_token_raises():
    token = create_access_token("user@example.com")
    tampered = token[:-5] + "XXXXX"
    with pytest.raises(HTTPException):
        decode_token(tampered)


@pytest.mark.parametrize("account", [None, False])
def test_current_user_rejects_missing_or_disabled_account(mocker, account):
    """A valid but already-issued JWT must not outlive account deactivation."""
    session = mocker.MagicMock()
    session.__enter__.return_value = session
    session.execute.return_value.scalar_one_or_none.return_value = account
    mocker.patch("app.core.auth.Session", return_value=session)
    mocker.patch("app.core.auth.redis_client.get", return_value=None)

    with pytest.raises(HTTPException) as exc_info:
        get_current_user(create_access_token("disabled@example.com"))

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == "Account not found or disabled"


def test_current_user_accepts_active_account(mocker):
    session = mocker.MagicMock()
    session.__enter__.return_value = session
    session.execute.return_value.scalar_one_or_none.return_value = True
    mocker.patch("app.core.auth.Session", return_value=session)
    mocker.patch("app.core.auth.redis_client.get", return_value=None)

    assert get_current_user(create_access_token("active@example.com")) == "active@example.com"


# ─── single-administrator bootstrap ─────────────────────────────────────────

def test_registration_rejects_any_installation_with_an_existing_account(mocker, monkeypatch):
    """A temporarily-open bootstrap endpoint must never add a second user."""
    from app.api.auth import RegisterRequest, register
    from app.core.config import settings

    monkeypatch.setattr(settings, "REGISTRATION_ENABLED", True)
    session = mocker.MagicMock()
    session.__enter__.return_value = session
    existing = mocker.MagicMock()
    existing.scalar_one_or_none.return_value = 1
    session.execute.side_effect = [mocker.MagicMock(), existing]
    mocker.patch("app.api.auth.Session", return_value=session)

    with pytest.raises(HTTPException) as exc_info:
        register(RegisterRequest(email="second@example.com", password="long-enough-1"))

    assert exc_info.value.status_code == 403
    assert "already provisioned" in exc_info.value.detail
    session.add.assert_not_called()


def test_registration_bootstrap_creates_the_only_account_as_administrator(mocker, monkeypatch):
    from app.api.auth import RegisterRequest, register
    from app.core.config import settings

    monkeypatch.setattr(settings, "REGISTRATION_ENABLED", True)
    session = mocker.MagicMock()
    session.__enter__.return_value = session
    no_existing_user = mocker.MagicMock()
    no_existing_user.scalar_one_or_none.return_value = None
    session.execute.side_effect = [mocker.MagicMock(), no_existing_user]
    mocker.patch("app.api.auth.Session", return_value=session)

    assert register(RegisterRequest(email="admin@example.com", password="long-enough-1")) == {
        "message": "Administrator created"
    }
    created = session.add.call_args.args[0]
    assert created.email == "admin@example.com"
    assert created.is_admin is True
    session.commit.assert_called_once()


# ─── refresh token flow (§9.2 / audit roadmap P2-11) ─────────────────────────

def test_refresh_token_type_enforced(redis_ok):
    from app.core.auth import create_refresh_token
    refresh = create_refresh_token("user@example.com")
    assert decode_token(refresh, expected_type="refresh") == "user@example.com"
    # a refresh token must not pass as an access token, nor vice versa
    with pytest.raises(HTTPException):
        decode_token(refresh)
    with pytest.raises(HTTPException):
        decode_token(create_access_token("user@example.com"), expected_type="refresh")


def test_legacy_untyped_token_still_accepted_as_access():
    from datetime import datetime, timedelta, timezone

    import jwt

    from app.core.config import settings
    legacy = jwt.encode(
        {"sub": "user@example.com",
         "exp": datetime.now(timezone.utc) + timedelta(hours=1)},
        settings.JWT_SECRET, algorithm="HS256")
    assert decode_token(legacy) == "user@example.com"


# ─── refresh token storage (compliance audit 2026-09-20 P4-2) ────────────────
# The refresh token lives only in an httpOnly cookie — never in the JSON
# response body — so it can't be read by client-side JS/localStorage.

def _register_and_login(client, password="secret123"):
    import uuid
    email = create_test_user(f"refresh-{uuid.uuid4().hex[:8]}@example.com", password)
    login = client.post("/auth/login",
                        data={"username": email, "password": password}).json()
    return email, login


def test_login_sets_httponly_refresh_cookie_not_body(db_ok, redis_ok):
    from fastapi.testclient import TestClient

    from app.main import app
    client = TestClient(app)
    email, login = _register_and_login(client)

    assert "access_token" in login
    assert "refresh_token" not in login

    set_cookie = client.cookies.get("refresh_token")
    assert set_cookie is not None
    assert decode_token(set_cookie, expected_type="refresh") == email


def test_refresh_cookie_is_httponly_samesite_strict_scoped_to_auth(db_ok, redis_ok):
    from fastapi.testclient import TestClient

    from app.main import app
    client = TestClient(app)
    create_test_user("cookie-attrs@example.com")
    login_resp = client.post("/auth/login",
                             data={"username": "cookie-attrs@example.com", "password": "secret123"})
    set_cookie_header = login_resp.headers.get("set-cookie", "")
    assert "httponly" in set_cookie_header.lower()
    assert "samesite=strict" in set_cookie_header.lower()
    assert "path=/auth" in set_cookie_header.lower()


def test_login_returns_pair_and_refresh_rotates(db_ok, redis_ok):
    from fastapi.testclient import TestClient

    from app.main import app
    client = TestClient(app)
    _, login = _register_and_login(client)
    old_token = client.cookies.get("refresh_token")

    refreshed = client.post("/auth/refresh")
    assert refreshed.status_code == 200
    body = refreshed.json()
    assert decode_token(body["access_token"]) is not None
    assert "refresh_token" not in body

    new_token = client.cookies.get("refresh_token")
    assert new_token is not None and new_token != old_token


def test_refresh_rejects_access_token(db_ok):
    from fastapi.testclient import TestClient

    from app.main import app
    client = TestClient(app)
    client.cookies.set("refresh_token", create_access_token("x@y.z"))
    resp = client.post("/auth/refresh")
    assert resp.status_code == 401


def test_refresh_rejects_missing_cookie(db_ok):
    from fastapi.testclient import TestClient

    from app.main import app
    client = TestClient(app)
    resp = client.post("/auth/refresh")
    assert resp.status_code == 401


# ─── registration hardening (UAT 2026-07-11 H2) ──────────────────────────────

def test_register_rejects_invalid_email_and_short_password():
    from fastapi.testclient import TestClient

    from app.main import app
    client = TestClient(app)
    assert client.post("/auth/register",
                       json={"email": "not-an-email",
                             "password": "long-enough-1"}).status_code == 422
    assert client.post("/auth/register",
                       json={"email": "a@example.com",
                             "password": "short"}).status_code == 422


def test_register_disabled_returns_403(monkeypatch):
    from fastapi.testclient import TestClient

    from app.core.config import settings
    from app.main import app
    monkeypatch.setattr(settings, "REGISTRATION_ENABLED", False)
    client = TestClient(app)
    resp = client.post("/auth/register",
                       json={"email": "x@example.com", "password": "long-enough-1"})
    assert resp.status_code == 403


# ─── server-side refresh revocation (UAT 2026-07-11 M4) ──────────────────────

def _age_used_token(token):
    """Make a consumed refresh token look consumed a minute ago."""
    from app.core import auth
    key = auth._REFRESH_USED_PREFIX + auth.get_refresh_jti(token)
    auth.redis_client.expire(key, auth.redis_client.ttl(key) - 60)


def _refresh(client, token):
    client.cookies.clear()
    client.cookies.set("refresh_token", token, path="/auth")
    resp = client.post("/auth/refresh")
    return resp.status_code, resp.cookies.get("refresh_token")


def test_overlapping_refreshes_all_lead_to_the_same_session(db_ok, redis_ok):
    """Quick reloads abort refreshes after the server rotated the token, and
    their answers can arrive in any order. Whichever token the browser ends up
    with must work; an old one is still theft."""
    from fastapi.testclient import TestClient

    from app.core.auth import get_refresh_jti
    from app.main import app
    client = TestClient(app)
    _register_and_login(client)
    first = client.cookies.get("refresh_token")
    _, second = _refresh(client, first)
    assert get_refresh_jti(_refresh(client, first)[1]) == get_refresh_jti(second)
    _, third = _refresh(client, second)
    for late in (first, second):
        assert get_refresh_jti(_refresh(client, late)[1]) == get_refresh_jti(third)

    _age_used_token(second)
    assert _refresh(client, second)[0] == 401
    assert _refresh(client, third)[0] == 401  # the family is revoked


@pytest.mark.parametrize("ended_by", ["logout", "revoke_all"])
def test_the_reload_grace_cannot_revive_an_ended_session(db_ok, redis_ok, ended_by):
    from fastapi.testclient import TestClient

    from app.core import auth
    from app.main import app
    client = TestClient(app)
    _register_and_login(client)
    old = client.cookies.get("refresh_token")
    _, current = _refresh(client, old)
    if ended_by == "logout":
        client.post("/auth/logout")
    else:
        auth.revoke_all_sessions(auth.get_refresh_token_subject(current))
    assert _refresh(client, old)[0] == 401


def test_refresh_rotation_revokes_old_token(db_ok, redis_ok):
    from fastapi.testclient import TestClient

    from app.main import app
    client = TestClient(app)
    _register_and_login(client)
    old_token = client.cookies.get("refresh_token")

    first = client.post("/auth/refresh")
    assert first.status_code == 200
    rotated_token = client.cookies.get("refresh_token")

    # the rotated-away token must no longer be accepted (after the reload grace)
    _age_used_token(old_token)
    client.cookies.set("refresh_token", old_token)
    replay = client.post("/auth/refresh")
    assert replay.status_code == 401

    # A replay is treated as credential theft: the family is revoked, so the
    # successor cannot continue as an attacker may have received it too.
    client.cookies.set("refresh_token", rotated_token)
    again = client.post("/auth/refresh")
    assert again.status_code == 401


def test_logout_revokes_refresh_token(db_ok, redis_ok):
    from fastapi.testclient import TestClient

    from app.main import app
    client = TestClient(app)
    _register_and_login(client)
    old_token = client.cookies.get("refresh_token")

    resp = client.post("/auth/logout")
    assert resp.status_code == 200
    client.cookies.set("refresh_token", old_token)
    after = client.post("/auth/refresh")
    assert after.status_code == 401


def test_logout_invalidates_current_access_token(db_ok, redis_ok):
    from fastapi.testclient import TestClient

    from app.main import app
    client = TestClient(app)
    _, login = _register_and_login(client)
    headers = {"Authorization": f"Bearer {login['access_token']}"}
    assert client.get("/auth/me", headers=headers).status_code == 200

    assert client.post("/auth/logout").status_code == 200
    assert client.get("/auth/me", headers=headers).status_code == 401


# ─── login rate limiting (security audit 2026-07-17 H3) ────────────────────────

def test_login_rate_limited_after_five_attempts(db_ok, redis_ok):
    from fastapi.testclient import TestClient

    from app.core.rate_limiter import reset_rate_limit
    from app.main import app
    client = TestClient(app)
    email = "ratelimit-target@example.com"
    reset_rate_limit(f"login:{email}:testclient")
    for _ in range(5):
        client.post("/auth/login", data={"username": email, "password": "wrong"})
    resp = client.post("/auth/login", data={"username": email, "password": "wrong"})
    assert resp.status_code == 429


def test_login_is_capped_per_account_across_addresses(db_ok, redis_ok):
    """The per-address cap alone gives every address its own five guesses."""
    import uuid

    from fastapi.testclient import TestClient

    from app.core.rate_limiter import reset_rate_limit
    from app.main import app
    email = f"spread-{uuid.uuid4().hex[:8]}@example.com"
    reset_rate_limit(f"login:user:{email}")
    client = TestClient(app)
    codes = []
    for i in range(21):
        name = email.upper() if i % 2 else email
        reset_rate_limit(f"login:{name}:testclient")  # as if from a new address
        codes.append(client.post("/auth/login",
                                 data={"username": name, "password": "wrong"}).status_code)
    assert codes == [401] * 20 + [429]


def test_first_2fa_setup_needs_the_password(db_ok, redis_ok):
    """Otherwise a stolen access token could enroll the thief's own device."""
    from fastapi.testclient import TestClient

    from app.main import app
    client = TestClient(app)
    _, headers = _register_login_client(client)
    for body in (None, {}, {"password": "wrong"}):
        assert client.post("/auth/2fa/setup", json=body, headers=headers).status_code == 400
    assert client.post("/auth/2fa/setup", json={"password": "secret123"},
                       headers=headers).status_code == 200


def test_change_password_needs_a_code_when_2fa_is_on(db_ok, redis_ok):
    import pyotp
    from fastapi.testclient import TestClient

    from app.main import app
    client = TestClient(app)
    _, headers = _register_login_client(client)
    secret = client.post("/auth/2fa/setup", json={"password": "secret123"},
                         headers=headers).json()["secret"]
    client.post("/auth/2fa/enable", json={"code": pyotp.TOTP(secret).now()}, headers=headers)
    headers = {"Authorization": f"Bearer {client.post('/auth/refresh').json()['access_token']}"}
    body = {"current_password": "secret123", "new_password": "new-pass-1234"}
    for code in (None, "000000"):
        resp = client.post("/auth/change-password", json={**body, "code": code}, headers=headers)
        assert (resp.status_code, resp.json()["detail"]) == (400, "Invalid two-factor code")
    assert client.post("/auth/change-password", json={**body, "code": _next_code(secret)},
                       headers=headers).status_code == 200


def test_new_passwords_need_twelve_characters():
    from pydantic import ValidationError

    from app.schemas.auth import ChangePasswordRequest
    with pytest.raises(ValidationError):
        ChangePasswordRequest(current_password="x", new_password="a" * 11)
    assert ChangePasswordRequest(current_password="x", new_password="a" * 12)


# ─── MFA-pending token (compliance audit 2026-09-20 P4-1) ────────────────────

def test_mfa_pending_token_round_trips_and_rejects_as_access():
    from app.core.auth import create_access_token, create_mfa_pending_token, decode_token
    token = create_mfa_pending_token("user@example.com")
    assert decode_token(token, expected_type="mfa_pending") == "user@example.com"
    with pytest.raises(HTTPException):
        decode_token(token)  # must not pass as a normal access token
    with pytest.raises(HTTPException):
        decode_token(create_access_token("user@example.com"), expected_type="mfa_pending")


# ─── 2FA enrollment (compliance audit 2026-09-20 P4-1) ───────────────────────

def _register_login_client(client):
    import uuid
    email = create_test_user(f"totp-enroll-{uuid.uuid4().hex[:8]}@example.com")
    tokens = client.post("/auth/login",
                         data={"username": email, "password": "secret123"}).json()
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    return email, headers


def test_2fa_status_defaults_to_disabled(db_ok, redis_ok):
    from fastapi.testclient import TestClient

    from app.main import app
    client = TestClient(app)
    _, headers = _register_login_client(client)
    resp = client.get("/auth/2fa/status", headers=headers)
    assert resp.status_code == 200
    assert resp.json() == {"enabled": False}


def test_2fa_setup_then_enable_returns_backup_codes(db_ok, redis_ok):
    import pyotp
    from fastapi.testclient import TestClient

    from app.main import app
    client = TestClient(app)
    email, headers = _register_login_client(client)

    setup = client.post("/auth/2fa/setup", json={"password": "secret123"}, headers=headers)
    assert setup.status_code == 200
    body = setup.json()
    assert "secret" in body and "otpauth_uri" in body
    assert body["qr_code_data_uri"].startswith("data:image/png;base64,")

    code = pyotp.TOTP(body["secret"]).now()
    enable = client.post("/auth/2fa/enable", json={"code": code}, headers=headers)
    assert enable.status_code == 200
    backup_codes = enable.json()["backup_codes"]
    assert len(backup_codes) == 10

    # enabling 2FA invalidates access tokens minted before the call (Fix 1) —
    # mint a fresh one from the cookie-stored refresh token to keep checking status
    refreshed = client.post("/auth/refresh").json()
    headers = {"Authorization": f"Bearer {refreshed['access_token']}"}
    status = client.get("/auth/2fa/status", headers=headers).json()
    assert status["enabled"] is True


def test_2fa_enable_rejects_wrong_code(db_ok, redis_ok):
    from fastapi.testclient import TestClient

    from app.main import app
    client = TestClient(app)
    _, headers = _register_login_client(client)

    client.post("/auth/2fa/setup", json={"password": "secret123"}, headers=headers)
    resp = client.post("/auth/2fa/enable", json={"code": "000000"}, headers=headers)
    assert resp.status_code == 400
    status = client.get("/auth/2fa/status", headers=headers).json()
    assert status["enabled"] is False


def test_2fa_enable_revokes_pre_enrollment_sessions_except_current(db_ok, redis_ok):
    """A refresh token issued before enrollment never passed through
    /auth/login/verify-2fa — enabling 2FA must revoke every other session so
    a token stolen pre-enrollment can't ride along as "upgraded" the instant
    enrollment completes. Session A and session B are modeled as two
    separate TestClient instances (each with its own cookie jar) since the
    refresh token is now an httpOnly cookie, not a value the test can carry
    around independently on a single shared client."""
    import uuid

    import pyotp
    from fastapi.testclient import TestClient

    from app.main import app
    client_a = TestClient(app)
    client_b = TestClient(app)
    email = create_test_user(f"totp-enroll-{uuid.uuid4().hex[:8]}@example.com")

    # session A performs the enrollment
    session_a = client_a.post("/auth/login",
                              data={"username": email, "password": "secret123"}).json()
    headers_a = {"Authorization": f"Bearer {session_a['access_token']}"}

    # session B: an independent pre-enrollment login from another device
    # (its own cookie jar) — e.g. a stolen token
    client_b.post("/auth/login", data={"username": email, "password": "secret123"})

    setup = client_a.post("/auth/2fa/setup", json={"password": "secret123"}, headers=headers_a).json()
    code = pyotp.TOTP(setup["secret"]).now()
    enable = client_a.post("/auth/2fa/enable", json={"code": code}, headers=headers_a)
    assert enable.status_code == 200

    # session B's pre-enrollment refresh cookie must no longer work
    stale = client_b.post("/auth/refresh")
    assert stale.status_code == 401

    # session A's own refresh cookie survives — its jti was read straight
    # off A's cookie on the /2fa/enable request and excluded from the revoke
    survives = client_a.post("/auth/refresh")
    assert survives.status_code == 200


def test_2fa_disable_requires_correct_password_and_code(db_ok, redis_ok):
    import pyotp
    from fastapi.testclient import TestClient

    from app.main import app
    client = TestClient(app)
    email, headers = _register_login_client(client)

    setup = client.post("/auth/2fa/setup", json={"password": "secret123"}, headers=headers).json()
    code = pyotp.TOTP(setup["secret"]).now()
    client.post("/auth/2fa/enable", json={"code": code}, headers=headers)

    # enabling 2FA invalidates access tokens minted before the call (Fix 1)
    refreshed = client.post("/auth/refresh").json()
    headers = {"Authorization": f"Bearer {refreshed['access_token']}"}

    wrong_password = client.post("/auth/2fa/disable",
                                 json={"password": "wrong", "code": code}, headers=headers)
    assert wrong_password.status_code == 400

    now_code = _next_code(setup["secret"])  # `code`'s step was spent by /2fa/enable
    ok = client.post("/auth/2fa/disable",
                     json={"password": "secret123", "code": now_code}, headers=headers)
    assert ok.status_code == 200
    status = client.get("/auth/2fa/status", headers=headers).json()
    assert status["enabled"] is False


def test_2fa_setup_on_already_enabled_account_requires_password(db_ok, redis_ok):
    import pyotp
    from fastapi.testclient import TestClient

    from app.main import app
    client = TestClient(app)
    email, headers = _register_login_client(client)

    setup = client.post("/auth/2fa/setup", json={"password": "secret123"}, headers=headers).json()
    code = pyotp.TOTP(setup["secret"]).now()
    client.post("/auth/2fa/enable", json={"code": code}, headers=headers)

    # enabling 2FA invalidates access tokens minted before the call (Fix 1)
    refreshed = client.post("/auth/refresh").json()
    headers = {"Authorization": f"Bearer {refreshed['access_token']}"}

    resp = client.post("/auth/2fa/setup", headers=headers)
    assert resp.status_code == 400
    status = client.get("/auth/2fa/status", headers=headers).json()
    assert status["enabled"] is True


def test_2fa_setup_on_already_enabled_account_requires_code_too(db_ok, redis_ok):
    """/2fa/setup on an already-enabled account is a re-enrollment path that
    wipes the old secret/backup codes just like /2fa/disable does — so it
    must require the same reauthentication /2fa/disable requires: password
    AND a valid current TOTP code, not password alone."""
    import pyotp
    from fastapi.testclient import TestClient
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from app.core.database import sync_engine
    from app.core.encryption import decrypt
    from app.main import app
    from app.models.user import User
    client = TestClient(app)
    email, headers = _register_login_client(client)

    first_setup = client.post("/auth/2fa/setup", json={"password": "secret123"}, headers=headers).json()
    code = pyotp.TOTP(first_setup["secret"]).now()
    client.post("/auth/2fa/enable", json={"code": code}, headers=headers)

    # enabling 2FA invalidates access tokens minted before the call (Fix 1)
    refreshed = client.post("/auth/refresh").json()
    headers = {"Authorization": f"Bearer {refreshed['access_token']}"}

    # correct password, no code -> 400, old secret untouched
    no_code = client.post("/auth/2fa/setup", json={"password": "secret123"}, headers=headers)
    assert no_code.status_code == 400
    status = client.get("/auth/2fa/status", headers=headers).json()
    assert status["enabled"] is True

    # correct password, wrong code -> 400, old secret untouched
    wrong_code = client.post("/auth/2fa/setup",
                             json={"password": "secret123", "code": "000000"}, headers=headers)
    assert wrong_code.status_code == 400
    status = client.get("/auth/2fa/status", headers=headers).json()
    assert status["enabled"] is True

    with Session(sync_engine) as session:
        db_user = session.execute(select(User).where(User.email == email)).scalar_one()
        assert decrypt(db_user.totp_secret_encrypted) == first_setup["secret"]

    # correct password AND correct code -> 200, proceeds as before
    current_code = _next_code(first_setup["secret"])  # `code`'s step was spent by /2fa/enable
    second_setup = client.post("/auth/2fa/setup",
                               json={"password": "secret123", "code": current_code}, headers=headers)
    assert second_setup.status_code == 200
    new_secret = second_setup.json()["secret"]
    assert new_secret != first_setup["secret"]

    status = client.get("/auth/2fa/status", headers=headers).json()
    assert status["enabled"] is False

    new_code = pyotp.TOTP(new_secret).now()
    enable = client.post("/auth/2fa/enable", json={"code": new_code}, headers=headers)
    assert enable.status_code == 200

    # enabling 2FA invalidates access tokens minted before the call (Fix 1)
    refreshed2 = client.post("/auth/refresh").json()
    headers = {"Authorization": f"Bearer {refreshed2['access_token']}"}
    status = client.get("/auth/2fa/status", headers=headers).json()
    assert status["enabled"] is True


# ─── two-step login (compliance audit 2026-09-20 P4-1) ───────────────────────

def _next_code(secret):
    """A valid code for the step after the current one — still inside the
    +/-1 step window, and not yet spent by an earlier verification (each
    step is single-use per secret)."""
    import time

    import pyotp
    return pyotp.TOTP(secret).at(time.time() + 30)


def _enroll_2fa(client, headers):
    import pyotp
    setup = client.post("/auth/2fa/setup", json={"password": "secret123"}, headers=headers).json()
    code = pyotp.TOTP(setup["secret"]).now()
    enable = client.post("/auth/2fa/enable", json={"code": code}, headers=headers).json()
    return setup["secret"], enable["backup_codes"]


def test_login_without_2fa_still_returns_tokens_directly(db_ok, redis_ok):
    from fastapi.testclient import TestClient

    from app.main import app
    client = TestClient(app)
    email, _ = _register_login_client(client)
    resp = client.post("/auth/login", data={"username": email, "password": "secret123"})
    body = resp.json()
    assert body["mfa_required"] is False
    assert body["access_token"]
    assert "refresh_token" not in body
    assert client.cookies.get("refresh_token") is not None


def test_login_with_2fa_enabled_returns_mfa_pending_not_tokens(db_ok, redis_ok):
    from fastapi.testclient import TestClient

    from app.main import app
    client = TestClient(app)
    email, headers = _register_login_client(client)
    _enroll_2fa(client, headers)

    resp = client.post("/auth/login", data={"username": email, "password": "secret123"})
    body = resp.json()
    assert body["mfa_required"] is True
    assert body["mfa_token"]
    assert body["access_token"] is None
    assert "refresh_token" not in body


def test_verify_2fa_with_correct_code_returns_tokens(db_ok, redis_ok):
    from fastapi.testclient import TestClient

    from app.main import app
    client = TestClient(app)
    email, headers = _register_login_client(client)
    secret, _ = _enroll_2fa(client, headers)

    login = client.post("/auth/login", data={"username": email, "password": "secret123"}).json()
    code = _next_code(secret)  # the current step was spent by /2fa/enable
    resp = client.post("/auth/login/verify-2fa",
                       json={"mfa_token": login["mfa_token"], "code": code})
    assert resp.status_code == 200
    body = resp.json()
    assert body["access_token"]
    assert "refresh_token" not in body
    assert client.cookies.get("refresh_token") is not None


def test_verify_2fa_with_wrong_code_fails(db_ok, redis_ok):
    from fastapi.testclient import TestClient

    from app.main import app
    client = TestClient(app)
    email, headers = _register_login_client(client)
    _enroll_2fa(client, headers)

    login = client.post("/auth/login", data={"username": email, "password": "secret123"}).json()
    resp = client.post("/auth/login/verify-2fa",
                       json={"mfa_token": login["mfa_token"], "code": "000000"})
    assert resp.status_code == 401


def test_verify_2fa_accepts_backup_code_once_only(db_ok, redis_ok):
    from fastapi.testclient import TestClient

    from app.main import app
    client = TestClient(app)
    email, headers = _register_login_client(client)
    _, backup_codes = _enroll_2fa(client, headers)

    login = client.post("/auth/login", data={"username": email, "password": "secret123"}).json()
    first = client.post("/auth/login/verify-2fa",
                        json={"mfa_token": login["mfa_token"], "code": backup_codes[0]})
    assert first.status_code == 200

    login2 = client.post("/auth/login", data={"username": email, "password": "secret123"}).json()
    replay = client.post("/auth/login/verify-2fa",
                         json={"mfa_token": login2["mfa_token"], "code": backup_codes[0]})
    assert replay.status_code == 401


def test_verify_2fa_rate_limited_after_five_attempts(db_ok, redis_ok):
    from fastapi.testclient import TestClient

    from app.core.rate_limiter import reset_rate_limit
    from app.main import app
    client = TestClient(app)
    email, headers = _register_login_client(client)
    _enroll_2fa(client, headers)

    login = client.post("/auth/login", data={"username": email, "password": "secret123"}).json()
    reset_rate_limit(f"2fa:{email}:testclient")
    for _ in range(5):
        client.post("/auth/login/verify-2fa",
                    json={"mfa_token": login["mfa_token"], "code": "000000"})
    resp = client.post("/auth/login/verify-2fa",
                       json={"mfa_token": login["mfa_token"], "code": "000000"})
    assert resp.status_code == 429


def test_verify_2fa_mfa_token_is_single_use(db_ok, redis_ok):
    from fastapi.testclient import TestClient

    from app.main import app
    client = TestClient(app)
    email, headers = _register_login_client(client)
    secret, _ = _enroll_2fa(client, headers)

    login = client.post("/auth/login", data={"username": email, "password": "secret123"}).json()
    payload = {"mfa_token": login["mfa_token"], "code": _next_code(secret)}
    assert client.post("/auth/login/verify-2fa", json=payload).status_code == 200
    replay = client.post("/auth/login/verify-2fa", json=payload)
    assert replay.status_code == 401


def test_verify_2fa_account_wide_ceiling_across_ips(db_ok, redis_ok):
    from fastapi.testclient import TestClient

    from app.core.rate_limiter import consume_rate_limit, reset_rate_limit
    from app.main import app
    client = TestClient(app)
    email, headers = _register_login_client(client)
    _enroll_2fa(client, headers)

    login = client.post("/auth/login", data={"username": email, "password": "secret123"}).json()
    # Attempts from other source IPs have already used up the account budget;
    # this IP's own bucket is still fresh.
    reset_rate_limit(f"2fa:user:{email}")
    reset_rate_limit(f"2fa:{email}:testclient")
    for _ in range(10):
        assert consume_rate_limit(f"2fa:user:{email}", 10)
    resp = client.post("/auth/login/verify-2fa",
                       json={"mfa_token": login["mfa_token"], "code": "000000"})
    reset_rate_limit(f"2fa:user:{email}")
    assert resp.status_code == 429


# ─── admin 2FA enforcement in production (compliance audit 2026-09-20 P4-1) ──

@pytest.fixture
def admin_gate(mocker):
    """Drive get_current_admin_user through the real /settings/system route
    with a stand-in admin row. The platform allows exactly one administrator
    (unique index), so tests can't promote extra real users."""
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    from app.core.auth import get_current_user
    from app.core.deps import get_current_user_row
    from app.main import app

    def _use(*, totp_enabled: bool):
        row = SimpleNamespace(email="admin@example.com", is_active=True, is_admin=True,
                              totp_enabled=totp_enabled)
        app.dependency_overrides[get_current_user] = lambda: row.email
        app.dependency_overrides[get_current_user_row] = lambda: row
        return TestClient(app)

    yield _use
    app.dependency_overrides.pop(get_current_user, None)
    app.dependency_overrides.pop(get_current_user_row, None)


def test_admin_without_2fa_blocked_from_system_settings_in_production(admin_gate, db_ok, monkeypatch):
    from app.core.config import settings
    client = admin_gate(totp_enabled=False)
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    resp = client.get("/settings/system")
    assert resp.status_code == 403
    assert "two-factor" in resp.json()["detail"].lower()


def test_admin_with_2fa_allowed_in_production(admin_gate, db_ok, monkeypatch):
    from app.core.config import settings
    client = admin_gate(totp_enabled=True)
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    assert client.get("/settings/system").status_code == 200


def test_admin_without_2fa_allowed_outside_production(admin_gate, db_ok):
    client = admin_gate(totp_enabled=False)
    assert client.get("/settings/system").status_code == 200


def test_admin_without_2fa_blocked_when_live_trading_enabled_outside_production(admin_gate, db_ok, monkeypatch):
    """The 2FA gate is scoped to ENVIRONMENT == "production" only by
    default, but the audit finding it closes actually asked for 2FA before
    enabling live trading (ALPACA_PAPER=false) — a separate, runtime-
    flippable setting. A development deployment that flips live trading on
    via the dashboard must still be gated."""
    client = admin_gate(totp_enabled=False)
    monkeypatch.setattr("app.core.system_settings.get_effective_bool", lambda key: False)
    resp = client.get("/settings/system")
    assert resp.status_code == 403
    assert "two-factor" in resp.json()["detail"].lower()


# ─── OWASP A07 hardening (audit 2026-12-03) ──────────────────────────────────

def test_verify_2fa_rejects_a_replayed_totp_code(db_ok, redis_ok):
    """M2: a code accepted once can't be reused inside its 90s window, even
    with a fresh mfa_token from a new password login."""
    import pyotp
    from fastapi.testclient import TestClient

    from app.main import app
    client = TestClient(app)
    email, headers = _register_login_client(client)
    secret = client.post("/auth/2fa/setup", json={"password": "secret123"}, headers=headers).json()["secret"]
    enroll_code = pyotp.TOTP(secret).now()
    assert client.post("/auth/2fa/enable", json={"code": enroll_code}, headers=headers).status_code == 200
    code = _next_code(secret)

    first = client.post("/auth/login", data={"username": email, "password": "secret123"}).json()
    assert client.post("/auth/login/verify-2fa",
                       json={"mfa_token": first["mfa_token"], "code": code}).status_code == 200

    second = client.post("/auth/login", data={"username": email, "password": "secret123"}).json()
    replay = client.post("/auth/login/verify-2fa",
                         json={"mfa_token": second["mfa_token"], "code": code})
    assert replay.status_code == 401
    # the enrollment code is spent too
    enrolled = client.post("/auth/login/verify-2fa",
                           json={"mfa_token": second["mfa_token"], "code": enroll_code})
    assert enrolled.status_code == 401


def test_reauth_routes_share_a_per_account_rate_limit(db_ok, redis_ok):
    """M1: a stolen access token must not be an unthrottled password/TOTP
    oracle via change-password, 2fa/setup or 2fa/disable."""
    from fastapi.testclient import TestClient

    from app.main import app
    client = TestClient(app)
    _, headers = _register_login_client(client)

    for _ in range(3):
        assert client.post("/auth/change-password", headers=headers,
                           json={"current_password": "wrong", "new_password": "new-pass-1234"}
                           ).status_code == 400
    for _ in range(2):
        assert client.post("/auth/2fa/disable", headers=headers,
                           json={"password": "wrong"}).status_code == 400

    for path, body in (("/auth/change-password",
                        {"current_password": "secret123", "new_password": "new-pass-1234"}),
                       ("/auth/2fa/disable", {"password": "secret123"}),
                       ("/auth/2fa/setup", {"password": "secret123"})):
        assert client.post(path, headers=headers, json=body).status_code == 429, path


def test_login_with_password_over_72_bytes_is_401_not_500(db_ok, redis_ok):
    """L1: bcrypt>=5 raises ValueError past 72 bytes; that must not surface
    as an unhandled 500 on the unauthenticated login route."""
    from fastapi.testclient import TestClient

    from app.main import app
    client = TestClient(app)
    email, _ = _register_login_client(client)
    resp = client.post("/auth/login", data={"username": email, "password": "x" * 100})
    assert resp.status_code == 401


def test_verify_password_rejects_over_72_bytes_without_raising():
    from app.core.auth import hash_password, verify_password
    hashed = hash_password("secret123")
    assert verify_password("é" * 40, hashed) is False  # 80 bytes, 40 chars


def test_new_passwords_over_72_bytes_are_rejected_by_schema():
    from pydantic import ValidationError

    from app.schemas.auth import ChangePasswordRequest, RegisterRequest
    with pytest.raises(ValidationError):
        RegisterRequest(email="user@example.com", password="é" * 40)
    with pytest.raises(ValidationError):
        ChangePasswordRequest(current_password="x", new_password="é" * 40)
    assert ChangePasswordRequest(current_password="x", new_password="a" * 72).new_password == "a" * 72


def test_login_unknown_email_still_spends_a_bcrypt_check(mocker, db_ok, redis_ok):
    """L1: unknown and known emails take the same bcrypt path, so response
    timing doesn't reveal which accounts exist."""
    import uuid

    from fastapi.testclient import TestClient

    from app.api import auth as auth_api
    from app.main import app
    spy = mocker.spy(auth_api, "burn_password_check")
    resp = TestClient(app).post("/auth/login", data={
        "username": f"nobody-{uuid.uuid4().hex[:8]}@example.com", "password": "secret123"})
    assert resp.status_code == 401
    spy.assert_called_once_with("secret123")
