import pytest


def test_encrypt_decrypt_roundtrip(monkeypatch):
    from cryptography.fernet import Fernet

    from app.core import encryption
    from app.core.config import settings
    monkeypatch.setattr(settings, "SETTINGS_ENCRYPTION_KEY", Fernet.generate_key().decode())
    token = encryption.encrypt("sk-ant-12345")
    assert token != "sk-ant-12345"
    assert encryption.decrypt(token) == "sk-ant-12345"


def test_decrypt_garbage_raises(monkeypatch):
    from cryptography.fernet import Fernet

    from app.core import encryption
    from app.core.config import settings
    monkeypatch.setattr(settings, "SETTINGS_ENCRYPTION_KEY", Fernet.generate_key().decode())
    with pytest.raises(ValueError):
        encryption.decrypt("not-a-valid-token")


def test_encrypt_without_key_raises(monkeypatch):
    from app.core import encryption
    from app.core.config import settings
    monkeypatch.setattr(settings, "SETTINGS_ENCRYPTION_KEY", "")
    with pytest.raises(RuntimeError):
        encryption.encrypt("x")
