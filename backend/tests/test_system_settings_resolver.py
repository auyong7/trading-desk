import uuid


def _cleanup(key):
    from sqlalchemy import delete
    from sqlalchemy.orm import Session

    from app.core.database import sync_engine
    from app.models.system_setting import SystemSetting
    with Session(sync_engine) as session:
        session.execute(delete(SystemSetting).where(SystemSetting.key == key))
        session.commit()


def test_falls_back_to_env_when_no_db_row(db_ok):
    from app.core.config import settings
    from app.core.system_settings import get_effective_setting
    key = f"TEST_KEY_{uuid.uuid4().hex[:8]}"
    # settings is a pydantic BaseSettings instance with extra="ignore", so
    # monkeypatch.setattr(..., raising=False) can't create a new attribute
    # (pydantic's __setattr__ rejects undeclared fields regardless of
    # `raising`); object.__setattr__ bypasses pydantic's validation the same
    # way monkeypatch's plain setattr would for a normal object.
    object.__setattr__(settings, key, "env-value")
    assert get_effective_setting(key) == "env-value"


def test_db_row_overrides_env(db_ok):
    from sqlalchemy.orm import Session

    from app.core.config import settings
    from app.core.database import sync_engine
    from app.core.encryption import encrypt
    from app.core.system_settings import get_effective_setting
    from app.models.system_setting import SystemSetting
    key = f"TEST_KEY_{uuid.uuid4().hex[:8]}"
    object.__setattr__(settings, key, "env-value")
    with Session(sync_engine) as session:
        session.add(SystemSetting(key=key, encrypted_value=encrypt("db-value")))
        session.commit()
    try:
        assert get_effective_setting(key) == "db-value"
    finally:
        _cleanup(key)


def test_effective_bool_and_int(db_ok):
    from sqlalchemy.orm import Session

    from app.core.database import sync_engine
    from app.core.encryption import encrypt
    from app.core.system_settings import get_effective_bool, get_effective_int
    from app.models.system_setting import SystemSetting
    bkey, ikey = f"TEST_BOOL_{uuid.uuid4().hex[:8]}", f"TEST_INT_{uuid.uuid4().hex[:8]}"
    with Session(sync_engine) as session:
        session.add(SystemSetting(key=bkey, encrypted_value=encrypt("true")))
        session.add(SystemSetting(key=ikey, encrypted_value=encrypt("42")))
        session.commit()
    try:
        assert get_effective_bool(bkey) is True
        assert get_effective_int(ikey) == 42
    finally:
        _cleanup(bkey)
        _cleanup(ikey)


def test_get_effective_setting_caches_briefly(db_ok):
    """A DB row change within the TTL window isn't picked up until the
    cache is invalidated — proves the cache is actually consulted, not
    just present and unused."""
    from sqlalchemy.orm import Session

    from app.core.database import sync_engine
    from app.core.encryption import encrypt
    from app.core.system_settings import get_effective_setting, invalidate_effective_setting_cache
    from app.models.system_setting import SystemSetting

    key = f"TEST_KEY_{uuid.uuid4().hex[:8]}"
    with Session(sync_engine) as session:
        session.add(SystemSetting(key=key, encrypted_value=encrypt("first")))
        session.commit()
    try:
        assert get_effective_setting(key) == "first"
        with Session(sync_engine) as session:
            row = session.get(SystemSetting, key)
            row.encrypted_value = encrypt("second")
            session.commit()
        assert get_effective_setting(key) == "first"  # still cached
        invalidate_effective_setting_cache(key)
        assert get_effective_setting(key) == "second"
    finally:
        _cleanup(key)


def test_falls_back_to_env_for_a_real_migration_seeded_key(db_ok, db_setting, monkeypatch):
    """The bug fixed in 614f949: AI/broker tests patched settings.
    ANTHROPIC_API_KEY/ALPACA_* directly, which is a no-op because migration
    e7f8a9b0c1d2 always seeds a system_settings row for these six keys —
    get_effective_setting() only falls back to settings.* once that row is
    genuinely absent. The other tests above prove the fallback mechanism
    with a synthetic key that never has a row; this proves it fires for one
    of the real six, restoring whatever was there before so this doesn't
    leave the local ANTHROPIC_API_KEY blank for a live dev process."""
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from app.core.config import settings
    from app.core.database import sync_engine
    from app.core.encryption import decrypt
    from app.core.system_settings import get_effective_setting
    from app.models.system_setting import SystemSetting

    key = "ANTHROPIC_API_KEY"
    with Session(sync_engine) as session:
        existing = session.execute(
            select(SystemSetting).where(SystemSetting.key == key)
        ).scalar_one_or_none()
        previous_value = decrypt(existing.encrypted_value) if existing else None

    monkeypatch.setattr(settings, key, "env-fallback-value")
    db_setting.clear(key)
    try:
        assert get_effective_setting(key) == "env-fallback-value"
    finally:
        if previous_value is not None:
            db_setting.set(key, previous_value)


def test_effective_int_falls_back_to_zero_on_malformed_env(db_ok):
    """No DB row, and the env value itself isn't a valid int (e.g. a
    hand-edited .env) — get_effective_int must return 0, not raise."""
    from app.core.config import settings
    from app.core.system_settings import get_effective_int
    key = f"TEST_INT_{uuid.uuid4().hex[:8]}"
    object.__setattr__(settings, key, "not-a-number")
    assert get_effective_int(key) == 0
