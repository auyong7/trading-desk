"""
/ws/quotes authentication (UAT 2026-07-11 H1, hardened per security audit
2026-07-17 L4): the token travels as a Sec-WebSocket-Protocol value instead
of a query param (query params land in proxy/access logs); anything invalid
is closed with code 4401 before accept, same as before.
"""
import json

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.core.auth import create_access_token, decode_token, invalidate_sessions_before_now
from app.core.redis_client import redis_client
from app.main import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def _token_only_auth(monkeypatch):
    """Most tests mint tokens for users that don't exist in the DB; keep the
    token checks (signature, expiry, session cutoff) but skip the account
    lookup. Tests of the account check restore the real get_current_user."""
    monkeypatch.setattr("app.api.ws.get_current_user", decode_token)


@pytest.fixture(autouse=True)
def _fresh_redis_async(monkeypatch):
    """Each websocket_connect runs on its own event loop; the shared module-level
    redis_async keeps pooled connections bound to a loop that is already closed,
    which kills the reader task and leaves receive_json() waiting forever."""
    import redis.asyncio

    from app.core.config import settings
    monkeypatch.setattr("app.api.ws.redis_async", redis.asyncio.from_url(
        settings.REDIS_URL, decode_responses=True,
        socket_connect_timeout=2, socket_timeout=5,
    ))


def test_ws_rejects_missing_token():
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/ws/quotes"):
            pass
    assert exc_info.value.code == 4401


def test_ws_rejects_invalid_token():
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/ws/quotes", subprotocols=["not.a.jwt"]):
            pass
    assert exc_info.value.code == 4401


def test_ws_accepts_valid_token():
    token = create_access_token("ws@example.com")
    with client.websocket_connect("/ws/quotes", subprotocols=[token]) as ws:
        ws.send_json({"subscribe": ["AAPL"]})
    # connected and subscribed without a rejection — auth path is open


@pytest.mark.timeout(15)
def test_ws_subscription_count_is_capped(redis_ok):
    """Black-box check: seed quotes for 80 symbols, subscribe to all 80, and
    confirm a single push tick never carries more than the 50-symbol cap."""
    token = create_access_token("ws@example.com")
    symbols = [f"CAPSYM{i}" for i in range(80)]
    for s in symbols:
        redis_client.set(f"quote:{s}", json.dumps({"bid": 1.0, "ask": 1.01}), ex=10)
    try:
        with client.websocket_connect("/ws/quotes", subprotocols=[token]) as ws:
            ws.send_json({"subscribe": symbols})
            msg = ws.receive_json()
        assert len(msg["quotes"]) <= 50
    finally:
        redis_client.delete(*[f"quote:{s}" for s in symbols])


def test_valid_symbols_filters_syntax_length_and_duplicates():
    from app.api.ws import _valid_symbols
    assert _valid_symbols(["aapl", "AAPL", "BRK.B", "x" * 11, "bad sym", "", 5, "../x"]) == ["AAPL", "BRK.B"]
    assert _valid_symbols("AAPL") == []


def test_ws_rejects_token_for_disabled_account(db_ok, monkeypatch):
    """L4: an access token for a disabled account is refused, same as HTTP routes."""
    import uuid

    from sqlalchemy import update
    from sqlalchemy.orm import Session

    from app.core.auth import get_current_user
    from app.core.database import sync_engine
    from app.models.user import User
    from tests.user_helpers import create_test_user
    monkeypatch.setattr("app.api.ws.get_current_user", get_current_user)
    email = create_test_user(f"ws-disabled-{uuid.uuid4().hex[:8]}@example.com")
    token = create_access_token(email)
    with Session(sync_engine) as session:
        session.execute(update(User).where(User.email == email).values(is_active=False))
        session.commit()
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/ws/quotes", subprotocols=[token]):
            pass
    assert exc_info.value.code == 4401


@pytest.mark.timeout(15)
def test_ws_open_connection_is_closed_after_session_cutoff(redis_ok, monkeypatch):
    """L4: logout / password change invalidates access tokens; a socket opened
    with one must be closed at the next re-check instead of streaming forever."""
    import uuid
    monkeypatch.setattr("app.api.ws._PUSH_INTERVAL", 0.05)
    monkeypatch.setattr("app.api.ws._REAUTH_TICKS", 2)
    email = f"ws-cutoff-{uuid.uuid4().hex[:8]}@example.com"
    token = create_access_token(email)
    with client.websocket_connect("/ws/quotes", subprotocols=[token]) as ws:
        invalidate_sessions_before_now(email)
        with pytest.raises(WebSocketDisconnect) as exc_info:
            ws.receive_json()
    assert exc_info.value.code == 4401


def test_ws_rejects_expired_token():
    """A correctly signed access token past its exp is refused at connect."""
    from app.core.auth import _create_token
    token = _create_token("ws@example.com", "access", expire_minutes=-1)
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/ws/quotes", subprotocols=[token]):
            pass
    assert exc_info.value.code == 4401


def test_ws_rejects_token_revoked_by_session_cutoff(redis_ok):
    """An unexpired access token issued before logout / password change
    (invalidate_sessions_before_now) is refused at connect, not just on an
    already-open socket."""
    import uuid
    email = f"ws-revoked-{uuid.uuid4().hex[:8]}@example.com"
    token = create_access_token(email)
    invalidate_sessions_before_now(email)
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/ws/quotes", subprotocols=[token]):
            pass
    assert exc_info.value.code == 4401


def test_ws_rejects_refresh_token():
    """A refresh token is not an access token, even with a valid signature."""
    from app.core.auth import _create_refresh_token
    token, _ = _create_refresh_token("ws@example.com", family_id="ws-test")
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/ws/quotes", subprotocols=[token]):
            pass
    assert exc_info.value.code == 4401
