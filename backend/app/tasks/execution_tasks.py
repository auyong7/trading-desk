"""
Phase 5 execution tasks: order-state sync, earnings-calendar cache for the
blackout check, the daily circuit reset, and opt-in AI setup auto-execution.

All broker tasks skip cleanly when Alpaca credentials are unset.
"""
import asyncio
import logging
from datetime import datetime, time, timedelta, timezone

from app.core.redaction import redact_sensitive_data
from app.tasks.failure_handling import _on_failure
from app.worker import celery_app
from execution.broker import broker_ready

logger = logging.getLogger(__name__)

# An intent row still 'pending_submission' after this long lost its process
# between the intent commit and the broker call; a broker 404 for its
# client_order_id after the longer window means the order never landed.
PENDING_SUBMISSION_STALE_MINUTES = 2
UNSUBMITTED_GIVE_UP_MINUTES = 15
BRACKET_EXIT_LOOKBACK_DAYS = 100  # legs are GTC; Alpaca cancels GTC orders after 90 days
UNFILLED_ENTRY_CANCEL_LEAD = timedelta(minutes=5)  # before the close; spans two sync_order_status polls
UNPROTECTED_ALERT_KEY = "exec:unprotected_alerted:"
UNPROTECTED_ALERT_TTL = 12 * 3600  # once per symbol per session
SYNC_FAILURES_KEY = "exec:sync_failures"  # order syncs in a row that couldn't do everything
SYNC_ALERT_REPEAT = 30  # syncs, i.e. hourly


def _status_code(exc: Exception) -> int | None:
    return getattr(exc, "status_code", None)


def _reconcile_order(broker, broker_order_id: str, symbol: str, old_status: str, old_filled) -> dict:
    """Fetch one order's current broker status, update its audit row, and
    alert on a fill/partial fill the local row didn't already reflect.
    Shared by the batch poll and the post-submit one-off check below."""
    from sqlalchemy import text

    from app.core.alerting import send_alert
    from app.core.database import sync_engine

    summary = broker.get_order(broker_order_id)
    with sync_engine.begin() as conn:
        conn.execute(text("""
            UPDATE orders
            SET status = :status, filled_qty = :filled_qty,
                filled_avg_price = :avg_price, updated_at = NOW(),
                filled_at = COALESCE(:filled_at, filled_at)
            WHERE broker_order_id = :oid
        """), {"status": summary["status"], "filled_qty": summary["filled_qty"],
               "avg_price": summary["filled_avg_price"],
               "filled_at": summary.get("filled_at"), "oid": broker_order_id})
    if summary["status"] == "filled" and old_status != "filled":
        send_alert(f"Order filled: {symbol} {summary['filled_qty']:g} "
                   f"@ {summary['filled_avg_price']}", level="info")
    elif summary["partial_fill"] and float(old_filled or 0) != summary["filled_qty"]:
        send_alert(f"Partial fill: {symbol} "
                   f"{summary['filled_qty']:g}/{summary['qty']:g}", level="warning")
    return summary


@celery_app.task(name="app.tasks.execution_tasks.sync_order_status")
def sync_order_status():
    """
    Poll the broker for non-final orders in the audit trail, update rows, and
    alert on fills and partial fills (order monitoring, §8.8).
    """
    if not broker_ready("sync_order_status"):
        return
    from execution.broker import AlpacaBroker
    try:
        problems = _sync_orders(AlpacaBroker())
    except Exception as exc:
        _report_sync_problems([f"stopped early: {exc}"])
        raise
    _report_sync_problems(problems)


def _report_sync_problems(problems: list[str]) -> None:
    """Critical alert on the second incomplete sync in a row, then hourly. One
    slow answer fixes itself on the next poll."""
    from app.core.alerting import send_alert
    from app.core.redis_client import redis_client
    try:
        if not problems:
            redis_client.delete(SYNC_FAILURES_KEY)
            return
        failures = redis_client.incr(SYNC_FAILURES_KEY)
        redis_client.expire(SYNC_FAILURES_KEY, 600)
    except Exception:
        logger.warning("Sync failure count unavailable", exc_info=True)
        if not problems:
            return
        failures = 2
    if failures == 2 or failures % SYNC_ALERT_REPEAT == 0:
        send_alert(f"CRITICAL: Order monitoring keeps failing, so fills or missing stops may go "
                   f"unnoticed: {redact_sensitive_data('; '.join(problems))}", level="critical")


def _sync_orders(broker) -> list[str]:
    """One sync_order_status pass. Each step runs even if another failed;
    returns what could not be done. Only the broker's own account is touched:
    it answers 404 for orders of the other one (paper/live switch)."""
    problems: list[str] = []
    clock = broker.get_clock()
    if not clock["is_open"]:
        return problems

    from sqlalchemy import text

    from app.core.database import sync_engine
    from execution.broker import FINAL_ORDER_STATUSES

    # Read before the orders below, so a position seen here has its entry (and
    # therefore its stop) visible by the time coverage is checked.
    try:
        positions = broker.get_positions()
    except Exception as exc:
        logger.warning("Positions unavailable, stop coverage not checked: %s", exc)
        problems.append(f"stop coverage not checked: {exc}")
        positions = []

    # A timeout after the broker accepted an order leaves a durable intent
    # without a broker_order_id, as does a crash between the intent commit and
    # the broker call. Reconcile both by the stable client ID before polling
    # ordinary known orders; never submit them again from this worker.
    # 'pending_submission' rows are only considered once old enough that no
    # live request can still be mid-flight.
    with sync_engine.connect() as conn:
        pending = conn.execute(text(f"""
            SELECT id, client_order_id,
                   submitted_at < NOW() - INTERVAL '{UNSUBMITTED_GIVE_UP_MINUTES} minutes' AS give_up
            FROM orders
            WHERE broker_order_id IS NULL
              AND client_order_id IS NOT NULL AND paper = :paper
              AND (submission_state = 'reconciliation_required'
                   OR (submission_state = 'pending_submission'
                       AND submitted_at < NOW() - INTERVAL '{PENDING_SUBMISSION_STALE_MINUTES} minutes'))
            ORDER BY submitted_at ASC LIMIT 200
        """), {"paper": broker.paper}).fetchall()
    for order_id, client_order_id, give_up in pending:
        try:
            summary = broker.get_order_by_client_id(client_order_id)
        except Exception as exc:
            if give_up and _status_code(exc) == 404:
                # The broker has no such order this long after the attempt, so
                # it never landed. Close the row so it stops being polled.
                with sync_engine.begin() as conn:
                    conn.execute(text("""
                        UPDATE orders
                        SET status = 'rejected', submission_state = 'not_submitted',
                            updated_at = NOW()
                        WHERE id = :id AND broker_order_id IS NULL
                    """), {"id": order_id})
                logger.warning("Order %s never reached the broker; closed as not_submitted", order_id)
            else:
                logger.warning("Ambiguous order %s still unavailable at broker: %s", order_id, exc)
                if _status_code(exc) != 404:
                    problems.append(f"order {order_id} not checked: {exc}")
            continue
        with sync_engine.begin() as conn:
            conn.execute(text("""
                UPDATE orders
                SET broker_order_id = :broker_order_id, client_order_id = :client_order_id,
                    status = :status, submission_state = 'submitted',
                    order_type = :order_type, order_class = NULLIF(:order_class, ''),
                    stop_price = :stop_price,
                    filled_qty = :filled_qty, filled_avg_price = :avg_price,
                    filled_at = COALESCE(:filled_at, filled_at), updated_at = NOW()
                WHERE id = :id AND broker_order_id IS NULL
            """), {"id": order_id, "broker_order_id": summary["broker_order_id"],
                   "client_order_id": summary.get("client_order_id") or client_order_id,
                   "status": summary["status"], "order_type": summary["order_type"],
                   "order_class": summary.get("order_class") or "",
                   "stop_price": summary.get("stop_price"),
                   "filled_qty": summary["filled_qty"],
                   "avg_price": summary.get("filled_avg_price"),
                   "filled_at": summary.get("filled_at")})

    with sync_engine.connect() as conn:
        rows = conn.execute(text("""
            SELECT broker_order_id, symbol, status, filled_qty FROM orders
            WHERE broker_order_id IS NOT NULL AND paper = :paper
              AND (status != ALL(:final_statuses)
                   -- GTC orders resume the next session
                   OR (status = 'done_for_day' AND order_class IN ('bracket', 'oco')))
            ORDER BY submitted_at DESC LIMIT 200
        """), {"final_statuses": list(FINAL_ORDER_STATUSES), "paper": broker.paper}).fetchall()

    for broker_order_id, symbol, old_status, old_filled in rows:
        try:
            _reconcile_order(broker, broker_order_id, symbol, old_status, old_filled)
        except Exception as exc:
            logger.warning("Order sync failed for %s: %s", broker_order_id, exc)
            if _status_code(exc) != 404:  # e.g. the paper account was reset
                problems.append(f"{symbol} order not checked: {exc}")

    try:
        _cancel_unfilled_entries(broker, clock)
    except Exception as exc:
        logger.warning("Unfilled entry cleanup failed: %s", exc)
        problems.append(f"unfilled entries not canceled: {exc}")

    try:
        _protect_partial_entries(broker)
    except Exception as exc:
        logger.warning("Stops for partly filled entries failed: %s", exc)
        problems.append(f"partly filled entries not given a stop: {exc}")

    try:
        _protect_partial_targets(broker)
    except Exception as exc:
        logger.warning("Stops for partly filled targets failed: %s", exc)
        problems.append(f"partly filled targets not given a stop: {exc}")

    # Without every leg a protected position would look like it has no stop.
    try:
        legs = _record_bracket_exits(broker)
        _alert_unprotected_positions(broker, positions, legs)
    except Exception as exc:
        logger.warning("Bracket exit sync or stop coverage check failed: %s", exc)
        problems.append(f"stop coverage not checked: {exc}")

    _journal_new_sells()
    return problems


def _journal_new_sells() -> None:
    """Journal sells recorded by this sync instead of waiting for the nightly
    one, which still catches anything missed here."""
    from app.core.database import sync_engine
    from journal.builder import has_unjournaled_sells, sync_trades

    try:
        with sync_engine.connect() as conn:
            if not has_unjournaled_sells(conn):
                return
        with sync_engine.begin() as conn:
            created = sync_trades(conn)
        logger.info("Journal sync after a sell: %d new trade(s)", created)
    except Exception as exc:
        logger.warning("Journal sync after a sell failed: %s", exc)


def _cancel_unfilled_entries(broker, clock: dict) -> None:
    """Bracket entries are GTC only so that their legs persist. Cancel one that
    hasn't filled shortly before the close, or that is left from an earlier
    session, so it can't fill days after its risk checks ran. Raises at the end
    if any could not be canceled."""
    from zoneinfo import ZoneInfo

    from sqlalchemy import text

    from app.core.alerting import send_alert
    from app.core.config import settings
    from app.core.database import sync_engine
    from app.core.market_calendar import eastern_today, last_completed_trading_day
    from execution.broker import FINAL_ORDER_STATUSES

    near_close = datetime.now(timezone.utc) >= clock["next_close"] - UNFILLED_ENTRY_CANCEL_LEAD
    previous_close = datetime.combine(last_completed_trading_day(eastern_today()), time(16, 0),
                                      tzinfo=ZoneInfo(settings.TZ))
    with sync_engine.connect() as conn:
        entries = conn.execute(text("""
            SELECT broker_order_id, symbol, status, filled_qty FROM orders
            WHERE order_class = 'bracket' AND side = 'buy' AND broker_order_id IS NOT NULL
              AND paper = :paper
              AND (status != ALL(:final_statuses) OR status = 'done_for_day')
              AND (:near_close OR submitted_at < :previous_close)
        """), {"final_statuses": list(FINAL_ORDER_STATUSES), "near_close": near_close,
               "previous_close": previous_close, "paper": broker.paper}).fetchall()
    failed = []
    for broker_order_id, symbol, status, filled_qty in entries:
        try:
            broker.cancel_order(broker_order_id)
            send_alert(f"Canceled unfilled entry order for {symbol} at the end of its session",
                       level="info")
            _reconcile_order(broker, broker_order_id, symbol, status, filled_qty)
        except Exception as exc:
            logger.warning("Could not cancel unfilled entry %s: %s", broker_order_id, exc)
            if _status_code(exc) not in (404, 422):  # 422: it filled or ended meanwhile
                failed.append(f"{symbol} {broker_order_id}: {exc}")
    if failed:
        raise RuntimeError("; ".join(failed))


def _protect_partial_entries(broker) -> None:
    """Bracket legs only start working once the entry has filled completely, so
    an entry that ended partly filled leaves shares without a stop. Place its
    stop and target for those still held and free, once per entry."""
    from sqlalchemy import text
    from sqlalchemy.orm import Session

    from app.core.database import sync_engine
    from execution.executor import _lock_symbol_sells, _outstanding_sell_qty
    from execution.protection import is_live, live_exits, rearm_exits

    with sync_engine.connect() as conn:
        entries = conn.execute(text("""
            SELECT broker_order_id, symbol, filled_qty::float, take_profit_price::float,
                   stop_loss_price::float
            FROM orders
            WHERE order_class = 'bracket' AND side = 'buy' AND paper = :paper
              AND status IN ('canceled', 'expired') AND filled_qty > 0
              AND legs_settled_at IS NULL AND broker_order_id IS NOT NULL
              AND updated_at > NOW() - INTERVAL '1 day'
        """), {"paper": broker.paper}).fetchall()
    for parent_id, symbol, filled, take_profit, stop_loss in entries:
        if any(is_live(leg) for leg in broker.get_order_legs(parent_id)):
            continue  # still being canceled
        with Session(sync_engine) as session:
            _lock_symbol_sells(session, symbol)
            held = next((p["qty"] for p in broker.get_positions() if p["symbol"] == symbol), 0)
            free = (held - _outstanding_sell_qty(session, symbol, broker.paper)
                    - sum(e["qty"] for e in live_exits(session, broker, symbol)))
            if take_profit and stop_loss:
                rearm_exits(session, broker, symbol, [
                    {"qty": filled, "take_profit": take_profit, "stop_loss": stop_loss}], free)
            session.execute(text(
                "UPDATE orders SET legs_settled_at = NOW() WHERE broker_order_id = :oid"
            ), {"oid": parent_id})
            session.commit()


def _protect_partial_targets(broker) -> None:
    """Alpaca cancels a stop as soon as its take-profit starts to fill, which
    leaves the rest of the shares without one (ASST 2026-12-23). Replace such a
    target with a new stop/target pair at the same prices for what is left.
    Raises at the end if any target could not be replaced."""
    from sqlalchemy.orm import Session

    from app.core.database import sync_engine
    from execution.executor import _lock_symbol_sells
    from execution.protection import is_live, is_stop, live_exits, rearm_exits, release_exits

    targets = [(o["broker_order_id"], o["symbol"]) for o in broker.list_open_orders()
               if o["side"] == "sell" and o["order_type"] == "limit"
               and o["order_class"] in ("bracket", "oco") and o["status"] == "partially_filled"]
    failed = []
    for target_id, symbol in targets:
        try:
            with Session(sync_engine) as session:
                _lock_symbol_sells(session, symbol)
                pair = next((e for e in live_exits(session, broker, symbol)
                             if e["order_ids"] == [target_id]), None)
                if pair is None:
                    continue  # filled or canceled meanwhile, or its stop still works
                stop = next((leg["stop_price"] for leg in broker.get_order_legs(pair["parent_id"])
                             if is_stop(leg) and not is_live(leg)), None)
                if stop is None:
                    raise RuntimeError("its canceled stop was not found")
                pair["stop_loss"] = stop
                release_exits(session, broker, symbol, [pair])
                left = pair["qty"]
                try:  # it may have filled further while being canceled
                    left = min(broker.get_order(target_id)["remaining_qty"],
                               next((p["qty"] for p in broker.get_positions()
                                     if p["symbol"] == symbol), 0))
                finally:
                    rearm_exits(session, broker, symbol, [pair], left)
        except Exception as exc:
            logger.warning("Could not replace the partly filled target of %s: %s", symbol, exc)
            failed.append(f"{symbol}: {exc}")
    if failed:
        raise RuntimeError("; ".join(failed))


def _alert_unprotected_positions(broker, positions: list[dict], legs: list[dict]) -> None:
    """Critical alert for any held shares without a working stop at the broker."""
    from app.core.alerting import send_alert
    from app.core.redis_client import redis_client
    from execution.protection import is_live, is_stop

    if not positions:
        return
    # Open market sells count as covered: those shares are already leaving.
    exits = {o["broker_order_id"]: o for o in [*broker.list_open_orders(), *legs]
             if o["side"] == "sell" and is_live(o) and (is_stop(o) or o["order_type"] == "market")}
    def missing_stop(p: dict) -> float:
        return p["qty"] - sum(o["remaining_qty"] for o in exits.values()
                              if o["symbol"] == p["symbol"])

    if any(missing_stop(p) > 1e-6 for p in positions):
        try:  # shares sold since `positions` was read don't need a stop
            held = {p["symbol"]: p["qty"] for p in broker.get_positions()}
            positions = [{**p, "qty": min(p["qty"], held.get(p["symbol"], 0))} for p in positions]
        except Exception as exc:
            logger.warning("Positions not re-read, alerting on the earlier ones: %s", exc)
    for p in positions:
        missing = missing_stop(p)
        if missing > 1e-6 and redis_client.set(
                UNPROTECTED_ALERT_KEY + p["symbol"], "1", nx=True, ex=UNPROTECTED_ALERT_TTL):
            send_alert(f"CRITICAL: {missing:g} of {p['qty']:g} share(s) of {p['symbol']} have no "
                       f"working stop-loss at the broker", level="critical")


def _record_bracket_exits(broker) -> list[dict]:
    """Record filled bracket take-profit/stop-loss legs as their own sell rows.

    The legs are separate broker orders that fill after their parent is
    already final, so the poll above never sees them — without this a stop-out
    was invisible to Recent Orders, the journal's FIFO pairing and the
    wash-sale guard (AAOI 2026-11-25). Parents are rescanned for
    BRACKET_EXIT_LOOKBACK_DAYS so a leg that fills after the last open-market
    poll is still caught; the insert is idempotent per leg. A parent whose legs
    are all final is stamped legs_settled_at and not asked about again.
    Covers the OCO orders of execution/protection.py too. Returns every leg
    seen; raises at the end if any parent's legs could not be read."""
    from sqlalchemy import text

    from app.core.alerting import send_alert
    from app.core.database import sync_engine
    from execution.protection import EXIT_FINAL_STATUSES, EXIT_PARENTS_SQL

    with sync_engine.connect() as conn:
        parents = conn.execute(text(f"""
            SELECT broker_order_id, strategy, source, setup_id, paper FROM orders
            WHERE {EXIT_PARENTS_SQL}
              AND updated_at > NOW() - make_interval(days => :days)
        """), {"days": BRACKET_EXIT_LOOKBACK_DAYS, "paper": broker.paper}).fetchall()

    seen: list[dict] = []
    failed = []
    for parent_id, strategy, source, setup_id, paper in parents:
        try:
            legs = broker.get_order_legs(parent_id)
        except Exception as exc:
            logger.warning("Bracket leg lookup failed for %s: %s", parent_id, exc)
            if _status_code(exc) != 404:
                failed.append(f"legs of {parent_id}: {exc}")
            continue
        seen.extend(legs)
        for leg in legs:
            if not (leg["status"] in EXIT_FINAL_STATUSES and leg["filled_qty"]):
                continue
            with sync_engine.begin() as conn:
                inserted = conn.execute(text("""
                    INSERT INTO orders (broker_order_id, client_order_id, submission_state,
                                        symbol, side, qty, filled_qty, order_type, order_class,
                                        limit_price, stop_price, status, strategy, source,
                                        setup_id, paper, filled_avg_price,
                                        submitted_at, updated_at, filled_at)
                    VALUES (:broker_order_id, :client_order_id, 'submitted',
                            :symbol, :side, :qty, :filled_qty, :order_type,
                            NULLIF(:order_class, ''), :limit_price, :stop_price, :status,
                            :strategy, :source, :setup_id, :paper, :filled_avg_price,
                            :submitted_at, :updated_at, :filled_at)
                    ON CONFLICT (broker_order_id) DO NOTHING
                    RETURNING id
                """), {
                    "broker_order_id": leg["broker_order_id"],
                    "client_order_id": leg.get("client_order_id"),
                    "symbol": leg["symbol"], "side": leg["side"], "qty": leg["qty"],
                    "filled_qty": leg["filled_qty"], "order_type": leg["order_type"],
                    "order_class": leg.get("order_class") or "",
                    "limit_price": leg.get("limit_price"), "stop_price": leg.get("stop_price"),
                    "status": leg["status"], "strategy": strategy, "source": source,
                    "setup_id": setup_id, "paper": paper,
                    "filled_avg_price": leg["filled_avg_price"],
                    "submitted_at": leg["submitted_at"], "updated_at": leg["filled_at"],
                    "filled_at": leg["filled_at"],
                }).fetchone()
            if inserted is not None:
                kind = "stop-loss" if leg["order_type"] in ("stop", "stop_limit") else "take-profit"
                send_alert(f"Bracket {kind} filled: {leg['symbol']} {leg['side']} "
                           f"{leg['filled_qty']:g} @ {leg['filled_avg_price']}", level="info")
        if legs and all(leg["status"] in EXIT_FINAL_STATUSES for leg in legs):
            with sync_engine.begin() as conn:
                conn.execute(text("""
                    UPDATE orders SET legs_settled_at = NOW() WHERE broker_order_id = :oid
                """), {"oid": parent_id})
    if failed:
        raise RuntimeError("; ".join(failed))
    return seen


def _cancel_exits_before_split(broker, held: list[str]) -> None:
    """Alpaca does not adjust bracket/OCO legs for a split, so a pre-split stop
    would trigger at the open. Cancel them and ask for new levels."""
    from sqlalchemy import text
    from sqlalchemy.orm import Session

    from app.core.alerting import send_alert
    from app.core.database import sync_engine
    from app.core.market_calendar import eastern_today
    from execution.protection import live_exits, release_exits

    with sync_engine.connect() as conn:
        symbols = conn.execute(text("""
            SELECT DISTINCT symbol FROM stock_splits
            WHERE symbol = ANY(:held) AND execution_date = :today
        """), {"held": held, "today": eastern_today()}).scalars().all()
    for symbol in symbols:
        try:
            with Session(sync_engine) as session:
                exits = live_exits(session, broker, symbol)
                release_exits(session, broker, symbol, exits)
            if exits:
                send_alert(f"CRITICAL: {symbol} splits today. Its pre-split stop-loss/take-profit "
                           f"orders were canceled; set new ones at the broker.", level="critical")
        except Exception as exc:
            logger.exception("Could not cancel pre-split exits for %s", symbol)
            send_alert(f"CRITICAL: {symbol} splits today and its pre-split stop-loss may still be "
                       f"active. Cancel it at the broker before the open: {exc}", level="critical")


@celery_app.task(name="app.tasks.execution_tasks.sync_single_order")
def sync_single_order(broker_order_id: str):
    """
    One-off status check fired a few seconds after an order is submitted
    (see execution/executor.py's post-submit dispatch). sync_order_status
    only re-polls every 2 minutes, but a liquid market order can fill in
    1-2 seconds — this closes that gap for the order that was just placed
    instead of leaving its audit row stale until the next scheduled poll.
    """
    if not broker_ready("sync_single_order"):
        return
    from sqlalchemy import text

    from app.core.database import sync_engine

    with sync_engine.connect() as conn:
        row = conn.execute(text("""
            SELECT symbol, status, filled_qty FROM orders WHERE broker_order_id = :oid
        """), {"oid": broker_order_id}).fetchone()
    if row is None:
        return
    symbol, old_status, old_filled = row

    from execution.broker import AlpacaBroker
    try:
        _reconcile_order(AlpacaBroker(), broker_order_id, symbol, old_status, old_filled)
    except Exception as exc:
        logger.warning("One-off order sync failed for %s: %s", broker_order_id, exc)


@celery_app.task(name="app.tasks.execution_tasks.refresh_earnings_calendar")
def refresh_earnings_calendar():
    """
    Fetch upcoming earnings dates and cache the Redis hash the RiskGate
    blackout check reads (earnings:calendar → {symbol: report_date}).
    """
    from app.core.redis_client import redis_client
    from execution.risk_gate import EARNINGS_CALENDAR_KEY
    from ingest.edgar import fetch_earnings_calendar

    try:
        events = asyncio.run(fetch_earnings_calendar(days_ahead=30))
    except Exception as exc:
        _on_failure("refresh_earnings_calendar", exc)
        raise

    mapping = {}
    for event in events:
        symbol, report_date = event.get("symbol"), event.get("report_date")
        if symbol and report_date:
            # keep the earliest upcoming date per symbol
            if symbol not in mapping or report_date < mapping[symbol]:
                mapping[symbol] = report_date
    if mapping:
        redis_client.delete(EARNINGS_CALENDAR_KEY)
        redis_client.hset(EARNINGS_CALENDAR_KEY, mapping=mapping)
        redis_client.expire(EARNINGS_CALENDAR_KEY, 3 * 86400)
    logger.info("Earnings calendar cached: %d symbols", len(mapping))


@celery_app.task(name="app.tasks.execution_tasks.daily_circuit_reset")
def daily_circuit_reset():
    """
    Pre-open housekeeping: run the daily-loss/drawdown checks against the
    fresh account snapshot so a halt from stale state doesn't linger, and log
    the day's starting equity.
    """
    if not broker_ready("daily_circuit_reset"):
        return
    from execution import circuit_breaker
    from execution.broker import AlpacaBroker

    try:
        broker = AlpacaBroker()
        account = broker.get_account()
        circuit_breaker.check_drawdown(account, broker=broker)  # refresh peak tracking
        logger.info("Session start: equity=%s halted=%s",
                    account.get("equity"), circuit_breaker.is_halted())
    except Exception as exc:
        _on_failure("daily_circuit_reset", exc)
        raise


@celery_app.task(name="app.tasks.execution_tasks.pre_open_split_refresh")
def pre_open_split_refresh():
    """Refresh stock_splits for traded and currently held symbols before the
    open, so a split executing today is known to the circuit breakers'
    phantom-loss guard from the first risk-monitor cycle (SNDK 2026-11-20)."""
    import asyncio

    from app.core.database import sync_engine
    from ingest.splits import refresh_traded_splits
    held: list[str] = []
    broker = None
    if broker_ready("pre_open_split_refresh"):
        from execution.broker import AlpacaBroker
        try:
            broker = AlpacaBroker()
            held = [p["symbol"] for p in broker.get_positions()]
        except Exception as exc:
            from app.core.alerting import send_alert
            send_alert(f"CRITICAL: positions can't be read before the open, so stops on a stock "
                       f"that splits today are not canceled. Check at the broker: "
                       f"{redact_sensitive_data(exc)}", level="critical")
    try:
        try:
            written = asyncio.run(refresh_traded_splits(sync_engine, extra_symbols=held))
            logger.info("Pre-open split refresh: %d split row(s) upserted", written)
        finally:  # the split may be known from an earlier refresh
            if held:
                _cancel_exits_before_split(broker, held)
        return written
    except Exception as exc:
        _on_failure("pre_open_split_refresh", exc)
        raise
