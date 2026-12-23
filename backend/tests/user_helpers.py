"""Test-user provisioning that bypasses POST /auth/register.

Registration is a one-time bootstrap for the single administrator and refuses
once any account exists, so tests that need extra login-capable accounts
insert ordinary (non-admin) users directly. The uq_users_single_administrator
partial index also forbids a second is_admin row: tests needing admin access
override `get_current_admin_user` instead of promoting a real row.
"""
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.auth import hash_password
from app.core.database import sync_engine
from app.models.user import User


def create_test_user(email: str, password: str = "secret123") -> str:
    with Session(sync_engine) as session:
        if session.execute(select(User.id).where(User.email == email)).scalar_one_or_none() is None:
            session.add(User(email=email, hashed_password=hash_password(password)))
            session.commit()
    return email
