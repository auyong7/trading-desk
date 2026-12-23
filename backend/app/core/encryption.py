"""
Symmetric encryption for values stored in the system_settings table
(backend/app/models/system_setting.py) — API keys and other operational
secrets that used to live only in .env now live in Postgres, so they're
encrypted at rest with a key that stays in .env (SETTINGS_ENCRYPTION_KEY).
"""
from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from app.core.config import settings


def _fernet() -> Fernet:
    if not settings.SETTINGS_ENCRYPTION_KEY:
        raise RuntimeError(
            "SETTINGS_ENCRYPTION_KEY is not configured — generate one with: "
            "python -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\""
        )
    return Fernet(settings.SETTINGS_ENCRYPTION_KEY.encode())


def _readers() -> MultiFernet:
    """The current key, plus the previous one while a rotation is under way."""
    previous = settings.SETTINGS_ENCRYPTION_KEY_PREVIOUS
    return MultiFernet([_fernet(), *([Fernet(previous.encode())] if previous else [])])


def encrypt(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt(token: str) -> str:
    try:
        return _readers().decrypt(token.encode()).decode()
    except InvalidToken as exc:
        raise ValueError("Stored value could not be decrypted — check SETTINGS_ENCRYPTION_KEY") from exc


def uses_current_key(token: str) -> bool:
    try:
        _fernet().decrypt(token.encode())
        return True
    except InvalidToken:
        return False
