from typing import Annotated

from fastapi import Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.auth import get_current_user
from app.core.config import settings
from app.core.database import sync_engine
from app.models.user import User


def get_current_user_row(
    email: Annotated[str, Depends(get_current_user)],
) -> User:
    """Load the full User row for the authenticated caller. Separate from
    get_current_user (which stays an email string) so the existing routers
    that only need auth-gating don't have to change."""
    with Session(sync_engine) as session:
        user = session.execute(
            select(User).where(User.email == email)
        ).scalar_one_or_none()
    if user is None or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="Account not found or disabled")
    return user


def get_current_admin_user(
    user: Annotated[User, Depends(get_current_user_row)],
) -> User:
    """Gate for platform-wide, security-sensitive settings (System Settings:
    real trading credentials, the paper/live toggle) — any authenticated
    user was previously enough, which stopped being safe once self-serve
    registration could add a second account. Additionally require 2FA
    (compliance audit 2026-09-20 P4-1) when EITHER settings.ENVIRONMENT ==
    "production" OR live trading is enabled (ALPACA_PAPER effectively
    false) — this is the account that can rotate live-trading credentials,
    so it can't stay password-only once real capital could be at stake,
    whether that's because of the deployment environment or because live
    trading was flipped on via the dashboard on a non-production deployment.
    Dev/local with paper trading (the safe default) is unaffected so the
    daily workflow isn't blocked on enrolling 2FA."""
    if not user.is_admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="Admin privileges required")
    from app.core.system_settings import get_effective_bool
    live_trading_enabled = not get_effective_bool("ALPACA_PAPER")
    if (settings.ENVIRONMENT.strip().lower() == "production" or live_trading_enabled) and not user.totp_enabled:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Two-factor authentication is required for admin actions in "
                   "production or when live trading is enabled — enable it in "
                   "Settings first.",
        )
    return user
