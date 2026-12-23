def test_new_user_has_totp_disabled_by_default(db_ok):
    import uuid

    from sqlalchemy.orm import Session

    from app.core.auth import hash_password
    from app.core.database import sync_engine
    from app.models.user import User

    email = f"totp-default-{uuid.uuid4().hex[:8]}@example.com"
    with Session(sync_engine) as session:
        user = User(email=email, hashed_password=hash_password("secret123"))
        session.add(user)
        session.commit()
        session.refresh(user)
        assert user.totp_enabled is False
        assert user.totp_secret_encrypted is None
        assert user.totp_backup_codes is None


def test_generate_secret_is_valid_base32():
    import base64

    from app.core.totp import generate_secret
    secret = generate_secret()
    assert len(secret) >= 16
    # must decode as base32 without error — this is what pyotp.TOTP() requires
    base64.b32decode(secret)


def test_provisioning_uri_contains_issuer_and_email():
    from app.core.totp import generate_secret, provisioning_uri
    secret = generate_secret()
    uri = provisioning_uri("user@example.com", secret)
    assert uri.startswith("otpauth://totp/")
    assert "Trading%20Desk" in uri or "Trading+Desk" in uri
    assert "user%40example.com" in uri or "user@example.com" in uri


def test_qr_code_data_uri_is_a_png_data_uri():
    from app.core.totp import generate_secret, provisioning_uri, qr_code_data_uri
    secret = generate_secret()
    uri = provisioning_uri("user@example.com", secret)
    data_uri = qr_code_data_uri(uri)
    assert data_uri.startswith("data:image/png;base64,")


def test_verify_code_accepts_current_code_and_rejects_wrong_code(redis_ok):
    import pyotp

    from app.core.totp import generate_secret, verify_code
    secret = generate_secret()
    current = pyotp.TOTP(secret).now()
    assert verify_code(secret, current) is True
    wrong = "000000" if current != "000000" else "111111"
    assert verify_code(secret, wrong) is False


def test_generate_backup_codes_returns_ten_unique_formatted_codes():
    from app.core.totp import generate_backup_codes
    codes = generate_backup_codes()
    assert len(codes) == 10
    assert len(set(codes)) == 10
    for code in codes:
        assert len(code) == 9  # XXXX-XXXX
        assert code[4] == "-"


def test_verify_code_accepts_each_time_step_only_once(redis_ok):
    """RFC 6238 §5.2: an accepted code can't be replayed inside its window."""
    import time

    import pyotp

    from app.core.totp import generate_secret, verify_code
    secret = generate_secret()
    otp = pyotp.TOTP(secret)
    next_step = otp.at(time.time() + 30)
    assert verify_code(secret, next_step) is True
    assert verify_code(secret, next_step) is False
    # a different secret's identical step is independent (fresh enrollment)
    other = generate_secret()
    assert verify_code(other, pyotp.TOTP(other).at(time.time() + 30)) is True
