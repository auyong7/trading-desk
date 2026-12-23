"""
Execution API: broker account/positions, order submission through the full
risk pipeline (or the simpler sell-to-close path — see execute_sell_signal),
order audit trail, circuit-breaker controls, and the paper validation
checklist. All routes require administrator authorization; production and
live-trading administration also requires 2FA. Broker routes require Alpaca
credentials (503 otherwise).
"""
import logging
from datetime import datetime, timedelta
from datetime import time as dt_time
from typing import Annotated, Any, Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import StringConstraints
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core import audit
from app.core.auth import get_current_user
from app.core.config import settings
from app.core.database import sync_engine
from app.core.deps import get_current_admin_user
from app.schemas.execution import (
    AutoExecuteRequest,
    CloseAllRequest,
    PaperValidationRequest,
    SellRequest,
    SignalRequest,
)
from execution import circuit_breaker
from execution.broker import FINAL_ORDER_STATUSES, AlpacaBroker, broker_enabled
from execution.executor import (
    _schedule_immediate_sync,
    execute_sell_signal,
    execute_signal,
    record_close_orders,
)
from execution.executor import close_position as execute_close_position
from execution.protection import ExitsNotReleased
from execution.validation import paper_validation_checklist

logger = logging.getLogger(__name__)

# Broker credentials, positions, orders, and circuit-breaker state are global
# to this single-broker deployment.  Do not let an ordinary registered user
# inspect or mutate another user's financial account.
router = APIRouter(
    prefix="/execution",
    tags=["execution"],
    dependencies=[Depends(get_current_admin_user)],
)

_MARKET_OPEN = dt_time(9, 30)
_MARKET_CLOSE = dt_time(16, 0)


def _local_market_clock() -> dict:
    """Weekday+hours estimate for when no broker is configured (or its clock
    call fails) — unlike the broker's clock, this doesn't know about market
    holidays or early closes."""
    now_et = datetime.now(ZoneInfo(settings.TZ))
    is_open = now_et.weekday() < 5 and _MARKET_OPEN <= now_et.time() < _MARKET_CLOSE

    def _next_at(t: dt_time) -> datetime:
        candidate = now_et.replace(hour=t.hour, minute=t.minute, second=0, microsecond=0)
        if candidate <= now_et:
            candidate += timedelta(days=1)
            candidate = candidate.replace(hour=t.hour, minute=t.minute, second=0, microsecond=0)
        while candidate.weekday() >= 5:
            candidate += timedelta(days=1)
        return candidate

    next_open = _next_at(_MARKET_OPEN)
    next_close = now_et.replace(hour=_MARKET_CLOSE.hour, minute=_MARKET_CLOSE.minute,
                                second=0, microsecond=0) if is_open else _next_at(_MARKET_CLOSE)
    return {"is_open": is_open, "next_open": next_open.isoformat(),
            "next_close": next_close.isoformat()}


def _get_broker() -> AlpacaBroker:
    if not broker_enabled():
        raise HTTPException(status_code=503,
                            detail="Execution disabled: ALPACA_API_KEY/ALPACA_SECRET_KEY not configured")
    return AlpacaBroker()


def _alpaca_http_error(exc: Exception) -> HTTPException:
    """502 without the broker's response text (which can carry request URLs
    or account identifiers); the full error goes to the server log."""
    logger.warning("Alpaca API error: %s", exc)
    try:
        code = exc.status_code  # type: ignore[attr-defined]
    except Exception:
        code = None
    return HTTPException(status_code=502,
                         detail=f"Alpaca API error (HTTP {code})" if code else "Alpaca API error")


def _call(fn, *args, **kwargs):
    """Map broker/API failures to clean HTTP errors."""
    import requests
    from alpaca.common.exceptions import APIError
    try:
        return fn(*args, **kwargs)
    except APIError as exc:
        raise _alpaca_http_error(exc)
    except requests.RequestException as exc:
        # alpaca-py transports over requests: connection/proxy/timeout failures
        # (keys set but endpoint unreachable) must not escape as raw 500s
        raise HTTPException(status_code=502, detail=f"Broker unreachable: {type(exc).__name__}")


# ─── Request models ──────────────────────────────────────────────────────────


# ─── Broker state ────────────────────────────────────────────────────────────

@router.get("/clock")
def get_clock(_user: Annotated[Optional[str], Depends(get_current_user)] = None):
    """
    Market open/closed state plus the next open/close times — the broker's
    authoritative calendar (accounts for holidays/early closes) when
    configured, a local weekday+hours estimate otherwise.
    GET /execution/clock
    """
    if broker_enabled():
        try:
            clock = AlpacaBroker().get_clock()
            return {
                "is_open": clock["is_open"],
                "next_open": clock["next_open"].isoformat(),
                "next_close": clock["next_close"].isoformat(),
                "source": "broker",
            }
        except Exception as exc:
            logger.warning("Broker clock unavailable, falling back to local calendar: %s", exc)
    return {**_local_market_clock(), "source": "calendar_estimate"}


@router.get("/account")
def get_account(_user: Annotated[Optional[str], Depends(get_current_user)] = None):
    """Broker account snapshot. GET /execution/account"""
    broker = _get_broker()
    return _call(broker.get_account)


@router.get("/positions")
def get_positions(_user: Annotated[Optional[str], Depends(get_current_user)] = None):
    """Live broker positions. GET /execution/positions"""
    broker = _get_broker()
    positions = _call(broker.get_positions)
    return {"count": len(positions), "positions": positions}


@router.delete("/positions/{symbol}")
def close_position(symbol: str,
                   _user: Annotated[Optional[str], Depends(get_current_user)] = None):
    """Close one open position at market. DELETE /execution/positions/AAPL"""
    broker = _get_broker()
    with Session(sync_engine) as session:
        try:
            return _call(execute_close_position, symbol.upper(), session, broker)
        except ExitsNotReleased as exc:
            raise HTTPException(status_code=409, detail=str(exc))


# ─── Orders ──────────────────────────────────────────────────────────────────

@router.get("/orders")
def list_orders(
    status: str | None = Query(default=None),
    strategy: str | None = Query(default=None),
    source: str | None = Query(default=None),
    open: bool = Query(default=False),
    limit: int = Query(default=100, le=500),
    _user: Annotated[Optional[str], Depends(get_current_user)] = None,
):
    """Order audit trail from the orders table. GET /execution/orders?status=filled
    open=true lists orders still working (not in a terminal status) instead —
    the pending buy/sell queue, cancelable via DELETE /orders/{broker_order_id}."""
    filters: list[str] = ["1=1"]
    params: dict[str, Any] = {"limit": limit}
    if status:
        filters.append("status = :status")
        params["status"] = status
    if strategy:
        filters.append("strategy = :strategy")
        params["strategy"] = strategy
    if source:
        filters.append("source = :source")
        params["source"] = source
    if open:
        # Intent rows without a broker_order_id aren't cancelable/keyable yet.
        filters.append("status != ALL(:final_statuses) AND broker_order_id IS NOT NULL")
        params["final_statuses"] = list(FINAL_ORDER_STATUSES)
    sql = text(f"""
        SELECT broker_order_id, symbol, side, qty, filled_qty, order_type,
               order_class, limit_price, stop_loss_price, take_profit_price,
               status, strategy, source, paper, filled_avg_price, submitted_at, updated_at
        FROM orders WHERE {' AND '.join(filters)}
        ORDER BY submitted_at DESC LIMIT :limit
    """)
    cols = ["broker_order_id", "symbol", "side", "qty", "filled_qty", "order_type",
            "order_class", "limit_price", "stop_loss_price", "take_profit_price",
            "status", "strategy", "source", "paper", "filled_avg_price", "submitted_at",
            "updated_at"]
    with sync_engine.connect() as conn:
        rows = conn.execute(sql, params).fetchall()
    return {"count": len(rows), "orders": [
        {k: (float(v) if hasattr(v, "__float__") and not isinstance(v, bool) else
             (v.isoformat() if hasattr(v, "isoformat") else v))
         for k, v in zip(cols, row)}
        for row in rows
    ]}


@router.post("/orders")
def submit_order(req: SignalRequest,
                 idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key", max_length=64)] = None,
                 _user: Annotated[Optional[str], Depends(get_current_user)] = None):
    """
    Submit a trading signal through the full pipeline (risk gate → sizing →
    bracket order). POST /execution/orders
    {"symbol": "AAPL", "entry_price": 210.5, "strategy": "manual"}
    """
    broker = _get_broker()
    with Session(sync_engine) as session:
        result = _call(execute_signal, {**req.model_dump(), "idempotency_key": idempotency_key}, session, broker)
    if result["status"] == "rejected":
        # 422: request understood, refused by the risk gate — body carries the checks
        raise HTTPException(status_code=422, detail=result)
    return result


@router.post("/orders/sell")
def submit_sell_order(req: SellRequest,
                      idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key", max_length=64)] = None,
                      _user: Annotated[Optional[str], Depends(get_current_user)] = None):
    """
    Sell-to-close an existing position — market or limit, not a bracket.
    Bypasses the risk gate/sizing used by POST /orders (see
    execution.executor.execute_sell_signal), which instead checks the held
    qty itself and rejects a sell that exceeds it. POST /execution/orders/sell
    {"symbol": "AAPL", "qty": 5, "order_type": "market"}
    """
    if req.order_type == "limit" and req.limit_price is None:
        raise HTTPException(status_code=422, detail="limit_price is required for limit orders")
    broker = _get_broker()
    with Session(sync_engine) as session:
        result = _call(execute_sell_signal, {**req.model_dump(), "idempotency_key": idempotency_key}, session, broker)
    if result["status"] == "rejected":
        raise HTTPException(status_code=422, detail=result)
    return result


@router.delete("/orders/{broker_order_id}")
def cancel_order(broker_order_id: str,
                 _user: Annotated[Optional[str], Depends(get_current_user)] = None):
    """
    Cancel an open order at the broker and mark the audit row.

    A market order can fill within a second or two, but sync_order_status
    only re-polls every 2 minutes (see worker.py's beat schedule), so the
    local audit row can still say "open" well after the broker considers
    the order done. Alpaca then refuses the cancel with code 42210000
    ("order is already in \"<status>\" state") rather than a generic
    error. That's not a real failure — there's nothing to cancel — so
    instead of surfacing a raw broker error, treat it as a cue to pull the
    order's real status and reconcile the local row.

    An accepted cancel is only a request: the row stays `pending_cancel`,
    which the poll keeps checking, until the broker reports a final status.
    Shares filled in the meantime are then recorded too.
    """
    from alpaca.common.exceptions import APIError
    broker = _get_broker()
    try:
        broker.cancel_order(broker_order_id)
        accepted = True
    except APIError as exc:
        if exc.code != 42210000:
            raise _alpaca_http_error(exc)
        accepted = False

    try:
        summary = _call(broker.get_order, broker_order_id)
    except HTTPException:
        if not accepted:
            raise
        status = "pending_cancel"
        with sync_engine.begin() as conn:
            conn.execute(text("""
                UPDATE orders SET status = 'pending_cancel', updated_at = NOW()
                WHERE broker_order_id = :oid
            """), {"oid": broker_order_id})
    else:
        status = summary["status"]
        if accepted and status not in FINAL_ORDER_STATUSES:
            status = "pending_cancel"
        with sync_engine.begin() as conn:
            conn.execute(text("""
                UPDATE orders
                SET status = :status, filled_qty = :filled_qty,
                    filled_avg_price = :avg_price, updated_at = NOW(),
                    filled_at = COALESCE(:filled_at, filled_at)
                WHERE broker_order_id = :oid
            """), {"status": status, "filled_qty": summary["filled_qty"],
                   "avg_price": summary["filled_avg_price"],
                   "filled_at": summary.get("filled_at"), "oid": broker_order_id})
    if status == "pending_cancel":
        _schedule_immediate_sync(broker_order_id)
    return {"broker_order_id": broker_order_id, "status": status}


# ─── Risk & circuit breaker ──────────────────────────────────────────────────

@router.get("/risk")
def risk_status(_user: Annotated[Optional[str], Depends(get_current_user)] = None):
    """
    Current risk snapshot: halt state, daily P&L, drawdown from peak, limits.
    Works without broker credentials (halt state only) for dashboard use.
    """
    snapshot: dict = {
        "halted": circuit_breaker.is_halted(),
        "limits": {
            "daily_loss_pct": circuit_breaker.DAILY_LOSS_LIMIT_PCT,
            "drawdown_pct": circuit_breaker.DRAWDOWN_LIMIT_PCT,
            "max_position_pct": 10.0,
            "max_sector_pct": 40.0,
            "earnings_blackout_days": 2,
            "min_avg_volume": 500_000,
            "max_spread_pct": 0.5,
            "max_portfolio_beta": 1.5,
            "max_correlation": 0.85,
        },
        "account": None,
        "daily_pnl_pct": None,
        "drawdown_from_peak_pct": None,
    }
    if broker_enabled():
        broker = AlpacaBroker()
        account = _call(broker.get_account)
        snapshot["account"] = account
        if account.get("equity") and account.get("last_equity"):
            snapshot["daily_pnl_pct"] = round(
                (account["equity"] / account["last_equity"] - 1) * 100, 4)
        peak = circuit_breaker.equity_peak(account)
        if peak and account.get("equity"):
            snapshot["drawdown_from_peak_pct"] = round(
                (1 - account["equity"] / peak) * 100, 4)
    return snapshot


@router.post("/halt")
def manual_halt(_user: Annotated[Optional[str], Depends(get_current_user)] = None):
    """Manually halt all automation (dashboard kill switch)."""
    circuit_breaker.halt("manual halt via API", level="warning", actor=_user)
    return {"halted": circuit_breaker.is_halted()}


@router.delete("/halt")
def clear_halt(reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=10, max_length=500)],
               _user: Annotated[Optional[str], Depends(get_current_user)] = None):
    """Clear the circuit breaker and resume automation. DELETE /execution/halt?reason=..."""
    with sync_engine.begin() as conn:
        audit.record(conn, "halt_cleared", _user, reason=reason, halt=circuit_breaker.is_halted())
        circuit_breaker.clear_halt()
    return {"halted": None}


@router.get("/auto-execute")
def get_auto_execute(_user: Annotated[Optional[str], Depends(get_current_user)] = None):
    """
    Current state of opt-in AI-setup auto-execution (execute_ai_setups,
    09:35 ET weekdays), plus whether its other prerequisites are met —
    ai_configured (ANTHROPIC_API_KEY set) and paper_mode must both be true
    for enabling this to actually place any trades.
    """
    from ai.base import ai_enabled
    from app.core.system_settings import get_effective_bool
    return {
        "enabled": circuit_breaker.auto_execute_ai_setups_enabled(),
        "ai_configured": ai_enabled(fresh=False),
        "paper_mode": get_effective_bool("ALPACA_PAPER"),
    }


@router.post("/auto-execute")
def set_auto_execute(req: AutoExecuteRequest,
                     _user: Annotated[Optional[str], Depends(get_current_user)] = None):
    """Toggle opt-in AI-setup auto-execution from the dashboard — the
    runtime equivalent of AUTO_EXECUTE_AI_SETUPS, takes effect immediately
    with no worker restart. Still blocked outside paper mode server-side."""
    if req.enabled:
        with sync_engine.begin() as conn:
            audit.record(conn, "auto_execute_changed", _user, enabled=True)
            circuit_breaker.set_auto_execute_ai_setups(True)
    else:  # turning it off must work even if the log is down
        circuit_breaker.set_auto_execute_ai_setups(False)
        audit.record_safely("auto_execute_changed", _user, enabled=False)
    return {"enabled": req.enabled}


@router.post("/reset-peak")
def reset_equity_peak(_user: Annotated[Optional[str], Depends(get_current_user)] = None):
    """Reset the tracked equity peak after a deposit/withdrawal so drawdown
    is computed from the new baseline."""
    account = _call(_get_broker().get_account)
    with sync_engine.begin() as conn:
        audit.record(conn, "equity_peak_reset", _user,
                     account_id=account.get("account_id"), equity=account.get("equity"))
        circuit_breaker.reset_equity_peak(account)
    return {"peak_reset": True}


@router.post("/close-all")
def close_all(req: CloseAllRequest,
              _user: Annotated[Optional[str], Depends(get_current_user)] = None):
    """Force-close all positions (manual override). Requires {"confirm": true}."""
    if not req.confirm:
        raise HTTPException(status_code=400,
                            detail="Set confirm=true to close all positions")
    # Halt first: no new order can slip in behind the closes, and automation
    # stays paused if the broker call fails and positions are still open.
    circuit_breaker.halt("close-all issued — automation paused pending review",
                         level="warning", actor=_user)
    broker = _get_broker()
    summaries = _call(broker.close_all_positions)
    with Session(sync_engine) as session:
        record_close_orders(session, summaries, broker.paper)
    return {"closed_positions": len(summaries),
            "not_closed": _call(circuit_breaker.unclosed_symbols, broker, summaries),
            "halted": circuit_breaker.is_halted()}


# ─── Paper validation ────────────────────────────────────────────────────────

@router.post("/paper-validation")
def paper_validation(req: PaperValidationRequest,
                     _user: Annotated[Optional[str], Depends(get_current_user)] = None):
    """Run the §8.7 paper-trading checklist on paper vs backtest metrics."""
    return paper_validation_checklist(req.paper_metrics, req.backtest_metrics,
                                      req.paper_days)
