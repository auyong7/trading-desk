import uuid

import pytest
from fastapi.testclient import TestClient

from app.main import app
from tests.user_helpers import create_test_user


def _register_and_login(client, password="secret123"):
    email = f"changepw-{uuid.uuid4().hex[:8]}@example.com"
    create_test_user(email, password)
    login = client.post("/auth/login", data={"username": email, "password": password}).json()
    return email, login


def test_change_password_wrong_current_rejected(db_ok, redis_ok):
    client = TestClient(app)
    _, login = _register_and_login(client)
    resp = client.post("/auth/change-password",
                       json={"current_password": "wrong", "new_password": "new-pass-1234"},
                       headers={"Authorization": f"Bearer {login['access_token']}"})
    assert resp.status_code == 400


def test_change_password_updates_hash_and_login_works(db_ok, redis_ok):
    client = TestClient(app)
    email, login = _register_and_login(client)
    resp = client.post("/auth/change-password",
                       json={"current_password": "secret123", "new_password": "new-pass-1234"},
                       headers={"Authorization": f"Bearer {login['access_token']}"})
    assert resp.status_code == 200
    assert client.post("/auth/login", data={"username": email, "password": "secret123"}).status_code == 401
    assert client.post("/auth/login", data={"username": email, "password": "new-pass-1234"}).status_code == 200


def test_change_password_revokes_other_sessions_but_keeps_current(db_ok, redis_ok):
    """Session A (the calling client) changes its own password. Session B is
    an independent login from another device/browser — its own TestClient
    instance/cookie jar, since the refresh token is now an httpOnly cookie
    rather than a value the test can carry around on a shared client."""
    client = TestClient(app)
    other_client = TestClient(app)
    email, login = _register_and_login(client)
    other_client.post("/auth/login", data={"username": email, "password": "secret123"})

    resp = client.post("/auth/change-password",
                       json={"current_password": "secret123", "new_password": "new-pass-1234"},
                       headers={"Authorization": f"Bearer {login['access_token']}"})
    assert resp.status_code == 200
    assert resp.json()["revoked_sessions"] == 1

    assert client.post("/auth/refresh").status_code == 200
    assert other_client.post("/auth/refresh").status_code == 401


def test_change_password_invalidates_access_tokens_immediately(db_ok, redis_ok):
    """Access tokens are otherwise stateless with an 8h lifetime — this
    proves change-password kills a leaked/other-session access token right
    away instead of leaving it usable for up to 8h (bug #15)."""
    client = TestClient(app)
    other_client = TestClient(app)
    email, login = _register_and_login(client)
    other_login = other_client.post("/auth/login",
                                    data={"username": email, "password": "secret123"}).json()

    other_headers = {"Authorization": f"Bearer {other_login['access_token']}"}
    assert other_client.get("/auth/me", headers=other_headers).status_code == 200

    client.post("/auth/change-password",
               json={"current_password": "secret123", "new_password": "new-pass-1234"},
               headers={"Authorization": f"Bearer {login['access_token']}"})

    # the other session's still-unexpired access token must now be rejected
    assert other_client.get("/auth/me", headers=other_headers).status_code == 401

    # the current tab's old access token is invalidated too, but its refresh
    # cookie survives (excluded above), so it can silently mint a fresh one
    refreshed = client.post("/auth/refresh")
    assert refreshed.status_code == 200
    new_headers = {"Authorization": f"Bearer {refreshed.json()['access_token']}"}
    assert client.get("/auth/me", headers=new_headers).status_code == 200


def test_change_password_requires_auth():
    client = TestClient(app)
    resp = client.post("/auth/change-password", json={"current_password": "x", "new_password": "new-pass-1234"})
    assert resp.status_code == 401


def test_new_administrator_needs_twelve_characters(db_ok, mocker):
    from app import main
    mocker.patch.object(main.settings, "ADMIN_EMAIL", f"admin-{uuid.uuid4().hex[:8]}@example.com")
    mocker.patch.object(main.settings, "ADMIN_PASSWORD", "a" * 11)
    with pytest.raises(RuntimeError, match="at least 12 characters"):
        main._seed_admin_user()
