import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api.ai import router as ai_router
from app.api.analytics import router as analytics_router
from app.api.auth import router as auth_router
from app.api.backtest import router as backtest_router
from app.api.data import router as data_router
from app.api.execution import router as execution_router
from app.api.health import router as health_router
from app.api.noob_mode import router as noob_mode_router
from app.api.risk import router as risk_router
from app.api.system_settings import router as system_settings_router
from app.api.ws import router as ws_router
from app.core.auth import hash_password
from app.core.config import settings
from app.core.database import sync_engine
from app.core.proxy_trust import TrustedProxyMiddleware
from app.core.watchlist_priority import restore_priority_symbols_from_db
from app.models.user import User
from execution.broker import broker_enabled

logger = logging.getLogger(__name__)


def _guard_production_registration() -> None:
    """Refuse to boot with open registration in production — a mis-deployed
    instance with REGISTRATION_ENABLED=true is a remotely usable trading
    account for anyone who finds the URL (security audit 2026-07-17 H3)."""
    environment = settings.ENVIRONMENT.strip().lower()
    if environment not in {"development", "test", "production"}:
        raise RuntimeError("ENVIRONMENT must be development, test, or production")
    if environment != "production":
        if len(settings.JWT_SECRET.strip()) < 32:
            logger.warning("JWT_SECRET is shorter than 32 characters; production startup will refuse it. "
                           "Generate one with: python -c \"import secrets; print(secrets.token_urlsafe(48))\"")
        return
    if settings.REGISTRATION_ENABLED:
        raise RuntimeError(
            "Refusing to start: ENVIRONMENT=production with REGISTRATION_ENABLED=true. "
            "Set REGISTRATION_ENABLED=false and provision the administrator with "
            "ADMIN_EMAIL/ADMIN_PASSWORD instead."
        )
    if not settings.TLS_TERMINATED or not settings.PUBLIC_BASE_URL.startswith("https://"):
        raise RuntimeError("Production requires TLS_TERMINATED=true and an https PUBLIC_BASE_URL")
    if not settings.ALLOWED_HOSTS.strip():
        raise RuntimeError("Production requires explicit ALLOWED_HOSTS")
    secret = settings.JWT_SECRET.strip()
    if len(secret) < 32 or secret.lower() in _PLACEHOLDER_JWT_SECRETS:
        raise RuntimeError("Production requires a non-placeholder JWT_SECRET of at least 32 characters")


# Example values shipped in .env.example / the deployment guide. Seeding an
# administrator with one of these would create a publicly known password.
_PLACEHOLDER_ADMIN_PASSWORDS = {"change-this-before-starting", "replace-with-a-strong-password"}
_PLACEHOLDER_JWT_SECRETS = {"change-me", "change-this-secret", "your-secret-key"}


def _seed_admin_user() -> None:
    if not settings.ADMIN_EMAIL:
        if settings.ADMIN_PASSWORD:
            raise RuntimeError("ADMIN_PASSWORD requires ADMIN_EMAIL")
        return
    with Session(sync_engine) as session:
        existing = session.execute(
            select(User).where(User.email == settings.ADMIN_EMAIL)
        ).scalar_one_or_none()
        if existing:
            if existing.is_admin:
                return
            # Don't refuse to boot over this: the app is otherwise healthy and
            # the operator needs it up to fix the mismatch.
            if session.execute(select(User.id).where(User.is_admin.is_(True)).limit(1)).scalar_one_or_none():
                logger.error("ADMIN_EMAIL %s exists but is not the administrator, and a different "
                             "administrator already exists; not changing roles", settings.ADMIN_EMAIL)
            else:
                existing.is_admin = True
                session.commit()
            return
        if not settings.ADMIN_PASSWORD:
            raise RuntimeError("ADMIN_PASSWORD is required to provision ADMIN_EMAIL")
        if settings.ADMIN_PASSWORD in _PLACEHOLDER_ADMIN_PASSWORDS:
            raise RuntimeError("ADMIN_PASSWORD is still the example placeholder; set a real password")
        if len(settings.ADMIN_PASSWORD) < 12:
            raise RuntimeError("ADMIN_PASSWORD must have at least 12 characters")
        if session.execute(select(User.id).where(User.is_admin.is_(True)).limit(1)).scalar_one_or_none():
            raise RuntimeError("An administrator is already provisioned; refusing to create another")
        session.add(User(
            email=settings.ADMIN_EMAIL,
            hashed_password=hash_password(settings.ADMIN_PASSWORD),
            is_admin=True,
        ))
        session.commit()


@asynccontextmanager
async def lifespan(app: FastAPI):
    _guard_production_registration()
    _seed_admin_user()
    restore_priority_symbols_from_db()
    if broker_enabled():
        from execution.broker import AlpacaBroker
        from execution.reconcile import reconcile_open_orders
        from risk.monitor import catch_up_equity_snapshot
        broker = None
        try:
            broker = AlpacaBroker()
        except Exception:
            logger.exception("Startup broker initialization failed")
        if broker is not None:
            try:
                reconcile_open_orders(broker)
            except Exception:
                logger.exception("Startup order reconciliation failed")
            try:
                catch_up_equity_snapshot(broker)
            except Exception:
                logger.exception("Startup equity-snapshot catch-up failed")
    yield


UPLOAD_ROOT = Path(__file__).resolve().parent.parent / "uploads"
(UPLOAD_ROOT / "avatars").mkdir(parents=True, exist_ok=True)

app = FastAPI(title="Trading Desk API", version="3.0.0", lifespan=lifespan)
if settings.ALLOWED_HOSTS.strip():
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=[host.strip() for host in settings.ALLOWED_HOSTS.split(",") if host.strip()],
    )
# Outermost middleware (added last = runs first) so request.client is
# already the real client IP by the time TrustedHostMiddleware, routes, and
# the rate limiter see it. A no-op unless TRUSTED_PROXY_CIDRS is set.
app.add_middleware(TrustedProxyMiddleware)

app.include_router(health_router)
app.include_router(auth_router)
app.include_router(data_router)
app.include_router(ws_router)
app.include_router(ai_router)
app.include_router(backtest_router)
app.include_router(execution_router)
app.include_router(noob_mode_router)
app.include_router(risk_router)
app.include_router(analytics_router)
app.include_router(system_settings_router)

app.mount("/uploads", StaticFiles(directory=str(UPLOAD_ROOT)), name="uploads")


@app.exception_handler(RequestValidationError)
async def _settings_validation_exception_handler(request: Request, exc: RequestValidationError):
    """Pydantic's default 422 echoes the submitted value back in each
    error's "input" field. For /settings/system, that can be a (rejected)
    secret the caller just typed — strip it before it round-trips back in
    the response body. Every other route keeps FastAPI's default handler."""
    if request.url.path.startswith("/settings/system"):
        errors = [{k: v for k, v in err.items() if k != "input"} for err in exc.errors()]
        return JSONResponse(status_code=422, content={"detail": errors})
    return await request_validation_exception_handler(request, exc)


@app.get("/")
def root():
    return {"message": "Trading Desk API", "docs": "/docs", "version": "3.0.0"}
