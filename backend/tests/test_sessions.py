from tests.user_helpers import create_test_user


def test_revoke_all_sessions_excludes_current(redis_ok):
    import uuid

    from app.core.auth import (
        create_refresh_token,
        decode_token,
        get_refresh_jti,
        revoke_all_sessions,
    )
    email = f"sessions-{uuid.uuid4().hex[:8]}@example.com"
    tokens = [create_refresh_token(email) for _ in range(3)]
    keep_jti = get_refresh_jti(tokens[0])

    revoked = revoke_all_sessions(email, except_jti=keep_jti)

    assert revoked == 2
    assert decode_token(tokens[0], expected_type="refresh") == email
    for t in tokens[1:]:
        import pytest
        from fastapi import HTTPException
        with pytest.raises(HTTPException):
            decode_token(t, expected_type="refresh")


def test_revoke_all_sessions_prunes_stale_jtis(redis_ok):
    import uuid

    from app.core.auth import create_refresh_token, revoke_all_sessions
    from app.core.redis_client import redis_client
    email = f"sessions-{uuid.uuid4().hex[:8]}@example.com"
    create_refresh_token(email)
    # simulate a jti whose forward key already expired but is still in the set
    redis_client.sadd(f"user_sessions:{email}", "stale-jti")

    revoke_all_sessions(email)

    assert set(redis_client.smembers(f"user_sessions:{email}")) == set()


def test_get_refresh_jti_returns_none_for_garbage():
    from app.core.auth import get_refresh_jti
    assert get_refresh_jti("not.a.valid.token") is None


def test_get_refresh_jti_returns_none_for_access_token():
    from app.core.auth import create_access_token, get_refresh_jti
    assert get_refresh_jti(create_access_token("x@y.z")) is None


def test_logout_others_endpoint(db_ok, redis_ok):
    """Sessions A/B/C are modeled as three separate TestClient instances
    (each its own cookie jar) — three different devices/browsers logged
    into the same account — since the refresh token is now an httpOnly
    cookie rather than a value the test can carry around on one shared
    client."""
    import uuid

    from fastapi.testclient import TestClient

    from app.main import app
    client_a = TestClient(app)
    client_b = TestClient(app)
    client_c = TestClient(app)
    email = f"logout-others-{uuid.uuid4().hex[:8]}@example.com"
    create_test_user(email)
    a = client_a.post("/auth/login", data={"username": email, "password": "secret123"}).json()
    b = client_b.post("/auth/login", data={"username": email, "password": "secret123"}).json()
    c = client_c.post("/auth/login", data={"username": email, "password": "secret123"}).json()

    resp = client_a.post("/auth/logout-others",
                         headers={"Authorization": f"Bearer {a['access_token']}"})
    assert resp.status_code == 200
    assert resp.json()["revoked"] == 2

    assert client_a.post("/auth/refresh").status_code == 200
    assert client_b.post("/auth/refresh").status_code == 401
    assert client_c.post("/auth/refresh").status_code == 401

    # bug #15: logout-others must also kill b/c's still-unexpired access
    # tokens immediately, not just their refresh tokens
    assert client_b.get("/auth/me", headers={"Authorization": f"Bearer {b['access_token']}"}).status_code == 401
    assert client_c.get("/auth/me", headers={"Authorization": f"Bearer {c['access_token']}"}).status_code == 401
