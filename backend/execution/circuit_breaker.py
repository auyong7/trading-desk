"""
Circuit breakers (master plan §8.4 hard limits): daily loss limit, portfolio
drawdown halt, and a manual override. Halt state lives in Redis so every
worker and API process sees it immediately.
"""
import json
import logging
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from zoneinfo import ZoneInfo

from app.core import audit
from app.core.alerting import send_alert
from app.core.config import settings
from app.core.redis_client import redis_client

logger = logging.getLogger(__name__)

HALT_KEY = "exec:halted"               # stays until a person clears it
SESSION_HALT_KEY = "exec:halted_session"  # daily-loss halt, expires overnight; its own key
                                          # so it can't put an expiry on HALT_KEY's halt
EQUITY_PEAK_KEY = "exec:equity_peak"   # + ":<account_id>"; see equity_peak()
FLATTEN_OPEN_KEY = "exec:flatten_open"   # a flatten was started and the book isn't confirmed
                                         # flat yet; ends overnight, see follow_up_flatten()
FLATTEN_MARKER_KEY = "exec:flattened"    # every position has an accepted close order
AUTO_EXECUTE_KEY = "exec:auto_execute_ai_setups"
FLATTEN_MARKER_TTL = 300  # how long accepted closes get to fill before close-all is sent
                          # again (which cancels and replaces them)

PENDING_FLATTEN_PREFIX = "exec:flatten_pending:"
PENDING_FLATTEN_TTL = 150  # spans one 60s monitor cycle with margin for a delayed/retried
                           # run, short enough that a stale pending marker can't cause a
                           # surprise flatten long after the first breach reading

# Breach identities the 60s risk monitor debounces flattening for (compliance
# audit 2026-09-20 P2-1) — keyed separately so a daily-loss reading and a
# drawdown reading each need their own two consecutive confirmations.
BREACH_DAILY_LOSS = "daily_loss"
BREACH_DRAWDOWN = "drawdown"

DAILY_LOSS_LIMIT_PCT = 3.0    # -3% on the day → halt until next session
DRAWDOWN_LIMIT_PCT = 15.0     # -15% from peak equity → halt


def _seconds_to_next_session_et(now: datetime | None = None) -> int:
    """TTL until 00:05 ET the next day — daily-loss halts expire overnight."""
    now = now or datetime.now(ZoneInfo(settings.TZ))
    next_day = (now + timedelta(days=1)).replace(hour=0, minute=5, second=0, microsecond=0)
    return max(int((next_day - now).total_seconds()), 60)


def _scope(account: dict) -> str:
    """Value the flatten markers carry, so one broker account's reading can't
    confirm or suppress a flatten on another (paper/live switch)."""
    return account.get("account_id") or "1"


def _peak_key(account: dict) -> str:
    account_id = account.get("account_id")
    return f"{EQUITY_PEAK_KEY}:{account_id}" if account_id else EQUITY_PEAK_KEY


def equity_peak(account: dict) -> float | None:
    """The account's tracked equity peak. A peak saved before keys were per
    account moves to the first paper account that asks for it."""
    key = _peak_key(account)
    raw = redis_client.get(key)
    if raw is None and key != EQUITY_PEAK_KEY and account.get("paper"):
        raw = redis_client.get(EQUITY_PEAK_KEY)
        if raw is not None:
            redis_client.set(key, raw)
            redis_client.delete(EQUITY_PEAK_KEY)
    try:
        return float(raw) if raw is not None else None
    except (ValueError, TypeError):
        return None


def halt(reason: str, level: str = "critical", ttl: int | None = None,
         actor: str | None = None) -> None:
    already_halted = redis_client.get(SESSION_HALT_KEY if ttl else HALT_KEY) is not None
    payload = json.dumps({"reason": reason, "at": datetime.now(timezone.utc).isoformat()})
    if ttl:
        redis_client.setex(SESSION_HALT_KEY, ttl, payload)
    else:
        redis_client.set(HALT_KEY, payload)
    send_alert(f"CIRCUIT BREAKER: all automation halted — {reason}", level=level)
    if actor or not already_halted:  # the monitor halts again every minute of a breach
        audit.record_safely("halt", actor, reason=reason, until_cleared=not ttl)


def halt_and_flatten(reason: str, broker=None, level: str = "critical",
                     ttl: int | None = None, breach_key: str | None = None,
                     scope: str = "1") -> None:
    """Halt immediately — always, on the first reading — and, when a broker
    is given, also cancel every open order and close every position
    (trading-audit 2026-09-05): an automated breach with nobody watching
    must not leave existing positions running just because new order
    submission was blocked.

    When `breach_key` is given, flattening itself is debounced: it only
    fires once the SAME breach identity is confirmed on two consecutive
    calls (i.e. two consecutive 60s monitor cycles; a normal reading in
    between starts over, see _reading_normal), so a single stale or
    erroneous equity snapshot can't trigger a full liquidation (compliance
    audit 2026-09-20 P2-1). Halting is immediate either way — it's cheap and
    reversible (it only blocks new order submission) — only the
    hard-to-reverse close-everything step waits for confirmation. Callers
    that don't pass `breach_key` keep the old immediate-flatten behavior.
    `broker=None` preserves the old halt-only behavior for callers that
    can't supply one. `scope` identifies the broker account (see _scope)."""
    pending_key = PENDING_FLATTEN_PREFIX + breach_key if breach_key else None
    if pending_key:
        confirmed = redis_client.get(pending_key) == scope
        redis_client.setex(pending_key, PENDING_FLATTEN_TTL, scope)
        if not confirmed:
            halt(f"{reason} — flatten pending a second consecutive confirming reading",
                 level=level, ttl=ttl)
            return

    halt(reason, level=level, ttl=ttl)
    if broker is None or redis_client.get(FLATTEN_OPEN_KEY) == scope:
        return  # nothing to close with, or follow_up_flatten() is already on it
    try:
        if _is_flat(broker):
            return
    except Exception:
        logger.warning("Positions unreadable before flattening; closing anyway", exc_info=True)
    redis_client.setex(FLATTEN_OPEN_KEY, _seconds_to_next_session_et(), scope)
    _close_book(reason, broker, scope)


def _is_flat(broker) -> bool:
    return not broker.get_positions() and not broker.list_open_orders()


def unclosed_symbols(broker, closed: list[dict]) -> list[str]:
    """Held symbols the broker returned no close order for (it skips those it
    refuses). Alerts when there are any, or when that can't be checked."""
    try:
        held = {p["symbol"] for p in broker.get_positions()}
    except Exception as exc:
        send_alert(f"CRITICAL: close-all was sent, but positions can't be read to confirm it: "
                   f"{exc}. Check at the broker.", level="critical")
        raise
    missed = sorted(held - {c.get("symbol") for c in closed})
    if missed:
        send_alert(f"CRITICAL: the broker did not accept a close for {', '.join(missed)}. "
                   f"Still open.", level="critical")
    return missed


def _close_book(reason: str, broker, scope: str) -> None:
    """One close-all attempt. The marker is set only when every position got a
    close order, so anything less is retried on the next monitor cycle."""
    try:
        closed = broker.close_all_positions()
    except Exception as exc:
        send_alert(
            f"CRITICAL: circuit breaker triggered ({reason}) but flattening "
            f"positions failed: {exc}. Positions may still be open. The risk monitor "
            f"retries every minute while the market is open.",
            level="critical",
        )
        audit.record_safely("flatten", reason=reason, close_orders=0, error=str(exc))
        return
    audit.record_safely("flatten", reason=reason, close_orders=len(closed))
    logger.info("Circuit breaker flatten: %d close order(s) accepted", len(closed))
    try:
        from sqlalchemy.orm import Session

        from app.core.database import sync_engine
        from execution.executor import record_close_orders
        with Session(sync_engine) as session:
            record_close_orders(session, closed, broker.paper, source="automation")
    except Exception:
        logger.exception("Flatten succeeded but its close orders could not be recorded")
    try:
        if not unclosed_symbols(broker, closed):
            redis_client.setex(FLATTEN_MARKER_KEY, FLATTEN_MARKER_TTL, scope)
    except Exception:
        logger.exception("Flatten could not be checked, retrying next cycle")


def follow_up_flatten(account: dict, broker) -> None:
    """Finish a flatten the breakers started: retry until the account holds no
    positions and no open orders, even if equity has recovered meanwhile.
    Called by the risk monitor each cycle, before the breaker checks. Never
    raises: those checks must still run."""
    scope = _scope(account)
    if redis_client.get(FLATTEN_OPEN_KEY) != scope:
        return
    try:
        if _is_flat(broker):
            redis_client.delete(FLATTEN_OPEN_KEY)
            redis_client.delete(FLATTEN_MARKER_KEY)
            send_alert("Circuit breaker flatten complete: no positions or open orders left",
                       level="warning")
            return
    except Exception as exc:
        send_alert(f"CRITICAL: the circuit breaker flatten could not be confirmed: {exc}. "
                   f"Check at the broker.", level="critical")
        return
    if redis_client.get(FLATTEN_MARKER_KEY) != scope:  # else accepted closes are still filling
        _close_book("earlier flatten unfinished", broker, scope)


def is_halted() -> str | None:
    """Return the halt reason if automation is halted, else None."""
    raw = redis_client.get(HALT_KEY) or redis_client.get(SESSION_HALT_KEY)
    if raw is None:
        return None
    try:
        return json.loads(raw)["reason"]
    except (KeyError, ValueError, TypeError, json.JSONDecodeError):
        return str(raw)


def clear_halt() -> None:
    redis_client.delete(HALT_KEY)
    redis_client.delete(SESSION_HALT_KEY)
    redis_client.delete(FLATTEN_OPEN_KEY)
    redis_client.delete(FLATTEN_MARKER_KEY)
    redis_client.delete(PENDING_FLATTEN_PREFIX + BREACH_DAILY_LOSS)
    redis_client.delete(PENDING_FLATTEN_PREFIX + BREACH_DRAWDOWN)
    logger.info("Circuit breaker cleared")


def auto_execute_ai_setups_enabled() -> bool:
    """Runtime toggle for AI-setup auto-execution, settable from the
    dashboard (POST/DELETE /execution/auto-execute) without a worker
    restart. Falls back to the database-backed AUTO_EXECUTE_AI_SETUPS
    default (Settings page) when no dashboard override has been made."""
    raw = redis_client.get(AUTO_EXECUTE_KEY)
    if raw is None:
        from app.core.system_settings import get_effective_bool
        return get_effective_bool("AUTO_EXECUTE_AI_SETUPS")
    return raw in ("1", b"1")


def set_auto_execute_ai_setups(enabled: bool) -> None:
    redis_client.set(AUTO_EXECUTE_KEY, "1" if enabled else "0")


def reset_equity_peak(account: dict) -> None:
    """Manually reset the tracked equity peak — call this after a deposit or
    withdrawal so drawdown is measured from the new baseline. Without this,
    a withdrawal reads as drawdown (can falsely trip the 15% halt) and a
    deposit masks real drawdown afterward (security audit 2026-07-17 M8)."""
    redis_client.delete(_peak_key(account))
    if account.get("paper"):
        redis_client.delete(EQUITY_PEAK_KEY)  # or equity_peak() would bring it back
    logger.info("Equity peak reset")


SPLIT_LOOKBACK_DAYS = 30  # Alpaca paper booked SNDK's 2026-11-20 split on 11-30
SPLIT_ALERT_PREFIX = "exec:split_adjust_alerted:"
SPLIT_UNAVAILABLE_KEY = "exec:split_unavailable_alerted"


def _recent_splits(today) -> dict[str, list[float]]:
    """{symbol: [ratio, ...]} for splits executed in the lookback window."""
    from sqlalchemy import text

    from app.core.database import sync_engine
    with sync_engine.connect() as conn:
        rows = conn.execute(text("""
            SELECT symbol, split_from, split_to FROM stock_splits
            WHERE execution_date <= :today
              AND execution_date > :today - make_interval(days => :days)
        """), {"today": today, "days": SPLIT_LOOKBACK_DAYS}).fetchall()
    splits: dict[str, list[float]] = {}
    for symbol, split_from, split_to in rows:
        splits.setdefault(symbol, []).append(float(split_to) / float(split_from))
    return splits


def split_phantom_loss(broker) -> float:
    """Equity the broker under-reports because it hasn't booked a recent split.

    Until the broker applies a split it keeps the pre-split share count but
    marks it at the post-split price, so an 8:1 split reads as an 87.5% loss
    on that position (SNDK 2026-11-20: -$4k of phantom loss tripped the
    daily-loss breaker and flattened the whole book). Returns the amount to
    add back to equity: market_value x (ratio - 1) for each held symbol with
    a split in the lookback window and no broker SPLIT activity yet.
    Uses raw equity (0.0), with an alert, when the split data or broker can't
    be read: a real loss must still trip the breakers."""
    today = datetime.now(ZoneInfo(settings.TZ)).date()
    try:
        splits = _recent_splits(today)
        if not splits:
            return 0.0
        held = {p["symbol"]: p for p in broker.get_positions() if p["symbol"] in splits}
        if not held:
            return 0.0
        booked = broker.split_activity_symbols(
            today - timedelta(days=SPLIT_LOOKBACK_DAYS))
    except Exception as exc:
        logger.warning("Split adjustment unavailable, using raw equity: %s", exc)
        if redis_client.set(SPLIT_UNAVAILABLE_KEY, "1", nx=True, ex=3600):
            send_alert("Recent stock splits can't be checked, so the circuit breakers use raw "
                       "equity. A split the broker hasn't booked yet would read as a loss.",
                       level="error")
        return 0.0
    phantom = 0.0
    for symbol, position in held.items():
        if symbol in booked:
            continue
        ratio = 1.0
        for r in splits[symbol]:
            ratio *= r
        adjustment = (position.get("market_value") or 0.0) * (ratio - 1)
        phantom += adjustment
        if redis_client.set(f"{SPLIT_ALERT_PREFIX}{symbol}:{today}", "1", nx=True, ex=86400):
            frac = Fraction(ratio).limit_denominator(1000)  # 0.3 → 3:10, not 1:3.33333
            split = f"{frac.numerator}:{frac.denominator}"
            if ratio >= 1:
                effect = f"add back ${adjustment:,.2f} of phantom loss"
            else:
                split += " reverse"
                effect = f"remove ${-adjustment:,.2f} of phantom gain"
            send_alert(f"{symbol}: broker hasn't booked its {split} split — circuit "
                       f"breakers {effect}", level="warning")
    return phantom


def _adjusted_equity(equity: float, broker, split_adjustment: float | None) -> float:
    if split_adjustment is not None:
        return equity + split_adjustment
    return equity + split_phantom_loss(broker) if broker is not None else equity


def _reading_normal(breach_key: str) -> None:
    redis_client.delete(PENDING_FLATTEN_PREFIX + breach_key)


def check_daily_loss(account: dict, broker=None, split_adjustment: float | None = None) -> bool:
    """Halt (until next session) if today's equity is down > 3% vs prior close."""
    equity, last = account.get("equity"), account.get("last_equity")
    if not equity or not last:
        return False
    equity = _adjusted_equity(equity, broker, split_adjustment)
    day_pnl_pct = (equity / last - 1) * 100
    if day_pnl_pct <= -DAILY_LOSS_LIMIT_PCT:
        halt_and_flatten(f"daily loss {day_pnl_pct:.2f}% breached -{DAILY_LOSS_LIMIT_PCT}% limit",
                         broker=broker, ttl=_seconds_to_next_session_et(),
                         breach_key=BREACH_DAILY_LOSS, scope=_scope(account))
        return True
    _reading_normal(BREACH_DAILY_LOSS)
    return False


def check_drawdown(account: dict, broker=None, split_adjustment: float | None = None,
                   pre_trade: bool = False) -> bool:
    """Track peak equity in Redis; halt if drawdown from peak exceeds 15%.
    A pre_trade check halts too, but isn't one of the monitor's readings: it
    neither confirms nor resets a pending flatten."""
    equity = account.get("equity")
    if not equity:
        return False
    equity = _adjusted_equity(equity, broker, split_adjustment)
    peak = equity_peak(account) or 0.0
    if equity > peak:
        redis_client.set(_peak_key(account), str(equity))
    drawdown_pct = (1 - equity / peak) * 100 if peak > 0 else 0.0
    if drawdown_pct >= DRAWDOWN_LIMIT_PCT:
        reason = (f"portfolio drawdown {drawdown_pct:.2f}% from peak breached "
                  f"{DRAWDOWN_LIMIT_PCT}% limit")
        if pre_trade:
            halt(reason)
        else:
            halt_and_flatten(reason, broker=broker,
                             breach_key=BREACH_DRAWDOWN, scope=_scope(account))
        return True
    if not pre_trade:
        _reading_normal(BREACH_DRAWDOWN)
    return False
