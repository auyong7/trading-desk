"""
Database-backed operational settings: the six values that used to live only
in .env — ANTHROPIC_API_KEY, AI_RATE_LIMIT_PER_MINUTE, AUTO_EXECUTE_AI_SETUPS,
ALPACA_API_KEY, ALPACA_SECRET_KEY, ALPACA_PAPER — are edited here instead.
These are real trading credentials and the paper/live toggle, so every route
here requires admin privileges (get_current_admin_user), not just any
authenticated caller — see app/core/deps.py.
"""
import logging
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core import audit, totp
from app.core.alerting import send_alert
from app.core.config import settings
from app.core.database import sync_engine
from app.core.deps import get_current_admin_user
from app.core.encryption import decrypt, encrypt
from app.core.rate_limiter import consume_rate_limit
from app.core.system_settings import (
    SETTING_KEYS,
    get_effective_bool,
    get_effective_setting,
    invalidate_effective_setting_cache,
)
from app.models.system_setting import SystemSetting
from app.models.user import User
from app.schemas.system_settings import (
    GoLiveReadiness,
    GoLiveRequest,
    SettingStatus,
    SettingUpdate,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/settings/system", tags=["system-settings"],
                   dependencies=[Depends(get_current_admin_user)])

_SECRET_KEYS = {"ANTHROPIC_API_KEY", "OPENAI_API_KEY", "ALPACA_API_KEY", "ALPACA_SECRET_KEY"}
_AI_JOB_KEYS = {"AI_JOB_AUTO_TRADE_SETUPS_ENABLED", "AI_JOB_WEEKLY_DIGEST_ENABLED"}
_BOOL_KEYS = {"ALPACA_PAPER", "AUTO_EXECUTE_AI_SETUPS", *_AI_JOB_KEYS}
_INT_KEYS = {"AI_RATE_LIMIT_PER_MINUTE"}
_BOOL_STRINGS = {"1", "true", "yes", "on", "0", "false", "no", "off"}
SettingKey = Literal[
    "ANTHROPIC_API_KEY", "AI_RATE_LIMIT_PER_MINUTE", "AUTO_EXECUTE_AI_SETUPS",
    "ALPACA_API_KEY", "ALPACA_SECRET_KEY", "ALPACA_PAPER",
    "AI_PROVIDER", "OPENAI_API_KEY", "AI_MODEL",
    "AI_JOB_AUTO_TRADE_SETUPS_ENABLED", "AI_JOB_WEEKLY_DIGEST_ENABLED",
]

_AI_JOBS: dict[str, tuple[str, str]] = {   # job_name -> (module, function)
    "auto_trade_setups": ("app.tasks.ai_tasks", "auto_trade_setups"),
    "weekly_digest": ("app.tasks.journal_tasks", "weekly_performance_digest"),
}
AiJobName = Literal["auto_trade_setups", "weekly_digest"]


def _validate_anthropic_key(value: str) -> None:
    """Confirm the key actually authenticates with Anthropic before it's
    persisted — an invalid/revoked key saved as-is would otherwise silently
    break every AI feature until someone notices. models.list is a free,
    no-token call, so this costs nothing beyond the round-trip."""
    import anthropic

    from ai.base import ai_error_detail

    try:
        anthropic.Anthropic(api_key=value).models.list(limit=1, timeout=10.0)
    except anthropic.AuthenticationError as exc:
        raise HTTPException(
            status_code=422,
            detail=f"ANTHROPIC_API_KEY is invalid: {ai_error_detail(exc)}",
        ) from exc
    except anthropic.APIError as exc:
        raise HTTPException(
            status_code=422,
            detail=f"Could not validate ANTHROPIC_API_KEY: {ai_error_detail(exc)}",
        ) from exc
    except Exception:
        logger.exception("Unexpected ANTHROPIC_API_KEY validation failure")
        raise HTTPException(
            status_code=422,
            detail="Could not validate ANTHROPIC_API_KEY (unexpected error; see server logs)",
        ) from None


def _validate_openai_key(value: str) -> None:
    """Mirror of _validate_anthropic_key for OpenAI. models.list is a free,
    no-token call (and takes no limit= kwarg, unlike Anthropic's)."""
    import openai

    from ai.base import ai_error_detail

    try:
        openai.OpenAI(api_key=value).models.list(timeout=10.0)
    except openai.AuthenticationError as exc:
        raise HTTPException(
            status_code=422,
            detail=f"OPENAI_API_KEY is invalid: {ai_error_detail(exc)}",
        ) from exc
    except openai.APIError as exc:
        raise HTTPException(
            status_code=422,
            detail=f"Could not validate OPENAI_API_KEY: {ai_error_detail(exc)}",
        ) from exc
    except Exception:
        logger.exception("Unexpected OPENAI_API_KEY validation failure")
        raise HTTPException(
            status_code=422,
            detail="Could not validate OPENAI_API_KEY (unexpected error; see server logs)",
        ) from None


def _validate_ai_provider(value: str) -> None:
    if value.strip().lower() not in ("anthropic", "openai"):
        raise HTTPException(status_code=422, detail="AI_PROVIDER must be 'anthropic' or 'openai'")


def _validate_ai_model(value: str) -> None:
    """AI_MODEL is free text — no hardcoded allowlist to go stale. Instead
    make one 1-token completion against whichever provider + key is
    currently effective (models.list wouldn't prove the specific model works
    for this key/tier). If that provider's key isn't configured yet there's
    nothing to test with — skip the live check (mirrors
    _validate_alpaca_credentials); the model fails loudly on first real use."""
    from ai.base import ai_error_detail

    model = value.strip()
    if not model:
        raise HTTPException(
            status_code=422,
            detail="AI_MODEL must not be empty — use DELETE /settings/system/AI_MODEL to reset it",
        )
    provider = (get_effective_setting("AI_PROVIDER") or "anthropic").strip().lower()
    key_name = "OPENAI_API_KEY" if provider == "openai" else "ANTHROPIC_API_KEY"
    api_key = get_effective_setting(key_name)
    if not api_key:
        return
    try:
        if provider == "openai":
            import openai
            openai.OpenAI(api_key=api_key).chat.completions.create(
                model=model, max_completion_tokens=1,
                messages=[{"role": "user", "content": "ping"}], timeout=10.0,
            )
        else:
            import anthropic
            anthropic.Anthropic(api_key=api_key).messages.create(
                model=model, max_tokens=1,
                messages=[{"role": "user", "content": "ping"}], timeout=10.0,
            )
    except Exception as exc:
        raise HTTPException(
            status_code=422,
            detail=f"AI_MODEL {model!r} failed a test call against {provider}: {ai_error_detail(exc)}",
        ) from exc


def _validate_alpaca_credentials(key: str, value: str) -> None:
    """Confirm the ALPACA_API_KEY/ALPACA_SECRET_KEY pair actually
    authenticates with Alpaca before persisting either half — a bad
    credential saved here breaks the Trade page, Dashboard, and every
    execution/risk endpoint that calls AlpacaBroker until someone notices.
    Alpaca only authenticates the pair together, so this can only test once
    both halves are known: if the other credential hasn't been configured
    yet, there's nothing to pair-test against — skip the live check and
    keep the plain non-empty check only (mirrors _validate_anthropic_key)."""
    other_key = "ALPACA_SECRET_KEY" if key == "ALPACA_API_KEY" else "ALPACA_API_KEY"
    other_value = get_effective_setting(other_key)
    if not other_value:
        return

    api_key = value if key == "ALPACA_API_KEY" else other_value
    secret_key = value if key == "ALPACA_SECRET_KEY" else other_value

    from alpaca.common.exceptions import APIError
    from alpaca.trading.client import TradingClient

    from execution.broker import _TIMEOUT_SECONDS, _TimeoutHTTPAdapter

    client = TradingClient(api_key, secret_key, paper=get_effective_bool("ALPACA_PAPER"))
    adapter = _TimeoutHTTPAdapter(timeout=_TIMEOUT_SECONDS)
    client._session.mount("https://", adapter)
    client._session.mount("http://", adapter)
    try:
        client.get_account()
    except APIError:
        logger.exception("Alpaca rejected %s during validation", key)
        raise HTTPException(
            status_code=422,
            detail=f"{key} is invalid — Alpaca rejected these credentials",
        ) from None
    except Exception:
        logger.exception("Unexpected Alpaca validation failure for %s", key)
        raise HTTPException(
            status_code=422,
            detail=f"Could not validate {key} against Alpaca (unexpected error; see server logs)",
        ) from None


def _sync_model_to_provider(provider: str, updated_by: str) -> None:
    """After a provider switch, replace a saved AI_MODEL that belongs to the
    other provider with the new provider's default. A model the user chose for
    this provider is kept, and no row is created if none was ever chosen (the
    default already applies via ai.base.effective_model)."""
    from ai.base import DEFAULT_MODELS, model_belongs_to

    provider = provider.strip().lower()
    if provider not in DEFAULT_MODELS:
        return
    with Session(sync_engine) as session:
        row = session.get(SystemSetting, "AI_MODEL")
        if row is None:
            return
        current = decrypt(row.encrypted_value).strip()
        if current and model_belongs_to(provider, current):
            return
        row.encrypted_value = encrypt(DEFAULT_MODELS[provider])
        row.updated_by = updated_by
        audit.record(session, "setting_changed", updated_by, key="AI_MODEL", value=DEFAULT_MODELS[provider])
        session.commit()
    invalidate_effective_setting_cache("AI_MODEL")


def _validate_value(key: str, value: str) -> None:
    """Reject values that would silently misconfigure a live-money setting
    (e.g. an ALPACA_PAPER typo failing open to live trading — see
    get_effective_bool, which treats anything not in _BOOL_STRINGS as
    False)."""
    if key in _BOOL_KEYS:
        if value.strip().lower() not in _BOOL_STRINGS:
            raise HTTPException(
                status_code=422,
                detail=f"{key} must be one of: {', '.join(sorted(_BOOL_STRINGS))}",
            )
    elif key in _INT_KEYS:
        try:
            parsed = int(value.strip())
        except ValueError:
            raise HTTPException(status_code=422, detail=f"{key} must be a positive integer")
        if parsed <= 0:
            raise HTTPException(status_code=422, detail=f"{key} must be a positive integer")
    elif key == "AI_PROVIDER":
        _validate_ai_provider(value)
    elif key == "AI_MODEL":
        _validate_ai_model(value)
    elif key in _SECRET_KEYS:
        if not value.strip():
            raise HTTPException(
                status_code=422,
                detail=f"{key} must not be empty — use DELETE /settings/system/{key} to clear it",
            )
        if key == "ANTHROPIC_API_KEY":
            _validate_anthropic_key(value.strip())
        elif key == "OPENAI_API_KEY":
            _validate_openai_key(value.strip())
        elif key in ("ALPACA_API_KEY", "ALPACA_SECRET_KEY"):
            _validate_alpaca_credentials(key, value.strip())


def _mask(value: str) -> str:
    if len(value) <= 4:
        return "••••"
    return "•" * (len(value) - 4) + value[-4:]


def _status(key: str, row: SystemSetting | None, effective: str | None = None) -> SettingStatus:
    if effective is None:
        effective = get_effective_setting(key)
    return SettingStatus(
        key=key,
        configured=bool(effective),
        has_db_row=row is not None,
        value=None if key in _SECRET_KEYS else effective,
        masked_value=_mask(effective) if key in _SECRET_KEYS and effective else None,
        updated_at=row.updated_at.isoformat() if row else None,
        updated_by=row.updated_by if row else None,
    )


@router.get("", response_model=list[SettingStatus])
def list_settings() -> list[SettingStatus]:
    with Session(sync_engine) as session:
        rows = {r.key: r for r in session.execute(select(SystemSetting)).scalars()}
    return [_status(key, rows.get(key)) for key in SETTING_KEYS]


_USE_GO_LIVE = "Switching to live trading needs POST /settings/system/go-live"


@router.get("/go-live", response_model=GoLiveReadiness)
def go_live_readiness() -> dict:
    from execution.go_live import readiness_checks
    with sync_engine.connect() as conn:
        checks = readiness_checks(conn)
    return {"ready": all(c["passed"] for c in checks), "checks": checks}


@router.post("/go-live", response_model=GoLiveReadiness)
def go_live(body: GoLiveRequest,
            admin: Annotated[User, Depends(get_current_admin_user)]) -> dict:
    """The only way to turn live trading on: a fresh authenticator code, a
    typed reason, and every check in execution/go_live.py. The live keys and
    the mode are saved together, so neither is ever active without the other."""
    from app.api.auth import _REAUTH_RATE_LIMIT_PER_MINUTE
    from execution.go_live import live_account_check, readiness_checks

    if not consume_rate_limit(f"reauth:{admin.id}", _REAUTH_RATE_LIMIT_PER_MINUTE):
        raise HTTPException(status_code=429, detail="Too many attempts — retry in a minute")
    if not admin.totp_enabled or not admin.totp_secret_encrypted:
        raise HTTPException(status_code=400, detail="Enable two-factor authentication first")
    if not totp.verify_code(decrypt(admin.totp_secret_encrypted), body.code):
        raise HTTPException(status_code=400, detail="Invalid two-factor code")
    if not get_effective_bool("ALPACA_PAPER"):
        raise HTTPException(status_code=409, detail="Live trading is already on")

    with sync_engine.connect() as conn:
        checks = readiness_checks(conn)
    checks.append(live_account_check(body.api_key, body.secret_key))
    failed = [f"{c['check']} ({c['detail']})" for c in checks if not c["passed"]]
    if failed:
        raise HTTPException(status_code=409, detail="Not ready for live trading: " + "; ".join(failed))

    values = {"ALPACA_API_KEY": body.api_key, "ALPACA_SECRET_KEY": body.secret_key,
              "ALPACA_PAPER": "false"}
    with Session(sync_engine) as session:
        for key, value in values.items():
            session.merge(SystemSetting(key=key, encrypted_value=encrypt(value),
                                        updated_by=admin.email))
        audit.record(session, "live_trading_enabled", admin.email, reason=body.reason)
        session.commit()
    for key in values:
        invalidate_effective_setting_cache(key)
    send_alert(f"LIVE trading switched on by {admin.email}. Reason: {body.reason}", level="critical")
    return {"ready": True, "checks": checks}


def _paper_mode_now() -> bool:
    """The stored mode, not this process's cached copy: another API worker may
    have switched back to paper within the cache's lifetime."""
    invalidate_effective_setting_cache("ALPACA_PAPER")
    return get_effective_bool("ALPACA_PAPER")


@router.put("/{key}", response_model=SettingStatus)
def update_setting(key: SettingKey, body: SettingUpdate,
                   admin: Annotated[User, Depends(get_current_admin_user)]) -> SettingStatus:
    _validate_value(key, body.value)
    if (key == "ALPACA_PAPER" and body.value.strip().lower() in ("0", "false", "no", "off")
            and _paper_mode_now()):
        raise HTTPException(status_code=409, detail=_USE_GO_LIVE)
    with Session(sync_engine) as session:
        row = session.get(SystemSetting, key)
        if row is None:
            row = SystemSetting(key=key)
            session.add(row)
        row.encrypted_value = encrypt(body.value)
        row.updated_by = admin.email
        audit.record(session, "setting_changed", admin.email, key=key,
                     **({} if key in _SECRET_KEYS else {"value": body.value}))
        session.commit()
        session.refresh(row)
        # Derive the status from the row we just wrote instead of calling
        # get_effective_setting() (a second, nested Session on this same
        # engine) — we already have the plaintext value right here.
        effective = decrypt(row.encrypted_value)
    invalidate_effective_setting_cache(key)
    if key == "AI_PROVIDER":
        _sync_model_to_provider(body.value, admin.email)
    return _status(key, row, effective=effective)


@router.get("/ai-jobs/status")
def ai_jobs_status(admin: Annotated[User, Depends(get_current_admin_user)]) -> dict:
    """Which of the 2 scheduled jobs currently have a task active or queued
    on a worker, keyed by job_name -> task_id. Lets the Settings page
    reconstruct its Cancel buttons after a page refresh (the click that
    started a run only lives in that browser tab's in-memory state — this
    asks Celery itself, which is the source of truth and survives a
    refresh, another tab, or a scheduled/beat-triggered run of the same
    job)."""
    from app.worker import celery_app
    task_name_to_job = {f"{module}.{fn}": job for job, (module, fn) in _AI_JOBS.items()}
    running: dict[str, str] = {}
    try:
        inspect = celery_app.control.inspect(timeout=2.0)
        for tasks_by_worker in (inspect.active() or {}, inspect.reserved() or {}):
            for tasks in tasks_by_worker.values():
                for task in tasks:
                    job = task_name_to_job.get(task.get("name"))
                    if job and job not in running:
                        running[job] = task["id"]
    except Exception:
        logger.exception("Failed to inspect Celery workers")
        raise HTTPException(status_code=502, detail="Failed to inspect workers")
    return {"running": running}


@router.post("/ai-jobs/{job_name}/run")
def run_ai_job(job_name: AiJobName, admin: Annotated[User, Depends(get_current_admin_user)]) -> dict:
    """Enqueue one of the 2 scheduled AI jobs immediately, bypassing only its
    on/off toggle (not the ANTHROPIC_API_KEY check) — see the `manual` kwarg
    on each task."""
    module_path, fn_name = _AI_JOBS[job_name]
    task = getattr(__import__(module_path, fromlist=[fn_name]), fn_name)
    try:
        result = task.delay(manual=True, user_email=admin.email)
    except Exception:
        logger.exception("Failed to enqueue %s", job_name)
        raise HTTPException(status_code=502, detail=f"Failed to enqueue {job_name}")
    return {"message": f"{job_name} enqueued", "task_id": result.id}


@router.delete("/ai-jobs/tasks/{task_id}")
def cancel_ai_job(task_id: str, admin: Annotated[User, Depends(get_current_admin_user)]) -> dict:
    """Revoke a task_id returned by POST /ai-jobs/{job_name}/run — terminates
    it if already running, or drops it from the queue if still pending. A
    no-op (not an error) if the task has already finished."""
    from app.worker import celery_app
    try:
        celery_app.control.revoke(task_id, terminate=True)
    except Exception:
        logger.exception("Failed to cancel %s", task_id)
        raise HTTPException(status_code=502, detail=f"Failed to cancel {task_id}")
    return {"message": f"{task_id} cancelled"}


@router.delete("/{key}")
def clear_setting(key: SettingKey, admin: Annotated[User, Depends(get_current_admin_user)]) -> dict:
    if key == "ALPACA_PAPER" and not settings.ALPACA_PAPER and _paper_mode_now():
        raise HTTPException(status_code=409, detail=_USE_GO_LIVE)
    with Session(sync_engine) as session:
        session.execute(delete(SystemSetting).where(SystemSetting.key == key))
        audit.record(session, "setting_cleared", admin.email, key=key)
        session.commit()
    invalidate_effective_setting_cache(key)
    if key == "AI_PROVIDER":
        # the provider falls back to its env default — keep the saved model in step
        _sync_model_to_provider(get_effective_setting("AI_PROVIDER") or "anthropic", admin.email)
    if key in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "AI_PROVIDER"):
        from ai.base import ai_enabled
        if not ai_enabled():
            # Auto-execute's live toggle is a Redis flag independent of this
            # row — without this it would keep reading "Enabled" even though
            # the AI setups it needs can no longer be generated.
            from execution import circuit_breaker
            circuit_breaker.set_auto_execute_ai_setups(False)
    return {"message": "Reverted to environment default"}
