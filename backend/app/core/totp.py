"""
TOTP (RFC 6238) two-factor authentication: enrollment secret generation, QR
provisioning, code verification, and single-use backup codes. Added to close
a compliance-audit finding
— password-only auth guarded an account that can rotate live-trading credentials.
"""
import base64
import hashlib
import hmac
import secrets
import time
from io import BytesIO

import pyotp
import qrcode

from app.core.redis_client import redis_client

ISSUER = "Trading Desk"
_BACKUP_CODE_COUNT = 10
_USED_STEP_PREFIX = "totp_used:"  # secret fingerprint + time step -> already accepted once


def generate_secret() -> str:
    return pyotp.random_base32()


def provisioning_uri(email: str, secret: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name=ISSUER)


def qr_code_data_uri(uri: str) -> str:
    img = qrcode.make(uri)
    buf = BytesIO()
    img.save(buf, format="PNG")
    encoded = base64.b64encode(buf.getvalue()).decode()
    return f"data:image/png;base64,{encoded}"


def verify_code(secret: str, code: str) -> bool:
    """Accepting the previous/current/next step tolerates +/-30s clock drift around the current 30s
    step (90s total acceptance window) — tight enough to not meaningfully
    widen the brute-force window, loose enough for real clock skew.

    Each accepted time step is single-use per secret (RFC 6238 §5.2): a code
    that was intercepted or shoulder-surfed can't be replayed inside the
    window. Keyed on a secret fingerprint rather than the user, so a fresh
    enrollment secret isn't blocked by a step the old secret just used."""
    otp = pyotp.TOTP(secret)
    code = code.strip()
    current = int(time.time()) // otp.interval
    fingerprint = hashlib.sha256(secret.encode()).hexdigest()[:32]
    for step in (current - 1, current, current + 1):
        if hmac.compare_digest(otp.generate_otp(step), code):
            # A step stays acceptable until current+2, so 4 intervals of TTL outlives it.
            return bool(redis_client.set(f"{_USED_STEP_PREFIX}{fingerprint}:{step}", "1",
                                         nx=True, ex=otp.interval * 4))
    return False


def generate_backup_codes(count: int = _BACKUP_CODE_COUNT) -> list[str]:
    """Human-typeable single-use recovery codes, e.g. 'A1B2-C3D4'."""
    codes = []
    for _ in range(count):
        raw = secrets.token_hex(4).upper()  # 8 hex chars
        codes.append(f"{raw[:4]}-{raw[4:]}")
    return codes
