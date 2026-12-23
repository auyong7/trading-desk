import functools
import uuid
from datetime import datetime, timedelta, timezone
from typing import Annotated

import bcrypt
import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import sync_engine
from app.core.redis_client import redis_client
from app.models.user import User

_ALGORITHM = "HS256"
_ACCESS_TOKEN_EXPIRE_MINUTES = 60 * 8       # 8 hours (§9.2)
_REFRESH_TOKEN_EXPIRE_MINUTES = 60 * 24 * 30  # 30 days (§9.2)
_REFRESH_JTI_PREFIX = "refresh_jti:"  # server-side allowlist of live refresh tokens
_USER_SESSIONS_PREFIX = "user_sessions:"  # SET of live refresh-token jtis per email, for revoke_all_sessions
_REFRESH_FAMILY_PREFIX = "refresh_family:"  # current jti for a refresh-token family
_REFRESH_USED_PREFIX = "refresh_used:"  # consumed jti -> family, for replay detection
_REFRESH_REUSE_GRACE_SECONDS = 10  # a reload can abort a refresh after the server rotated the token
_SESSIONS_VALID_AFTER_PREFIX = "sessions_valid_after:"  # epoch seconds; access tokens issued before this are rejected

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/login")


def hash_password(plain: str) -> str:
    return bcrypt.hashpw(plain.encode(), bcrypt.gensalt()).decode()


_BCRYPT_MAX_BYTES = 72  # bcrypt>=5 raises ValueError past this instead of truncating


def verify_password(plain: str, hashed: str) -> bool:
    if len(plain.encode()) > _BCRYPT_MAX_BYTES:
        return False  # can never match a stored hash; avoids an unhandled 500
    return bcrypt.checkpw(plain.encode(), hashed.encode())


@functools.cache
def _dummy_hash() -> str:
    return hash_password(uuid.uuid4().hex)


def burn_password_check(plain: str) -> None:
    """Spend one bcrypt verification for an unknown account so login timing
    doesn't reveal which emails exist."""
    verify_password(plain, _dummy_hash())


def _create_token(subject: str, token_type: str, expire_minutes: int,
                  jti: str | None = None, extra_claims: dict | None = None) -> str:
    now = datetime.now(timezone.utc)
    expire = now + timedelta(minutes=expire_minutes)
    # Sub-second precision (not truncated to int) so it lines up with
    # invalidate_sessions_before_now's cutoff at the same resolution —
    # whole-second truncation would make a token minted in the same second
    # as a password-change/logout-others call ambiguous either way.
    payload = {"sub": subject, "exp": expire, "iat": now.timestamp(), "type": token_type}
    if jti:
        payload["jti"] = jti
    if extra_claims:
        payload.update(extra_claims)
    return jwt.encode(payload, settings.JWT_SECRET, algorithm=_ALGORITHM)


def create_access_token(subject: str) -> str:
    return _create_token(subject, "access", _ACCESS_TOKEN_EXPIRE_MINUTES)


def _create_refresh_token(subject: str, family_id: str, jti: str | None = None) -> tuple[str, str]:
    """Build a refresh JWT without changing Redis state."""
    jti = jti or uuid.uuid4().hex
    return _create_token(
        subject, "refresh", _REFRESH_TOKEN_EXPIRE_MINUTES, jti=jti,
        extra_claims={"fid": family_id},
    ), jti


def create_refresh_token(subject: str) -> str:
    """Mint a refresh token and register its jti in Redis so it can be
    revoked server-side (rotation on /auth/refresh, deletion on logout)."""
    family_id = uuid.uuid4().hex
    token, jti = _create_refresh_token(subject, family_id)
    redis_client.setex(_REFRESH_JTI_PREFIX + jti,
                       _REFRESH_TOKEN_EXPIRE_MINUTES * 60, subject)
    redis_client.sadd(_USER_SESSIONS_PREFIX + subject, jti)
    redis_client.expire(_USER_SESSIONS_PREFIX + subject, _REFRESH_TOKEN_EXPIRE_MINUTES * 60)
    redis_client.setex(_REFRESH_FAMILY_PREFIX + family_id,
                       _REFRESH_TOKEN_EXPIRE_MINUTES * 60, jti)
    return token


_MFA_PENDING_TOKEN_EXPIRE_MINUTES = 5  # proves the password step already succeeded;
                                        # the real security boundary is the TOTP/backup
                                        # code check in POST /auth/login/verify-2fa


_MFA_USED_PREFIX = "mfa_pending_used:"  # consumed mfa_pending jtis; one successful verify per token


def create_mfa_pending_token(subject: str) -> str:
    return _create_token(subject, "mfa_pending", _MFA_PENDING_TOKEN_EXPIRE_MINUTES,
                         jti=uuid.uuid4().hex)


def consume_mfa_pending_token(token: str) -> None:
    """Mark an mfa_pending token spent (atomic SET NX). Call only after the
    second factor verified, before minting credentials. Raises 401 if the
    token was already used, has no jti, or Redis can't enforce it (fail closed)."""
    jti = _decode_payload(token).get("jti", "")
    try:
        first_use = bool(jti) and redis_client.set(
            _MFA_USED_PREFIX + jti, "1", nx=True, ex=_MFA_PENDING_TOKEN_EXPIRE_MINUTES * 60)
    except Exception as exc:
        raise _unauthorized(exc) from exc
    if not first_use:
        raise _unauthorized(ValueError("mfa challenge already used"))


def _unauthorized(exc: Exception) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired token",
        headers={"WWW-Authenticate": "Bearer"},
    )


def _decode_payload(token: str) -> dict:
    try:
        return jwt.decode(token, settings.JWT_SECRET, algorithms=[_ALGORITHM])
    except jwt.PyJWTError as exc:
        raise _unauthorized(exc) from exc


def decode_token(token: str, expected_type: str = "access") -> str:
    """Decode JWT and return the subject (email). Raises HTTPException on failure.

    Tokens minted before the refresh flow carry no `type` claim and are
    treated as access tokens until they expire. Refresh tokens must also
    carry a jti that is still registered in Redis — a rotated-away or
    logged-out refresh token fails here even if its signature is valid."""
    payload = _decode_payload(token)
    try:
        subject: str = payload.get("sub", "")
        if not subject:
            raise ValueError("empty sub")
        token_type = payload.get("type", "access")
        if token_type != expected_type:
            raise ValueError(f"expected {expected_type} token, got {token_type}")
        if expected_type == "refresh":
            jti = payload.get("jti", "")
            if not jti or not redis_client.get(_REFRESH_JTI_PREFIX + jti):
                raise ValueError("refresh token revoked or unknown")
        elif expected_type == "access":
            valid_after = redis_client.get(_SESSIONS_VALID_AFTER_PREFIX + subject)
            if valid_after is not None and payload.get("iat", 0) < float(valid_after):
                raise ValueError("access token invalidated by a session-wide reset")
        return subject
    except ValueError as exc:
        raise _unauthorized(exc) from exc


def revoke_refresh_token(token: str) -> None:
    """Best-effort revocation: drop the token's jti from Redis. Invalid or
    already-revoked tokens are ignored — revoking is idempotent."""
    try:
        payload = _decode_payload(token)
    except HTTPException:
        return
    jti = payload.get("jti")
    subject = payload.get("sub")
    family_id = payload.get("fid")
    if jti:
        redis_client.delete(_REFRESH_JTI_PREFIX + jti)
        if subject:
            redis_client.srem(_USER_SESSIONS_PREFIX + subject, jti)
        if family_id and redis_client.get(_REFRESH_FAMILY_PREFIX + family_id) == jti:
            redis_client.delete(_REFRESH_FAMILY_PREFIX + family_id)


_ROTATE_REFRESH_TOKEN_LUA = """
local old_value = redis.call('GET', KEYS[1])
if old_value then
    redis.call('DEL', KEYS[1])
    redis.call('SREM', KEYS[2], ARGV[1])
    redis.call('SETEX', KEYS[3], ARGV[3], ARGV[2])
    redis.call('SADD', KEYS[2], ARGV[4])
    redis.call('EXPIRE', KEYS[2], ARGV[3])
    redis.call('SETEX', KEYS[4], ARGV[3], ARGV[4])
    redis.call('SETEX', KEYS[5], ARGV[3], ARGV[5])
    return ARGV[4]
end

local reused_family = redis.call('GET', KEYS[5])
if reused_family then
    local family_key = ARGV[6] .. reused_family
    local active_jti = redis.call('GET', family_key)
    if active_jti and reused_family == ARGV[5]
            and redis.call('TTL', KEYS[5]) >= ARGV[3] - ARGV[8]
            and redis.call('EXISTS', ARGV[7] .. active_jti) == 1 then
        return active_jti
    end
    if active_jti then
        redis.call('DEL', ARGV[7] .. active_jti)
        redis.call('SREM', KEYS[2], active_jti)
    end
    redis.call('DEL', family_key)
end
return false
"""


def rotate_refresh_token(token: str) -> tuple[str, str]:
    """Atomically consume a refresh token and issue its only successor.

    A replay of a previously consumed token invalidates the current token in
    the same family.  That deliberately forces a new login instead of letting
    an attacker and the legitimate browser keep parallel descendants.  Within
    _REFRESH_REUSE_GRACE_SECONDS the replay gets the family's current token
    instead: overlapping refreshes from quick reloads all end up with it.
    """
    payload = _validated_refresh_payload(token)
    subject = payload["sub"]
    jti = payload["jti"]

    # Tokens minted before family tracking can be consumed safely once; their
    # successor starts a tracked family.  Only newly minted tokens can carry
    # replay detection because a legacy JWT has no signed family claim.
    family_id = payload.get("fid") or uuid.uuid4().hex
    successor, successor_jti = _create_refresh_token(subject, family_id)
    ttl = _REFRESH_TOKEN_EXPIRE_MINUTES * 60
    result = redis_client.eval(
        _ROTATE_REFRESH_TOKEN_LUA,
        5,
        _REFRESH_JTI_PREFIX + jti,
        _USER_SESSIONS_PREFIX + subject,
        _REFRESH_JTI_PREFIX + successor_jti,
        _REFRESH_FAMILY_PREFIX + family_id,
        _REFRESH_USED_PREFIX + jti,
        jti,
        subject,
        ttl,
        successor_jti,
        family_id,
        _REFRESH_FAMILY_PREFIX,
        _REFRESH_JTI_PREFIX,
        _REFRESH_REUSE_GRACE_SECONDS,
    )
    if not result:
        raise _unauthorized(ValueError("refresh token revoked or reused"))
    if result != successor_jti:
        successor, _ = _create_refresh_token(subject, family_id, jti=str(result))
    return subject, successor


def get_refresh_token_subject(token: str) -> str:
    """Validate a refresh JWT without consulting its mutable Redis state.

    Rotation must let its Lua script see an already-consumed JTI so it can
    recognize a replay and revoke the active family member.  Callers must use
    :func:`rotate_refresh_token` before accepting the token for a session.
    """
    return _validated_refresh_payload(token)["sub"]


def _validated_refresh_payload(token: str) -> dict:
    payload = _decode_payload(token)
    try:
        subject = payload.get("sub", "")
        jti = payload.get("jti", "")
        if payload.get("type") != "refresh" or not subject or not jti:
            raise ValueError("not a refresh token")
        return {"sub": subject, "jti": jti, "fid": payload.get("fid")}
    except ValueError as exc:
        raise _unauthorized(exc) from exc


def get_current_user(token: Annotated[str, Depends(oauth2_scheme)]) -> str:
    """Validate a Bearer token and ensure its account still has access.

    JWT signature/expiry validation alone is insufficient: an access token
    issued before an administrator disables or deletes the account must not
    remain usable until its normal expiry.  This is the shared dependency for
    protected API routes, so the database check makes that state effective on
    the next request.
    """
    email = decode_token(token)
    with Session(sync_engine) as session:
        user = session.execute(
            select(User.is_active).where(User.email == email)
        ).scalar_one_or_none()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Account not found or disabled",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return email


def revoke_all_sessions(email: str, except_jti: str | None = None) -> int:
    """Revoke every refresh-token session for `email` except `except_jti`.
    Self-pruning: also SREMs jtis whose forward key already expired, so the
    set doesn't accumulate stale entries over time."""
    key = _USER_SESSIONS_PREFIX + email
    jtis = redis_client.smembers(key)
    revoked = 0
    for jti in jtis:
        if jti == except_jti:
            continue
        if redis_client.delete(_REFRESH_JTI_PREFIX + jti):
            revoked += 1
        redis_client.srem(key, jti)
    return revoked


def invalidate_sessions_before_now(email: str) -> None:
    """Access tokens are stateless JWTs with an 8h lifetime and can't be
    revoked individually — this marks a cutoff so decode_token rejects any
    access token issued before it, even though it's still unexpired. Call
    on password change / logout-others so a leaked access token stops
    working immediately instead of surviving up to 8h.

    Stored with sub-second precision (unlike `iat`, which is whole seconds)
    so a token minted in the same wall-clock second as this call is still
    reliably caught by decode_token's `iat < valid_after` check."""
    now = datetime.now(timezone.utc).timestamp()
    redis_client.setex(_SESSIONS_VALID_AFTER_PREFIX + email, _ACCESS_TOKEN_EXPIRE_MINUTES * 60, repr(now))


def get_refresh_jti(token: str) -> str | None:
    """Best-effort decode of a refresh token to read its jti, used only to
    identify "this session" so it can be excluded from revoke_all_sessions.
    Never raises — an invalid/expired/wrong-type token just yields None."""
    try:
        payload = _decode_payload(token)
    except HTTPException:
        return None
    if payload.get("type") != "refresh":
        return None
    return payload.get("jti")
