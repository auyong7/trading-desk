"""
Noob mode API: per-user config (amount/risk tier/horizon), enable/disable,
and today's P&L for the noob-mode Celery tasks (Tasks 3-4 in
app/tasks/execution_tasks.py). Admin-only: the tasks trade the one global
broker account, so a non-admin user must not be able to drive it.
"""
import logging
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.execution import _get_broker
from app.core import audit
from app.core.database import sync_engine
from app.core.deps import get_current_admin_user
from app.models.noob_mode import NoobModeConfig
from app.models.user import User
from app.schemas.noob_mode import (
    NoobModeConfigRequest,
)
from execution.broker import AlpacaBroker, broker_enabled

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/noob-mode", tags=["noob-mode"])


# ─── Request models ──────────────────────────────────────────────────────────


# ─── Helpers ─────────────────────────────────────────────────────────────────

def _serialize_config(config: NoobModeConfig) -> dict:
    return {
        "id": config.id,
        "user_id": config.user_id,
        "enabled": config.enabled,
        "amount_usd": float(config.amount_usd),
        "risk_tier": config.risk_tier,
        "horizon": config.horizon,
        "paused_until": config.paused_until,
        "created_at": config.created_at,
        "updated_at": config.updated_at,
    }


def _get_config(session: Session, user_id: int) -> NoobModeConfig | None:
    return session.execute(
        select(NoobModeConfig).where(NoobModeConfig.user_id == user_id)
    ).scalar_one_or_none()


def _has_open_noob_positions() -> bool:
    """True if any noob-mode-tagged order's symbol is still an open broker
    position. Reuses the same open-position check the Celery tasks already
    use (auto_trade_tasks._noob_mode_open_symbols), intersected against live
    broker positions. Gracefully returns False if the broker isn't
    configured or the check fails -- matches upsert_config's buying-power
    check precedent below, since without a broker we cannot know what's
    actually open, and failing closed here would block editing the config
    over a transient broker error."""
    if not broker_enabled():
        return False
    from app.tasks.auto_trade_tasks import _noob_mode_open_symbols
    try:
        held_symbols = {p["symbol"] for p in AlpacaBroker().get_positions()}
    except Exception as exc:
        logger.warning("noob-mode open-position check skipped: %s", exc)
        return False
    with Session(sync_engine) as session:
        noob_symbols = _noob_mode_open_symbols(session)
    return bool(noob_symbols & held_symbols)


# ─── Routes ──────────────────────────────────────────────────────────────────

@router.get("/status")
def get_status(user: Annotated[User, Depends(get_current_admin_user)]):
    """
    Current user's noob-mode config (or defaults/nulls if none exists yet)
    plus whether the two prerequisites the Celery tasks silently require are
    met — ai_configured and paper_mode — mirroring /execution/auto-execute's
    style, plus has_open_positions so the frontend can lock the config form
    (changing horizon mid-hold re-evaluates every open position against the
    NEW rule on the next enforce_noob_mode_exits tick, which can force-exit
    it immediately rather than restart its countdown). Always 200, unlike
    GET /config below.
    """
    from ai.base import ai_enabled
    from app.core.system_settings import get_effective_bool

    with Session(sync_engine) as session:
        config = _get_config(session, user.id)
        if config is not None:
            body = _serialize_config(config)
        else:
            body = {"enabled": False, "amount_usd": None, "risk_tier": None,
                    "horizon": None, "paused_until": None}
    body["ai_configured"] = ai_enabled(fresh=False)
    body["paper_mode"] = get_effective_bool("ALPACA_PAPER")
    body["has_open_positions"] = _has_open_noob_positions()
    return body


@router.get("/config")
def get_config(user: Annotated[User, Depends(get_current_admin_user)]):
    """The current user's NoobModeConfig row, or 404 if none exists yet."""
    with Session(sync_engine) as session:
        config = _get_config(session, user.id)
        if config is None:
            raise HTTPException(status_code=404, detail="No noob-mode config exists yet")
        return _serialize_config(config)


@router.put("/config")
def upsert_config(req: NoobModeConfigRequest,
                  user: Annotated[User, Depends(get_current_admin_user)]):
    """
    Create or update the current user's amount/risk tier/horizon. Does not
    touch `enabled` — see POST/DELETE /enable for that — so editing these
    never accidentally flips the live-trading switch. Refuses while any
    noob-mode position is open (see _has_open_noob_positions) — horizon
    isn't stored per-position, so changing it mid-hold would re-evaluate an
    already-open position against the new rule on the very next exit-check
    tick, which can force-exit it immediately instead of restarting its
    countdown.
    """
    if _has_open_noob_positions():
        raise HTTPException(
            status_code=400,
            detail="Cannot change amount/risk tier/horizon while a noob-mode "
                   "position is open — wait for it to close first.",
        )
    if broker_enabled():
        try:
            buying_power = AlpacaBroker().get_account().get("buying_power")
        except Exception as exc:
            logger.warning("noob-mode config: buying-power check skipped: %s", exc)
            buying_power = None
        if buying_power is not None and req.amount_usd > buying_power:
            raise HTTPException(
                status_code=400,
                detail=f"amount_usd ({req.amount_usd}) exceeds current buying "
                       f"power ({buying_power})",
            )

    with Session(sync_engine) as session:
        config = _get_config(session, user.id)
        if config is None:
            config = NoobModeConfig(user_id=user.id)
            session.add(config)
        config.amount_usd = Decimal(str(req.amount_usd))
        config.risk_tier = req.risk_tier
        config.horizon = req.horizon
        audit.record(session, "easy_mode_configured", user.email, **req.model_dump())
        session.commit()
        session.refresh(config)
        return _serialize_config(config)


@router.post("/enable")
def enable(user: Annotated[User, Depends(get_current_admin_user)]):
    """Turn on noob mode for the current user. Requires an existing config —
    a user must set amount/risk tier/horizon via PUT /config first."""
    with Session(sync_engine) as session:
        config = _get_config(session, user.id)
        if config is None:
            raise HTTPException(
                status_code=400,
                detail="Configure amount/risk tier/horizon before enabling noob mode",
            )
        config.enabled = True
        audit.record(session, "easy_mode_changed", user.email, enabled=True)
        session.commit()
    return {"enabled": True}


@router.delete("/enable")
def disable(user: Annotated[User, Depends(get_current_admin_user)]):
    """Turn off noob mode for the current user. A no-op (not an error) if no
    config exists yet — disabling something unconfigured is harmless."""
    with Session(sync_engine) as session:
        config = _get_config(session, user.id)
        if config is not None:
            config.enabled = False
            audit.record(session, "easy_mode_changed", user.email, enabled=False)
            session.commit()
    return {"enabled": False}


@router.get("/pnl")
def get_pnl(user: Annotated[User, Depends(get_current_admin_user)]):
    """Today's noob-mode-scoped realized/unrealized/total P&L, reusing
    auto_trade_tasks._noob_mode_daily_pnl (Tasks 3-4) rather than
    reimplementing the trade/position query."""
    from app.tasks.auto_trade_tasks import _noob_mode_daily_pnl
    broker = _get_broker()
    with Session(sync_engine) as session:
        return _noob_mode_daily_pnl(session, broker)
