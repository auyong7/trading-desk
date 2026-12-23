"""
Opt-in automated trading on paper: buying AI trade setups, and the noob-mode
buys and time-based exits. The tasks keep their app.tasks.execution_tasks.*
names, which the beat schedule and the queue routes use.
"""
import json
import logging
from datetime import date, datetime, time, timedelta, timezone

from ai.prompts import MIN_RISK_REWARD
from app.core.redaction import redact_sensitive_data
from app.tasks.failure_handling import _on_failure
from app.worker import celery_app
from execution.broker import broker_ready

logger = logging.getLogger(__name__)

AI_ENTRY_MAX_DEVIATION = 0.05  # entry must sit within 5% of the last daily close


def _last_daily_close(symbol: str) -> float | None:
    from sqlalchemy import text

    from app.core.database import sync_engine
    with sync_engine.connect() as conn:
        close = conn.execute(text("""
            SELECT close FROM ohlcv
            WHERE symbol = :sym AND timeframe = '1d' AND close IS NOT NULL
            ORDER BY time DESC LIMIT 1
        """), {"sym": symbol}).scalar()
    return float(close) if close is not None else None


def _ai_setup_rejection(symbol: str, setup: dict, entry) -> str | None:
    """Reason an LLM-produced setup must not become an order, else None.

    The levels come straight from the model, so a hallucinated or injected
    setup could otherwise submit a marketable limit far from the market or
    a bracket with an inverted stop (fixed_fractional sizes off abs()).
    LLM security audit 2026-12-03, LLM06."""
    stop_raw, target_raw = setup.get("stop_loss"), setup.get("target_primary")
    if entry is None or stop_raw is None or target_raw is None:
        return "missing entry/stop_loss/target_primary"
    try:
        entry, stop, target = float(entry), float(stop_raw), float(target_raw)
    except (TypeError, ValueError):
        return "non-numeric entry/stop_loss/target_primary"
    if not 0 < stop < entry < target:
        return f"levels out of order (stop={stop}, entry={entry}, target={target})"
    risk_reward = (target - entry) / (entry - stop)
    if round(risk_reward, 2) < MIN_RISK_REWARD:
        return f"risk/reward {risk_reward:.2f} is below {MIN_RISK_REWARD:g}"
    last_close = _last_daily_close(symbol)
    if last_close is None:
        return "no last daily close to check the entry against"
    if abs(entry / last_close - 1) > AI_ENTRY_MAX_DEVIATION:
        return f"entry {entry} is more than {AI_ENTRY_MAX_DEVIATION:.0%} from last close {last_close}"
    return None


@celery_app.task(name="app.tasks.execution_tasks.execute_ai_setups")
def execute_ai_setups():
    """
    OPT-IN auto-execution of Phase 3 AI trade setups (strategy category 4).
    Runs only when auto-execute is enabled (AUTO_EXECUTE_AI_SETUPS=true, or
    toggled on from the Automation page) AND the broker is in paper mode —
    live auto-execution deliberately requires a code change until the §8.7
    paper protocol has been satisfied.
    """
    from execution import circuit_breaker
    if not circuit_breaker.auto_execute_ai_setups_enabled():
        logger.debug("execute_ai_setups skipped: auto-execute is disabled")
        return
    if not broker_ready("execute_ai_setups"):
        return
    from app.core.system_settings import get_effective_bool
    if not get_effective_bool("ALPACA_PAPER"):
        logger.warning("execute_ai_setups skipped: refusing to auto-execute in live mode")
        return

    from sqlalchemy.orm import Session

    from app.core.database import sync_engine
    from app.core.redis_client import redis_client
    from execution.broker import AlpacaBroker
    from execution.executor import execute_signal

    raw = redis_client.get("ai:trade_setups")
    if raw is None:
        logger.info("execute_ai_setups: no cached AI setups")
        return
    try:
        setups = json.loads(raw).get("setups", [])
    except (ValueError, TypeError, json.JSONDecodeError):
        logger.warning("execute_ai_setups: malformed ai:trade_setups payload")
        return

    try:
        broker = AlpacaBroker()
        held_symbols = {p["symbol"] for p in broker.get_positions()}
        submitted = 0
        for item in setups:
            setup = item.get("setup", {})
            if setup.get("direction") != "long":
                continue  # long-only
            if setup.get("confidence") not in ("High", "Medium"):
                continue
            entry = setup.get("entry_high") or setup.get("entry_low")
            if not entry:
                continue
            if item["symbol"] in held_symbols:
                logger.info("AI setup for %s skipped: already holding a position",
                            item["symbol"])
                continue
            setup_id = f"ai:{item['symbol']}:{date.today().isoformat()}"
            if not redis_client.set(f"ai:executed:{setup_id}", "1", nx=True, ex=86400):
                logger.info("AI setup %s already executed today, skipping", setup_id)
                continue
            rejection = _ai_setup_rejection(item["symbol"], setup, entry)
            if rejection:
                logger.warning("AI setup for %s rejected: %s", item["symbol"], rejection)
                continue
            signal = {
                "symbol": item["symbol"],
                "side": "buy",
                "entry_price": float(entry),
                "order_type": "limit",
                "limit_price": float(entry),
                "stop_loss": setup.get("stop_loss"),
                "take_profit": setup.get("target_primary"),
                "strategy": "ai_auto_setup",
                "setup_id": setup_id,
                "source": "automation",
            }
            with Session(sync_engine) as session:
                result = execute_signal(signal, session, broker)
            if result["status"] == "submitted":
                submitted += 1
            else:
                logger.info("AI setup for %s rejected: %s", item["symbol"],
                            [c["name"] for c in (result.get("risk") or {}).get("checks", [])
                             if not c["passed"]])
        logger.info("execute_ai_setups: submitted %d/%d", submitted, len(setups))
    except Exception as exc:
        _on_failure("execute_ai_setups", exc)
        raise


def _noob_mode_open_symbols(session) -> set[str]:
    """Symbols with a noob-mode order on record. There's no separate
    open-position-tracking table (per plan), so this is only "open" once
    intersected by the caller against broker.get_positions() — a symbol here
    with no current broker position just means a past noob-mode order that
    has since been closed out.

    NOTE: platform-wide (strategy='noob_mode'), not scoped per user/config —
    acceptable because the platform is single-user by design today
    (REGISTRATION_ENABLED gate in app/api/auth.py) and NoobModeConfig has a
    UniqueConstraint(user_id), so at most one enabled config realistically
    exists at a time. Revisit before any multi-user noob-mode usage."""
    from sqlalchemy import text
    rows = session.execute(
        text("SELECT DISTINCT symbol FROM orders WHERE strategy = 'noob_mode'")
    ).fetchall()
    return {row[0] for row in rows}


def _noob_mode_daily_pnl(session, broker) -> dict:
    """Today's noob-mode-scoped P&L: realized from `trades` rows closed today
    plus unrealized from currently-open noob-mode broker positions. Backs the
    execute_noob_mode_setups cooldown check below, and is written with a
    clean, task-agnostic signature so Task 5's /noob-mode/pnl endpoint can
    import and reuse it as-is.

    NOTE: platform-wide (strategy='noob_mode'), not scoped per user/config —
    acceptable because the platform is single-user by design today
    (REGISTRATION_ENABLED gate in app/api/auth.py) and NoobModeConfig has a
    UniqueConstraint(user_id), so at most one enabled config realistically
    exists at a time. Revisit before any multi-user noob-mode usage."""
    from sqlalchemy import text
    realized = session.execute(
        text("""
            SELECT COALESCE(SUM(realized_pnl), 0) FROM trades
            WHERE strategy = 'noob_mode' AND exit_date::date = CURRENT_DATE
              AND superseded_at IS NULL
        """)
    ).scalar_one()
    open_symbols = _noob_mode_open_symbols(session)
    unrealized = sum(
        p["unrealized_pl"] for p in broker.get_positions() if p["symbol"] in open_symbols
    )
    realized = float(realized)
    return {"realized_pnl": realized, "unrealized_pnl": unrealized,
            "total_pnl": realized + unrealized}


@celery_app.task(name="app.tasks.execution_tasks.execute_noob_mode_setups")
def execute_noob_mode_setups():
    """
    OPT-IN auto-execution of Phase 3 AI trade setups for noob-mode accounts
    (master plan noob-mode feature, task 3 of 6). Modeled directly on
    execute_ai_setups — same ai:trade_setups cache, same long-only/
    already-held filters, same hardcoded paper-mode safety gate — but each
    enabled NoobModeConfig sizes off its own amount_usd/risk_tier via
    execution/noob_tiers.py instead of the platform-wide 2% default, is
    capped so its total deployed capital never exceeds amount_usd, is capped
    on max concurrent positions per its tier, and self-pauses (paused_until)
    on a daily-loss cooldown breach. Uses a separate Redis dedup namespace
    (noob:executed:...) from execute_ai_setups's (ai:executed:...) so both
    tasks can run without double-counting the same symbol on the same day.
    """
    if not broker_ready("execute_noob_mode_setups"):
        return
    from app.core.system_settings import get_effective_bool
    if not get_effective_bool("ALPACA_PAPER"):
        logger.warning("execute_noob_mode_setups skipped: refusing to auto-execute in live mode")
        return

    from zoneinfo import ZoneInfo

    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from app.core.config import settings
    from app.core.database import sync_engine
    from app.core.redis_client import redis_client
    from app.models.noob_mode import NoobModeConfig
    from app.models.user import User
    from execution.broker import AlpacaBroker
    from execution.executor import DEFAULT_STOP_PCT, execute_signal
    from execution.noob_tiers import fits_under_cap, get_tier
    from execution.sizing import fixed_fractional

    with Session(sync_engine) as session:
        configs = session.execute(
            select(NoobModeConfig).join(User, User.id == NoobModeConfig.user_id).where(
                NoobModeConfig.enabled.is_(True), User.is_admin.is_(True), User.is_active.is_(True))
        ).scalars().all()
    if not configs:
        logger.debug("execute_noob_mode_setups: no enabled noob-mode configs")
        return

    raw = redis_client.get("ai:trade_setups")
    if raw is None:
        logger.info("execute_noob_mode_setups: no cached AI setups")
        return
    try:
        setups = json.loads(raw).get("setups", [])
    except (ValueError, TypeError, json.JSONDecodeError):
        logger.warning("execute_noob_mode_setups: malformed ai:trade_setups payload")
        return

    try:
        broker = AlpacaBroker()
        account = broker.get_account()
        # Fetched once before the config loop (not refreshed per-config) and
        # deployed_notional below is computed platform-wide, not scoped per
        # user/config — acceptable because the platform is single-user by
        # design today (REGISTRATION_ENABLED gate in app/api/auth.py) and
        # NoobModeConfig has a UniqueConstraint(user_id), so at most one
        # enabled config realistically exists at a time. Revisit before any
        # multi-user noob-mode usage.
        positions = broker.get_positions()
        held_symbols = {p["symbol"] for p in positions}

        for config in configs:
            now = datetime.now(timezone.utc)
            if config.paused_until is not None and config.paused_until > now:
                logger.info("noob-mode config %d skipped: cooldown until %s",
                            config.id, config.paused_until)
                continue

            tier = get_tier(config.risk_tier)
            amount_usd = float(config.amount_usd)

            with Session(sync_engine) as session:
                noob_order_symbols = _noob_mode_open_symbols(session)
            open_noob_symbols = noob_order_symbols & held_symbols
            deployed_notional = sum(
                p["market_value"] for p in positions if p["symbol"] in open_noob_symbols)

            if len(open_noob_symbols) >= tier["max_concurrent_positions"]:
                logger.info(
                    "noob-mode config %d skipped: at max concurrent positions (%d)",
                    config.id, tier["max_concurrent_positions"])
                continue

            candidates = []
            for item in setups:
                setup = item.get("setup", {})
                if setup.get("direction") != "long":
                    continue  # long-only
                if setup.get("confidence") not in tier["confidence_filter"]:
                    continue
                entry = setup.get("entry_high") or setup.get("entry_low")
                if not entry:
                    continue
                if item["symbol"] in held_symbols:
                    logger.info("noob-mode setup for %s skipped: already holding a position",
                                item["symbol"])
                    continue
                rejection = _ai_setup_rejection(item["symbol"], setup, entry)
                if rejection:
                    logger.warning("noob-mode setup for %s rejected: %s", item["symbol"], rejection)
                    continue
                candidates.append((item, setup, entry))

            submitted = 0
            for item, setup, entry in candidates:
                if len(open_noob_symbols) >= tier["max_concurrent_positions"]:
                    break
                symbol = item["symbol"]
                entry_price = float(entry)
                stop_loss = setup.get("stop_loss")
                stop_loss_val = (float(stop_loss) if stop_loss
                                 else entry_price * (1 - DEFAULT_STOP_PCT))
                qty = fixed_fractional(
                    min(account["equity"], amount_usd), entry_price, stop_loss_val,
                    risk_per_trade_pct=tier["risk_per_trade_pct"],
                    max_position_pct=tier["max_position_pct"],
                )
                if qty <= 0:
                    continue

                new_order_notional = qty * entry_price
                if not fits_under_cap(deployed_notional, amount_usd, new_order_notional):
                    logger.info(
                        "noob-mode setup for %s skipped: exceeds deployed-capital cap", symbol)
                    continue

                dedup_key = f"noob:executed:{symbol}:{date.today().isoformat()}"
                if not redis_client.set(dedup_key, "1", nx=True, ex=86400):
                    logger.info("noob-mode setup for %s already executed today, skipping", symbol)
                    continue

                signal = {
                    "symbol": symbol,
                    "side": "buy",
                    "entry_price": entry_price,
                    "order_type": "limit",
                    "limit_price": entry_price,
                    "stop_loss": stop_loss_val,
                    "take_profit": setup.get("target_primary"),
                    "qty": qty,
                    "strategy": "noob_mode",
                    "source": "automation",
                }
                with Session(sync_engine) as session:
                    result = execute_signal(signal, session, broker)
                if result["status"] == "submitted":
                    submitted += 1
                    held_symbols.add(symbol)
                    open_noob_symbols.add(symbol)
                    deployed_notional += new_order_notional
                else:
                    logger.info("noob-mode setup for %s rejected: %s", symbol,
                                [c["name"] for c in (result.get("risk") or {}).get("checks", [])
                                 if not c["passed"]])
            logger.info("noob-mode config %d: submitted %d/%d", config.id, submitted,
                        len(candidates))

            with Session(sync_engine) as session:
                pnl = _noob_mode_daily_pnl(session, broker)
                # daily_loss_cooldown_pct is already a negative fraction of
                # amount_usd (see noob_tiers.py's docstring) — no extra sign
                # flip needed before comparing against total_pnl.
                threshold = tier["daily_loss_cooldown_pct"] * amount_usd
                if pnl["total_pnl"] <= threshold:
                    # Must span past the NEXT scheduled run (execute-noob-
                    # mode-setups fires once daily at 9:36 ET) or the pause
                    # has zero observable effect — end of next UTC midnight
                    # is already hours in the past by then. End of the next
                    # calendar day in ET does span it: a breach detected
                    # today pauses tomorrow's 9:36 ET run too, resuming the
                    # day after (final-review fix).
                    now_et = datetime.now(ZoneInfo(settings.TZ))
                    paused_until = datetime.combine(
                        now_et.date() + timedelta(days=1), time(23, 59),
                        tzinfo=ZoneInfo(settings.TZ))
                    fresh = session.get(NoobModeConfig, config.id)
                    if fresh is not None:
                        fresh.paused_until = paused_until
                        session.commit()
                    logger.warning(
                        "noob-mode config %d: daily-loss cooldown breached "
                        "(total_pnl=%.2f <= %.2f) — paused until %s",
                        config.id, pnl["total_pnl"], threshold, paused_until)
    except Exception as exc:
        _on_failure("execute_noob_mode_setups", exc)
        raise


# Day-horizon force-exit lead time before the session's close. The close comes
# from the broker clock, so holidays and early closes (13:00 ET) are honoured;
# NOOB_MODE_DAY_EXIT_TIME (15 minutes before a regular 16:00 close) is only the
# fallback when the clock is unavailable or the market is already closed. The
# task ticks every 15 minutes (see worker.py), so a tick lands inside the window.
NOOB_MODE_DAY_EXIT_LEAD = timedelta(minutes=15)
NOOB_MODE_DAY_EXIT_TIME = time(15, 45)


def _day_exit_deadline(broker, now_et, tz):
    """Time at/after which a same-day day-horizon position must be exited."""
    from datetime import datetime as datetime_type
    try:
        clock = broker.get_clock()
        next_close = clock["next_close"] if clock["is_open"] else None
    except Exception as exc:
        logger.warning("enforce_noob_mode_exits: broker clock unavailable (%s); "
                       "using the regular-session exit time", exc)
        next_close = None
    if isinstance(next_close, datetime_type):
        return next_close.astimezone(tz) - NOOB_MODE_DAY_EXIT_LEAD
    return now_et.replace(hour=NOOB_MODE_DAY_EXIT_TIME.hour,
                          minute=NOOB_MODE_DAY_EXIT_TIME.minute, second=0, microsecond=0)


def _noob_mode_entry_time(symbol: str):
    """Most recent noob-mode BUY order's submitted_at for one symbol — the
    entry time enforce_noob_mode_exits below measures hold duration from.
    Re-entries (multiple noob-mode buys for the same symbol) use the latest
    one. None if no such order exists (shouldn't happen for a symbol drawn
    from _noob_mode_open_symbols, which is itself sourced from these rows)."""
    from sqlalchemy import text

    from app.core.database import sync_engine
    with sync_engine.connect() as conn:
        row = conn.execute(text("""
            SELECT submitted_at FROM orders
            WHERE strategy = 'noob_mode' AND symbol = :symbol AND side = 'buy'
            ORDER BY submitted_at DESC LIMIT 1
        """), {"symbol": symbol}).fetchone()
    return row[0] if row else None


@celery_app.task(name="app.tasks.execution_tasks.enforce_noob_mode_exits")
def enforce_noob_mode_exits():
    """
    Exit side of noob mode (master plan noob-mode feature, task 4 of 6):
    force-closes a noob-mode position once it's been held past its
    NoobModeConfig.horizon's time limit. Nothing else in the platform
    enforces a forward-looking hold time — this is genuinely new.

    Horizon rules (calendar days, matching journal/builder.py's existing
    holding_days convention — there's no trading-day-counting utility
    anywhere in this codebase to reuse instead):
      - "day":   force-exit at/after NOOB_MODE_DAY_EXIT_TIME ET, same
                 calendar day (ET) as entry — or on any later tick if that
                 window was missed (e.g. a worker outage), so a day-horizon
                 position can never go permanently unenforced.
      - "week":  force-exit once (now - entry_submitted_at).days >= 6.
      - "month": force-exit once (now - entry_submitted_at).days >= 21.

    Unlike execute_noob_mode_setups's all-or-nothing outer try/except, each
    symbol's exit attempt below is isolated in its own try/except — a forced
    exit is a safety mechanism, not an opt-in trade, so one broker rejection
    (e.g. a Pattern Day Trader restriction — Alpaca enforces PDT rules in
    paper accounts too) must never block force-exits for other symbols in
    the same run.
    """
    if not broker_ready("enforce_noob_mode_exits"):
        return
    from app.core.system_settings import get_effective_bool
    if not get_effective_bool("ALPACA_PAPER"):
        logger.warning("enforce_noob_mode_exits skipped: refusing to force-exit in live mode")
        return

    from zoneinfo import ZoneInfo

    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from app.core.config import settings
    from app.core.database import sync_engine
    from app.models.noob_mode import NoobModeConfig
    from app.models.user import User
    from execution.broker import AlpacaBroker
    from execution.executor import execute_sell_signal

    with Session(sync_engine) as session:
        configs = session.execute(
            select(NoobModeConfig).join(User, User.id == NoobModeConfig.user_id).where(
                NoobModeConfig.enabled.is_(True), User.is_admin.is_(True), User.is_active.is_(True))
        ).scalars().all()
    if not configs:
        logger.debug("enforce_noob_mode_exits: no enabled noob-mode configs")
        return

    try:
        broker = AlpacaBroker()
        positions = {p["symbol"]: p for p in broker.get_positions()}
        with Session(sync_engine) as session:
            noob_order_symbols = _noob_mode_open_symbols(session)
        # Symbols with a noob-mode order on record AND currently actually
        # held — a symbol with an order row but no current position was
        # already closed out (manually or by an earlier run) and there's
        # nothing left to force-exit.
        open_symbols = noob_order_symbols & set(positions)
        if not open_symbols:
            logger.debug("enforce_noob_mode_exits: no open noob-mode positions")
            return

        tz = ZoneInfo(settings.TZ)
        now_et = datetime.now(tz)
        day_exit_at = _day_exit_deadline(broker, now_et, tz)
        processed: set[str] = set()

        # Platform-wide, not scoped per-user — same single-user simplification
        # execute_noob_mode_setups already makes and documents (see its
        # docstring): orders has no user_id column, and NoobModeConfig has a
        # UniqueConstraint(user_id), so at most one enabled config realistically
        # exists today. Each enabled config's horizon is applied to every open
        # noob-mode symbol; `processed` dedupes so a symbol already handled
        # under one config's horizon isn't re-attempted under another's.
        for config in configs:
            horizon = config.horizon
            for symbol in open_symbols:
                if symbol in processed:
                    continue

                entry_submitted_at = _noob_mode_entry_time(symbol)
                if entry_submitted_at is None:
                    continue

                if horizon == "day":
                    entry_et = entry_submitted_at.astimezone(tz)
                    is_catch_up = entry_et.date() < now_et.date()
                    should_exit = is_catch_up or (
                        entry_et.date() == now_et.date()
                        and now_et >= day_exit_at
                    )
                    if should_exit and is_catch_up:
                        from app.core.alerting import send_alert
                        send_alert(f"Day-horizon exit for {symbol} was missed on "
                                   f"{entry_et.date()}; exiting now", level="warning")
                        logger.warning(
                            "enforce_noob_mode_exits: %s missed its day-horizon "
                            "exit window on %s and is being caught up now (%s "
                            "ET) — check for a worker outage spanning the "
                            "15:50-16:00 ET window on that date",
                            symbol, entry_et.date(), now_et)
                elif horizon == "week":
                    should_exit = (now_et - entry_submitted_at).days >= 6
                elif horizon == "month":
                    should_exit = (now_et - entry_submitted_at).days >= 21
                else:
                    logger.warning("enforce_noob_mode_exits: unknown horizon %r "
                                   "for config %d, skipping %s", horizon, config.id, symbol)
                    continue

                if not should_exit:
                    continue

                processed.add(symbol)
                signal = {"symbol": symbol, "qty": positions[symbol]["qty"],
                         "order_type": "market", "source": "automation",
                         "strategy": "noob_mode"}
                try:
                    with Session(sync_engine) as session:
                        result = execute_sell_signal(signal, session, broker)
                    if result["status"] == "submitted":
                        logger.info("enforce_noob_mode_exits: force-exited %s "
                                    "(%s horizon, %d shares)", symbol, horizon,
                                    signal["qty"])
                    else:
                        logger.warning("enforce_noob_mode_exits: force-exit for %s "
                                       "rejected: %s", symbol, result.get("reason"))
                        from app.core.alerting import send_alert
                        send_alert(f"Forced exit of {symbol} did not go through: "
                                   f"{result.get('reason')}", level="critical")
                except Exception as exc:
                    from app.core.alerting import send_alert
                    send_alert(f"CRITICAL: forced exit of {symbol} failed: "
                               f"{redact_sensitive_data(exc)}", level="critical")
                    continue
    except Exception as exc:
        _on_failure("enforce_noob_mode_exits", exc)
        raise
