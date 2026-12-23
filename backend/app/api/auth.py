import io
import secrets
from pathlib import Path
from typing import Annotated, Literal

import anyio
from fastapi import APIRouter, Depends, File, HTTPException, Request, Response, UploadFile, status
from fastapi.security import OAuth2PasswordRequestForm
from PIL import Image
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core import audit, totp
from app.core.auth import (
    burn_password_check,
    consume_mfa_pending_token,
    create_access_token,
    create_mfa_pending_token,
    create_refresh_token,
    decode_token,
    get_refresh_jti,
    get_refresh_token_subject,
    hash_password,
    invalidate_sessions_before_now,
    revoke_all_sessions,
    revoke_refresh_token,
    rotate_refresh_token,
    verify_password,
)
from app.core.config import settings
from app.core.database import sync_engine
from app.core.deps import get_current_user_row
from app.core.encryption import decrypt, encrypt
from app.core.rate_limiter import consume_rate_limit
from app.models.user import User
from app.schemas.auth import (
    ChangePasswordRequest,
    LanguagePreference,
    LoginResponse,
    MeResponse,
    RegisterRequest,
    TokenResponse,
    TotpDisableRequest,
    TotpEnableRequest,
    TotpEnableResponse,
    TotpSetupRequest,
    TotpSetupResponse,
    TotpStatusResponse,
    Verify2FARequest,
)

router = APIRouter(prefix="/auth", tags=["auth"])

UPLOAD_ROOT = Path(__file__).resolve().parent.parent.parent / "uploads"
AVATAR_DIR = UPLOAD_ROOT / "avatars"
_ALLOWED_AVATAR_TYPES = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}
_MAX_AVATAR_BYTES = 2 * 1024 * 1024
_UPLOAD_CHUNK_BYTES = 64 * 1024


def _matches_declared_image_type(content_type: str, contents: bytes) -> bool:
    """Magic-byte check so a renamed/relabeled file can't ride in on a
    trusted-but-spoofable Content-Type header."""
    if content_type == "image/png":
        return contents.startswith(b"\x89PNG\r\n\x1a\n")
    if content_type == "image/jpeg":
        return contents.startswith(b"\xff\xd8\xff")
    if content_type == "image/webp":
        return contents.startswith(b"RIFF") and contents[8:12] == b"WEBP"
    return False

_MAX_AVATAR_DIMENSION = 4096


_AVATAR_FORMATS = {"image/png": "PNG", "image/jpeg": "JPEG", "image/webp": "WEBP"}


def _normalize_avatar(contents: bytes, content_type: str) -> bytes:
    """Decode and re-encode the upload: rejects unreadable images and canvases
    over _MAX_AVATAR_DIMENSION (a tiny compressed file can expand to gigabytes
    in a browser), and strips metadata/trailing bytes from what gets stored."""
    fmt = _AVATAR_FORMATS[content_type]
    try:
        with Image.open(io.BytesIO(contents)) as img:
            width, height = img.size
            if width > _MAX_AVATAR_DIMENSION or height > _MAX_AVATAR_DIMENSION:
                raise HTTPException(
                    status_code=422,
                    detail=f"Avatar must be at most {_MAX_AVATAR_DIMENSION}x{_MAX_AVATAR_DIMENSION} pixels")
            img.load()
            out = io.BytesIO()
            (img.convert("RGB") if fmt == "JPEG" and img.mode != "RGB" else img).save(out, format=fmt)
            return out.getvalue()
    except HTTPException:
        raise
    except Image.DecompressionBombError:
        raise HTTPException(
            status_code=422,
            detail=f"Avatar must be at most {_MAX_AVATAR_DIMENSION}x{_MAX_AVATAR_DIMENSION} pixels") from None
    except Exception:
        raise HTTPException(status_code=415, detail="File is not a readable image") from None


def _store_avatar(user_id: int, relative_path: str, contents: bytes) -> None:
    AVATAR_DIR.mkdir(parents=True, exist_ok=True)
    with Session(sync_engine) as session:
        db_user = session.get(User, user_id)
        if db_user is None:
            raise HTTPException(status_code=404, detail="Account not found")
        old_path = db_user.avatar_path
        (UPLOAD_ROOT / relative_path).write_bytes(contents)
        db_user.avatar_path = relative_path
        session.commit()
    if old_path and old_path != relative_path:
        (UPLOAD_ROOT / old_path).unlink(missing_ok=True)


_LOGIN_RATE_LIMIT_PER_MINUTE = 5
_LOGIN_ACCOUNT_RATE_LIMIT_PER_MINUTE = 20

# Refresh token storage (compliance audit 2026-09-20 P4-2): the refresh JWT
# lives only in an httpOnly cookie, never in a JS-readable response body or
# localStorage, so an XSS payload that runs script can't exfiltrate it. Path
# is scoped to /auth so the cookie is only ever sent to the endpoints that
# need it (refresh, logout, change-password, logout-others, 2fa/enable).
# Secure is gated on ENVIRONMENT rather than hardcoded true so it still works
# over plain http in local dev.
_REFRESH_COOKIE_NAME = "refresh_token"
_REFRESH_COOKIE_PATH = "/auth"
_REFRESH_COOKIE_MAX_AGE = 60 * 60 * 24 * 30  # 30 days — matches create_refresh_token's lifetime


def _set_refresh_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=_REFRESH_COOKIE_NAME,
        value=token,
        max_age=_REFRESH_COOKIE_MAX_AGE,
        path=_REFRESH_COOKIE_PATH,
        httponly=True,
        samesite="strict",
        secure=settings.ENVIRONMENT.strip().lower() == "production",
    )


def _clear_refresh_cookie(response: Response) -> None:
    response.delete_cookie(key=_REFRESH_COOKIE_NAME, path=_REFRESH_COOKIE_PATH)


def _current_session_jti(request: Request) -> str | None:
    """The calling session's own refresh-token jti, read from its httpOnly
    cookie — used to exclude "this session" from a mass revoke (change
    password / logout-others / 2fa-enable), same as the except_jti pattern
    used before the cookie migration, just sourced from the cookie instead
    of a request-body field."""
    token = request.cookies.get(_REFRESH_COOKIE_NAME)
    return get_refresh_jti(token) if token else None


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _enforce_login_rate_limit(request: Request, form: OAuth2PasswordRequestForm = Depends()) -> OAuth2PasswordRequestForm:
    """Per IP+email cap on /auth/login attempts — unthrottled login was an
    open brute-force surface (security audit 2026-07-17 H3) — plus a per-account
    cap, so that many addresses don't each get their own budget."""
    bucket = f"login:{form.username}:{request.client.host if request.client else 'unknown'}"
    if not (consume_rate_limit(bucket, _LOGIN_RATE_LIMIT_PER_MINUTE)
            and consume_rate_limit(f"login:user:{form.username.lower()}",
                                   _LOGIN_ACCOUNT_RATE_LIMIT_PER_MINUTE)):
        raise HTTPException(
            status_code=429,
            detail="Too many login attempts — retry in a minute",
        )
    return form


@router.post("/register", status_code=status.HTTP_201_CREATED)
def register(body: RegisterRequest) -> dict:
    """One-time local bootstrap for the single-administrator appliance.

    Normal provisioning uses ADMIN_EMAIL and ADMIN_PASSWORD at startup. This
    endpoint is available only for a fresh installation that deliberately set
    REGISTRATION_ENABLED=true; it can create exactly one administrator.
    """
    if not settings.REGISTRATION_ENABLED:
        raise HTTPException(status_code=403, detail="Registration is disabled")
    with Session(sync_engine) as session:
        # The advisory lock closes the check-then-insert race between two
        # bootstrap requests. PostgreSQL releases it automatically at commit
        # or rollback; the partial unique index is the durable backstop.
        session.execute(text("SELECT pg_advisory_xact_lock(:lock_id)"),
                        {"lock_id": 731_942_117})
        if session.execute(select(User.id).limit(1)).scalar_one_or_none() is not None:
            raise HTTPException(
                status_code=403,
                detail="Administrator already provisioned; registration is closed",
            )
        user = User(email=body.email, hashed_password=hash_password(body.password), is_admin=True)
        session.add(user)
        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            raise HTTPException(status_code=403,
                                detail="Administrator already provisioned; registration is closed")
    return {"message": "Administrator created"}


@router.post("/login", response_model=LoginResponse)
def login(request: Request, response: Response,
         form: OAuth2PasswordRequestForm = Depends(_enforce_login_rate_limit)) -> LoginResponse:
    with Session(sync_engine) as session:
        user = session.execute(
            select(User).where(User.email == form.username)
        ).scalar_one_or_none()

    if not user:
        burn_password_check(form.password)
    if not user or not verify_password(form.password, user.hashed_password):
        if user:  # an unknown address would let anyone fill the log
            audit.record_safely("login_failed", user.email, ip=_client_ip(request), step="password")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not user.is_active:
        raise HTTPException(status_code=403, detail="Account disabled")

    if user.totp_enabled:
        return LoginResponse(mfa_required=True, mfa_token=create_mfa_pending_token(user.email))

    audit.record_safely("login", user.email, ip=_client_ip(request))
    _set_refresh_cookie(response, create_refresh_token(subject=user.email))
    return LoginResponse(access_token=create_access_token(subject=user.email))


_2FA_RATE_LIMIT_PER_MINUTE = 5
_2FA_ACCOUNT_RATE_LIMIT_PER_MINUTE = 10


def _enforce_2fa_rate_limit(request: Request, body: Verify2FARequest) -> Verify2FARequest:
    """Per-email+IP cap on /auth/login/verify-2fa — a 6-digit TOTP code is
    only ~1M combinations; without this an unlimited-attempt brute force
    against a stolen mfa_token would be feasible within the 90s acceptance
    window's neighboring windows over time."""
    email = decode_token(body.mfa_token, expected_type="mfa_pending")
    bucket = f"2fa:{email}:{request.client.host if request.client else 'unknown'}"
    # The account-wide ceiling stops a distributed attacker from getting a fresh
    # per-IP budget for the same account.
    if not (consume_rate_limit(bucket, _2FA_RATE_LIMIT_PER_MINUTE)
            and consume_rate_limit(f"2fa:user:{email}", _2FA_ACCOUNT_RATE_LIMIT_PER_MINUTE)):
        raise HTTPException(status_code=429, detail="Too many two-factor attempts — retry in a minute")
    return body


_REAUTH_RATE_LIMIT_PER_MINUTE = 5


def _reauth_user(user: Annotated[User, Depends(get_current_user_row)]) -> User:
    """Per-account cap on routes that re-check the password and/or a TOTP
    code (change-password, 2fa/setup, 2fa/disable). Without it a stolen
    access token was an unthrottled oracle for both secrets."""
    if not consume_rate_limit(f"reauth:{user.id}", _REAUTH_RATE_LIMIT_PER_MINUTE):
        raise HTTPException(status_code=429, detail="Too many attempts — retry in a minute")
    return user


@router.post("/login/verify-2fa", response_model=TokenResponse)
def verify_2fa(request: Request, response: Response,
              body: Verify2FARequest = Depends(_enforce_2fa_rate_limit)) -> TokenResponse:
    email = decode_token(body.mfa_token, expected_type="mfa_pending")

    with Session(sync_engine) as session:
        user = session.execute(select(User).where(User.email == email)).scalar_one_or_none()
        if not user or not user.is_active or not user.totp_enabled or not user.totp_secret_encrypted:
            raise HTTPException(status_code=401, detail="Two-factor verification unavailable")

        if totp.verify_code(decrypt(user.totp_secret_encrypted), body.code):
            consume_mfa_pending_token(body.mfa_token)
            audit.record_safely("login", email, ip=_client_ip(request), second_factor="authenticator")
            _set_refresh_cookie(response, create_refresh_token(subject=email))
            return TokenResponse(access_token=create_access_token(subject=email))

        backup_codes = user.totp_backup_codes or []
        for i, hashed in enumerate(backup_codes):
            if verify_password(body.code.strip(), hashed):
                consume_mfa_pending_token(body.mfa_token)
                db_user = session.get(User, user.id)
                if db_user is None:
                    raise HTTPException(status_code=404, detail="Account not found")
                db_user.totp_backup_codes = backup_codes[:i] + backup_codes[i + 1:]
                audit.record(session, "login", email, ip=_client_ip(request), second_factor="backup code")
                session.commit()
                _set_refresh_cookie(response, create_refresh_token(subject=email))
                return TokenResponse(access_token=create_access_token(subject=email))

    audit.record_safely("login_failed", email, ip=_client_ip(request), step="second factor")
    raise HTTPException(status_code=401, detail="Invalid two-factor code")


@router.post("/refresh", response_model=TokenResponse)
def refresh(request: Request, response: Response) -> TokenResponse:
    """Exchange the httpOnly refresh cookie for a new access token, rotating
    the refresh token (the old one is revoked server-side). 401 on a
    missing/expired/invalid/revoked/wrong-type token → re-login."""
    refresh_token = request.cookies.get(_REFRESH_COOKIE_NAME)
    if not refresh_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="No refresh token")
    # Do not pre-check the Redis JTI here: rotate_refresh_token's Lua script
    # needs to observe consumed tokens to detect replay and revoke the family.
    email = get_refresh_token_subject(refresh_token)

    with Session(sync_engine) as session:
        user = session.execute(
            select(User).where(User.email == email)
        ).scalar_one_or_none()
    if not user or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="Account not found or disabled")

    _, rotated_refresh_token = rotate_refresh_token(refresh_token)
    _set_refresh_cookie(response, rotated_refresh_token)
    return TokenResponse(access_token=create_access_token(subject=email))


@router.post("/logout")
def logout(request: Request, response: Response) -> dict:
    """Revoke the refresh token server-side, clear its cookie, and cut off
    access tokens issued before now (the subject comes from the validated
    refresh cookie, so logout still works without a bearer token)."""
    refresh_token = request.cookies.get(_REFRESH_COOKIE_NAME)
    if refresh_token:
        try:
            invalidate_sessions_before_now(get_refresh_token_subject(refresh_token))
        except HTTPException:
            pass  # invalid/expired cookie: nothing to invalidate
        revoke_refresh_token(refresh_token)
    _clear_refresh_cookie(response)
    return {"message": "Logged out"}


def _require_totp_code(db_user: User, code: str | None) -> None:
    if not db_user.totp_secret_encrypted or not code or not totp.verify_code(
            decrypt(db_user.totp_secret_encrypted), code):
        raise HTTPException(status_code=400, detail="Invalid two-factor code")


@router.post("/change-password")
def change_password(request: Request, body: ChangePasswordRequest,
                    user: Annotated[User, Depends(_reauth_user)]) -> dict:
    if not verify_password(body.current_password, user.hashed_password):
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    except_jti = _current_session_jti(request)
    with Session(sync_engine) as session:
        db_user = session.get(User, user.id)
        if db_user is None:
            raise HTTPException(status_code=404, detail="Account not found")
        if db_user.totp_enabled:
            _require_totp_code(db_user, body.code)
        db_user.hashed_password = hash_password(body.new_password)
        audit.record(session, "password_changed", user.email)
        session.commit()
    revoked = revoke_all_sessions(user.email, except_jti=except_jti)
    invalidate_sessions_before_now(user.email)
    return {"message": "Password changed", "revoked_sessions": revoked}


@router.post("/logout-others")
def logout_others(request: Request,
                  user: Annotated[User, Depends(get_current_user_row)]) -> dict:
    except_jti = _current_session_jti(request)
    revoked = revoke_all_sessions(user.email, except_jti=except_jti)
    invalidate_sessions_before_now(user.email)
    return {"revoked": revoked}


def _avatar_url(relative_path: str) -> str:
    """A same-extension re-upload reuses the identical URL, so append the
    file's mtime as a cache-busting query param — otherwise the browser can
    keep showing the stale cached image after a re-upload."""
    try:
        mtime = int((UPLOAD_ROOT / relative_path).stat().st_mtime)
    except OSError:
        mtime = 0
    return f"/uploads/{relative_path}?v={mtime}"


@router.get("/me", response_model=MeResponse)
def me(user: Annotated[User, Depends(get_current_user_row)]) -> MeResponse:
    avatar_url = _avatar_url(user.avatar_path) if user.avatar_path else None
    language: Literal["en", "zh-TW"] = "zh-TW" if user.preferred_language == "zh-TW" else "en"
    return MeResponse(id=user.id, email=user.email, avatar_url=avatar_url,
                      is_admin=user.is_admin, preferred_language=language)


@router.put("/preferences/language")
def set_language_preference(body: LanguagePreference,
                            user: Annotated[User, Depends(get_current_user_row)]) -> dict:
    with Session(sync_engine) as session:
        db_user = session.get(User, user.id)
        if db_user is None:
            raise HTTPException(status_code=404, detail="Account not found")
        db_user.preferred_language = body.language
        session.commit()
    return {"preferred_language": body.language}


@router.post("/avatar")
async def upload_avatar(user: Annotated[User, Depends(get_current_user_row)],
                        file: UploadFile = File(...)) -> dict:
    ext = _ALLOWED_AVATAR_TYPES.get(file.content_type or "")
    if ext is None:
        raise HTTPException(status_code=415, detail="Only PNG, JPEG, or WebP images are allowed")

    buf = bytearray()
    while chunk := await file.read(_UPLOAD_CHUNK_BYTES):
        buf.extend(chunk)
        if len(buf) > _MAX_AVATAR_BYTES:
            raise HTTPException(status_code=413, detail="Avatar must be 2MB or smaller")
    contents = bytes(buf)

    if not _matches_declared_image_type(file.content_type or "", contents):
        raise HTTPException(status_code=415, detail="File content does not match its declared image type")

    contents = await anyio.to_thread.run_sync(_normalize_avatar, contents, file.content_type or "")

    relative_path = f"avatars/{user.id}-{secrets.token_hex(16)}.{ext}"  # unguessable: /uploads is unauthenticated
    # Blocking disk + DB work runs off the event loop.
    await anyio.to_thread.run_sync(_store_avatar, user.id, relative_path, contents)
    return {"avatar_url": _avatar_url(relative_path)}


@router.delete("/avatar")
def delete_avatar(user: Annotated[User, Depends(get_current_user_row)]) -> dict:
    with Session(sync_engine) as session:
        db_user = session.get(User, user.id)
        if db_user is None:
            raise HTTPException(status_code=404, detail="Account not found")
        old_path = db_user.avatar_path
        db_user.avatar_path = None
        session.commit()
    if old_path:
        (UPLOAD_ROOT / old_path).unlink(missing_ok=True)
    return {"message": "Avatar removed"}


@router.get("/2fa/status", response_model=TotpStatusResponse)
def totp_status(user: Annotated[User, Depends(get_current_user_row)]) -> TotpStatusResponse:
    return TotpStatusResponse(enabled=user.totp_enabled)


@router.post("/2fa/setup", response_model=TotpSetupResponse)
def totp_setup(user: Annotated[User, Depends(_reauth_user)],
               body: TotpSetupRequest = TotpSetupRequest()) -> TotpSetupResponse:
    """Generates and stores a new pending secret — not yet enabled.
    /auth/2fa/enable activates it once the caller proves they can generate
    a valid code from it. Calling this again before enabling replaces the
    pending secret (e.g. the user re-scans after a failed enable).

    Requires the account password, and a valid current TOTP code too if 2FA is
    already enabled — otherwise a stolen/leaked access token alone could enroll
    the thief's device or silently disable an already-enabled account's 2FA."""
    if not body.password or not verify_password(body.password, user.hashed_password):
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    secret = totp.generate_secret()
    with Session(sync_engine) as session:
        db_user = session.get(User, user.id)
        if db_user is None:
            raise HTTPException(status_code=404, detail="Account not found")
        if db_user.totp_enabled:  # off until the new secret is confirmed
            _require_totp_code(db_user, body.code)
            audit.record(session, "two_factor_changed", user.email, enabled=False)
        db_user.totp_secret_encrypted = encrypt(secret)
        db_user.totp_enabled = False
        db_user.totp_backup_codes = None
        session.commit()
    uri = totp.provisioning_uri(user.email, secret)
    return TotpSetupResponse(secret=secret, otpauth_uri=uri, qr_code_data_uri=totp.qr_code_data_uri(uri))


@router.post("/2fa/enable", response_model=TotpEnableResponse)
def totp_enable(request: Request, body: TotpEnableRequest,
                user: Annotated[User, Depends(get_current_user_row)]) -> TotpEnableResponse:
    with Session(sync_engine) as session:
        db_user = session.get(User, user.id)
        if db_user is None:
            raise HTTPException(status_code=404, detail="Account not found")
        if not db_user.totp_secret_encrypted:
            raise HTTPException(status_code=400, detail="Call POST /auth/2fa/setup first")
        if not totp.verify_code(decrypt(db_user.totp_secret_encrypted), body.code):
            raise HTTPException(status_code=400,
                                detail="Invalid code — check your authenticator app and try again")
        backup_codes = totp.generate_backup_codes()
        db_user.totp_enabled = True
        db_user.totp_backup_codes = [hash_password(c) for c in backup_codes]
        audit.record(session, "two_factor_changed", user.email, enabled=True)
        session.commit()
    # A refresh token issued before enrollment never passed through
    # /auth/login/verify-2fa — revoke every other session now that 2FA is on,
    # so a token stolen pre-enrollment can't ride along as "upgraded" the
    # instant enrollment completes (mirrors change_password's except_jti
    # pattern so the calling session itself can stay logged in).
    except_jti = _current_session_jti(request)
    revoke_all_sessions(user.email, except_jti=except_jti)
    invalidate_sessions_before_now(user.email)
    return TotpEnableResponse(backup_codes=backup_codes)


@router.post("/2fa/disable")
def totp_disable(body: TotpDisableRequest,
                 user: Annotated[User, Depends(_reauth_user)]) -> dict:
    if not verify_password(body.password, user.hashed_password):
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    with Session(sync_engine) as session:
        db_user = session.get(User, user.id)
        if db_user is None:
            raise HTTPException(status_code=404, detail="Account not found")
        if db_user.totp_enabled:
            _require_totp_code(db_user, body.code)
        db_user.totp_enabled = False
        audit.record(session, "two_factor_changed", user.email, enabled=False)
        db_user.totp_secret_encrypted = None
        db_user.totp_backup_codes = None
        session.commit()
    return {"message": "Two-factor authentication disabled"}
