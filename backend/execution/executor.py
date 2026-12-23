"""
Execution workflow (master plan §8.5):

    Signal → RiskGate → Position Sizing → Order Construction (bracket)
           → Broker Submission → orders row (audit trail) → Alert

A failed risk check blocks the order and returns the full check list so the
rejection is explainable. Every submitted order is persisted to the `orders`
table, which sync_order_status keeps updated and Phase 8 journals from.

execute_sell_signal() is a separate, simpler pipeline for closing/reducing an
existing position (see its own docstring) — it skips RiskGate and sizing
since an exit doesn't add risk the way an entry does.
"""
import hashlib
import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal

from sqlalchemy import func, or_, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.core.alerting import send_alert
from app.models.order import Order
from execution.broker import FINAL_ORDER_STATUSES, AlpacaBroker
from execution.protection import ExitsNotReleased, live_exits, rearm_exits, release_exits
from execution.risk_gate import RiskGate
from execution.sizing import fixed_fractional

logger = logging.getLogger(__name__)

DEFAULT_STOP_PCT = 0.07     # BacktestConfig defaults, kept consistent with Phase 4
DEFAULT_TARGET_PCT = 0.20
RISK_PER_TRADE_PCT = 0.02
# A market buy whose stated entry price is further than this from the last trade
# was built on a stale quote, so its size, stop and target are wrong too.
MAX_ENTRY_DEVIATION_PCT = 3.0
BUY_LOCK_TIMEOUT_SECONDS = 30

# A liquid market order can fill in 1-2 seconds, but sync_order_status only
# re-polls every 2 minutes — long enough for a stale "open" row to cause the
# cancel-race in app.api.execution.cancel_order. This delay is short enough
# to beat that poll but long enough to give the broker time to actually fill
# the order before the one-off check runs.
POST_SUBMIT_SYNC_DELAY_SECONDS = 3


def _schedule_immediate_sync(broker_order_id: str) -> None:
    """Best-effort: enqueue failures (e.g. Redis down) shouldn't fail an
    order that already submitted and persisted successfully."""
    try:
        from app.tasks.execution_tasks import sync_single_order
        sync_single_order.apply_async(
            args=[broker_order_id], countdown=POST_SUBMIT_SYNC_DELAY_SECONDS)
    except Exception as exc:
        logger.warning("Could not schedule post-submit sync for %s: %s", broker_order_id, exc)


def _entry_score(symbol: str) -> Decimal | None:
    """Composite score at submission time, from the nightly Redis cache."""
    from app.core.redis_client import redis_client
    try:
        raw = redis_client.get(f"score:{symbol}")
        return Decimal(str(round(float(raw), 2))) if raw is not None else None
    except Exception:
        return None


def _idempotency_key(signal: dict) -> str:
    """Return a stable caller key, or expose a generated key in the response."""
    key = signal.get("idempotency_key") or uuid.uuid4().hex
    if len(key) > 64:
        raise ValueError("Idempotency-Key must be at most 64 characters")
    return key


def _replay_if_known(session: Session, key: str) -> dict | None:
    row = session.query(Order).filter(Order.idempotency_key == key).one_or_none()
    if row is None:
        return None
    if row.broker_order_id:
        status = "submitted"
    elif row.submission_state in ("rejected", "not_submitted"):
        status = "rejected"
    else:
        status = "reconciliation_required"
    return {
        "status": status,
        "replayed": True,
        "idempotency_key": key,
        "order": {"id": row.id, "broker_order_id": row.broker_order_id,
                  "client_order_id": row.client_order_id, "status": row.status,
                  "submission_state": row.submission_state},
    }


def _client_order_id(idempotency_key: str) -> str:
    """Stable per key and collision-free: truncating long keys would let two
    distinct keys share a broker client_order_id (and thus one broker order)."""
    return "exec-" + hashlib.sha256(idempotency_key.encode()).hexdigest()[:32]


def _replay_after_key_race(session: Session, key: str) -> dict:
    replay = _replay_if_known(session, key)
    if replay is None:  # the winning row vanished between the conflict and the lookup
        raise RuntimeError(f"Idempotency-Key {key!r} conflicted but no order row was found")
    return replay


def _persist_submission_intent(session: Session, intent: dict, qty: int, paper: bool,
                               idempotency_key: str) -> Order | None:
    """Commit the intent before any broker side effect.

    If the process dies after this commit, the same key is safe to retry and
    startup reconciliation can match the broker order by client_order_id.
    Returns None when a concurrent request with the same key committed first;
    the caller then replays that request's result.
    """
    client_order_id = _client_order_id(idempotency_key)
    row = Order(
        broker_order_id=None, client_order_id=client_order_id,
        idempotency_key=idempotency_key, submission_state="pending_submission",
        symbol=intent["symbol"], side=intent["side"], qty=Decimal(str(qty)),
        filled_qty=Decimal("0"), order_type=intent["order_type"],
        limit_price=(Decimal(str(intent["limit_price"])) if intent.get("limit_price") else None),
        stop_price=None,
        take_profit_price=(Decimal(str(intent["take_profit"])) if intent.get("take_profit") else None),
        stop_loss_price=(Decimal(str(intent["stop_loss"])) if intent.get("stop_loss") else None),
        status="pending_submission", strategy=intent.get("strategy"),
        source=intent.get("source", "manual"), entry_score=_entry_score(intent["symbol"]),
        setup_id=intent.get("setup_id"), paper=paper,
    )
    session.add(row)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        return None
    return row


def _complete_submission(session: Session, row: Order, summary: dict) -> None:
    row.broker_order_id = summary["broker_order_id"]
    row.client_order_id = summary.get("client_order_id") or row.client_order_id
    row.status = summary["status"]
    row.submission_state = "submitted"
    row.order_type = summary.get("order_type") or row.order_type
    row.order_class = summary.get("order_class") or None
    row.stop_price = Decimal(str(summary["stop_price"])) if summary.get("stop_price") else None
    row.filled_qty = Decimal(str(summary["filled_qty"]))
    row.filled_avg_price = (Decimal(str(summary["filled_avg_price"]))
                            if summary.get("filled_avg_price") else None)
    session.commit()


def _is_definite_rejection(exc: Exception) -> bool:
    """A 4xx from the broker means it refused the order (buying power, bad
    params, ...): nothing is working there. Anything else — timeout, 5xx,
    connection loss, a local failure — may have reached the broker."""
    from alpaca.common.exceptions import APIError
    code = exc.status_code if isinstance(exc, APIError) else None
    return code is not None and 400 <= code < 500 and code != 408


def _mark_submission(session: Session, row: Order, state: str, status: str | None = None) -> None:
    """Best-effort state update after a failure. The session may already be in
    a failed state (e.g. the DB dropped mid-commit), so roll back first and
    never let a bookkeeping error mask the original exception; a row left as
    pending_submission is still picked up by the sync task's stale-intent pass."""
    try:
        session.rollback()
        row.submission_state = state
        if status:
            row.status = status
        session.commit()
    except Exception:
        logger.exception("Could not record submission_state=%s for order row %s", state, row.id)
        session.rollback()


def _submit_durably(session: Session, row: Order, symbol: str, idempotency_key: str,
                    submit) -> dict:
    """Run the broker call for an already-persisted intent and settle its state.

    A definite broker rejection closes the row as 'rejected'. Anything else is
    ambiguous (the broker may hold the order) and is left for reconciliation
    by client_order_id with a CRITICAL alert. Always re-raises on failure."""
    try:
        summary = submit()
    except Exception as exc:
        if _is_definite_rejection(exc):
            _mark_submission(session, row, "rejected", status="rejected")
            send_alert(f"Broker rejected {symbol} order (idempotency_key={idempotency_key}): {exc}",
                       level="warning")
        else:
            _mark_submission(session, row, "reconciliation_required")
            send_alert(
                f"CRITICAL: broker submission for {symbol} is ambiguous; "
                f"idempotency_key={idempotency_key}. Reconciliation is required: {exc}",
                level="critical",
            )
        raise
    try:
        _complete_submission(session, row, summary)
    except Exception as exc:
        _mark_submission(session, row, "reconciliation_required")
        send_alert(
            f"CRITICAL: {symbol} order {summary['broker_order_id']} was accepted by the broker "
            f"but the local record failed to save (idempotency_key={idempotency_key}): {exc}",
            level="critical",
        )
        raise
    return summary


class BuyInProgress(Exception):
    """Another buy held the admission lock for too long."""


@contextmanager
def _buy_lock(session: Session) -> Iterator[None]:
    """Admit one buy at a time, from reading the account until the broker has the
    order, so two buys can't both pass on the same buying power or exposure.
    Held on its own connection: the intent commit would end it on `session`."""
    with session.get_bind().engine.begin() as conn:
        conn.execute(text("SELECT set_config('lock_timeout', :t, true)"),
                     {"t": f"{BUY_LOCK_TIMEOUT_SECONDS}s"})
        try:
            conn.execute(text("SELECT pg_advisory_xact_lock(hashtext('buy'))"))
        except OperationalError as exc:
            if getattr(exc.orig, "pgcode", None) == "55P03":  # lock_not_available
                raise BuyInProgress from exc
            raise
        yield


def _lock_symbol_sells(session: Session, symbol: str) -> None:
    """Serialize sell admission per symbol until the session commits/rolls back,
    so two requests cannot both pass the held-qty check against the same shares."""
    session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"sell:{symbol}"})


def _outstanding_sell_qty(session: Session, symbol: str, paper: bool) -> float:
    """Unfilled qty of local sell orders still working (incl. intents not yet
    confirmed by the broker) — shares already spoken for. Protective OCO orders
    don't count: a sell releases those (execution/protection.py)."""
    total = session.query(func.coalesce(func.sum(Order.qty - Order.filled_qty), 0)).filter(
        Order.symbol == symbol, Order.side == "sell", Order.paper.is_(paper),
        Order.status.notin_(FINAL_ORDER_STATUSES),
        or_(Order.order_class.is_(None), Order.order_class != "oco"),
    ).scalar()
    return float(total or 0)


def record_close_orders(session: Session, summaries: list[dict], paper: bool,
                        source: str = "manual", strategy: str = "close") -> None:
    """Persist broker-generated close orders (position close / close-all) so the
    audit trail, journal and wash-sale guard see them. Idempotent per broker order."""
    for s in summaries:
        if session.query(Order.id).filter(Order.broker_order_id == s["broker_order_id"]).first():
            continue
        session.add(Order(
            broker_order_id=s["broker_order_id"], client_order_id=s.get("client_order_id"),
            submission_state="submitted", symbol=s["symbol"], side=s["side"],
            qty=Decimal(str(s["qty"])), filled_qty=Decimal(str(s["filled_qty"])),
            order_type=s["order_type"], order_class=s.get("order_class") or None,
            limit_price=Decimal(str(s["limit_price"])) if s.get("limit_price") else None,
            stop_price=Decimal(str(s["stop_price"])) if s.get("stop_price") else None,
            status=s["status"], strategy=strategy, source=source,
            filled_avg_price=(Decimal(str(s["filled_avg_price"]))
                              if s.get("filled_avg_price") else None),
            paper=paper,
        ))
    session.commit()
    for s in summaries:
        _schedule_immediate_sync(s["broker_order_id"])


def close_position(symbol: str, session: Session, broker: AlpacaBroker) -> dict:
    """Close a whole position at market, canceling its protective legs first
    (they reserve the shares). Raises ExitsNotReleased or the broker's error;
    in both cases protection is put back."""
    _lock_symbol_sells(session, symbol)
    exits = live_exits(session, broker, symbol)
    release_exits(session, broker, symbol, exits)
    try:
        summary = broker.close_position(symbol)
    except Exception as exc:
        if _is_definite_rejection(exc):
            rearm_exits(session, broker, symbol, exits, sum(e["qty"] for e in exits))
        raise
    record_close_orders(session, [summary], broker.paper)
    return summary


def execute_signal(signal: dict, session: Session,
                   broker: AlpacaBroker | None = None) -> dict:
    """
    signal: {symbol, side ("buy"), entry_price, stop_loss?, take_profit?,
             order_type? ("market"|"limit"), limit_price?, qty?, strategy?,
             source? ("manual" default | "automation")}

    entry_price is checked, not trusted: a limit buy is sized and valued at its
    limit price, a market buy at the last trade (rejected when the two are more
    than MAX_ENTRY_DEVIATION_PCT apart).

    When qty is omitted it is sized fixed-fractionally from the stop distance.
    Returns {"status": "rejected", "risk": ...} or
            {"status": "submitted", "order": ..., "risk": ...}.
    """
    broker = broker or AlpacaBroker()
    try:
        with _buy_lock(session):
            return _execute_buy(signal, session, broker)
    except BuyInProgress:
        return {"status": "rejected", "risk": None,
                "reason": "Another buy is still being placed. Try again in a moment."}


def _execute_buy(signal: dict, session: Session, broker: AlpacaBroker) -> dict:
    """execute_signal's pipeline; the caller holds the buy lock."""
    idempotency_key = _idempotency_key(signal)
    if signal.get("idempotency_key"):
        replay = _replay_if_known(session, idempotency_key)
        if replay is not None:
            return replay
    symbol = signal["symbol"].upper()
    side = signal.get("side", "buy")
    if side != "buy":
        return {"status": "rejected",
                "reason": f"side={side!r} is not supported — long-only until "
                          f"shorting mechanics exist", "risk": None}
    order_type = signal.get("order_type", "market")
    limit_price = signal.get("limit_price")
    if order_type == "limit" and not (limit_price and float(limit_price) > 0):
        return {"status": "rejected", "reason": "limit orders require a positive limit_price",
                "risk": None}
    if order_type == "market" and limit_price is not None:
        return {"status": "rejected", "reason": "market orders must not carry a limit_price",
                "risk": None}
    entry_price = float(limit_price or signal["entry_price"])
    price = entry_price  # what a share is assumed to cost
    if order_type == "market":
        try:
            live = broker.get_latest_price(symbol)
        except Exception as exc:
            logger.warning("No live price for %s: %s", symbol, exc)
            return {"status": "rejected", "risk": None,
                    "reason": f"No live price for {symbol} to check the entry price against"}
        if abs(entry_price / live - 1) * 100 > MAX_ENTRY_DEVIATION_PCT:
            return {"status": "rejected", "risk": None,
                    "reason": f"Entry price {entry_price:.2f} is more than "
                              f"{MAX_ENTRY_DEVIATION_PCT:g}% from the last trade ({live:.2f}). "
                              f"Refresh the price and try again."}
        price = max(entry_price, live)
    stop_loss = float(signal.get("stop_loss") or entry_price * (1 - DEFAULT_STOP_PCT))
    take_profit = float(signal.get("take_profit") or entry_price * (1 + DEFAULT_TARGET_PCT))

    account = broker.get_account()
    # Before positions: an order filling in between is then counted twice, not missed.
    open_orders = broker.list_open_orders()
    positions = broker.get_positions()

    qty = signal.get("qty")
    if not qty:
        qty = fixed_fractional(account["equity"], price, stop_loss,
                               risk_per_trade_pct=RISK_PER_TRADE_PCT)
    qty = int(qty)
    if qty <= 0:
        return {"status": "rejected", "reason": "position size computed as 0 shares",
                "risk": None}

    intent = {
        "symbol": symbol,
        "side": side,
        "order_type": order_type,
        "notional": qty * price,
        "entry_price": entry_price,
        "stop_loss": stop_loss,
        "take_profit": take_profit,
        "strategy": signal.get("strategy"),
        "setup_id": signal.get("setup_id"),
        "source": signal.get("source", "manual"),
        "limit_price": signal.get("limit_price"),
    }

    risk = RiskGate().check_all(intent, account, positions, broker=broker,
                                 open_orders=open_orders)
    if not risk["passed"]:
        failed = [c["name"] for c in risk["checks"] if not c["passed"]]
        send_alert(f"Order rejected for {symbol}: failed {', '.join(failed)}",
                   level="warning")
        return {"status": "rejected", "risk": risk, "intent": intent}

    row = _persist_submission_intent(session, intent, qty, broker.paper, idempotency_key)
    if row is None:
        return _replay_after_key_race(session, idempotency_key)
    summary = _submit_durably(
        session, row, symbol, idempotency_key,
        lambda: broker.submit_bracket(
            symbol=symbol, qty=qty, side=intent["side"],
            take_profit=take_profit, stop_loss=stop_loss,
            limit_price=signal.get("limit_price"), client_order_id=row.client_order_id,
        ))
    _schedule_immediate_sync(summary["broker_order_id"])
    send_alert(
        f"New trade entered: {intent['side'].upper()} {qty} {symbol} "
        f"@ ~{entry_price:.2f} (stop {stop_loss:.2f} / target {take_profit:.2f}, "
        f"{'paper' if broker.paper else 'LIVE'})",
        level="info",
    )
    return {"status": "submitted", "order": {**summary, "id": row.id}, "risk": risk,
            "intent": intent, "idempotency_key": idempotency_key}


def execute_sell_signal(signal: dict, session: Session,
                        broker: AlpacaBroker | None = None) -> dict:
    """
    signal: {symbol, qty, order_type? ("market"|"limit"), limit_price?,
             source? ("manual" default | "automation")}

    Sell-to-close: reduces or exits an existing long position. Unlike
    execute_signal, this skips RiskGate and fixed-fractional sizing
    entirely — an exit reduces risk exposure rather than adding it, the
    same reasoning app/api/execution.py's close_position endpoint already
    follows with no pre-checks of its own. Always a plain (non-bracket)
    order — no stop-loss/take-profit legs, since those belong to the entry.

    The platform is long-only (see SignalRequest.side), so this checks the
    held qty itself and rejects a sell that exceeds it — the broker is NOT
    a safety net here: Alpaca's paper accounts are margin-enabled and will
    open a short rather than reject an oversell.

    Shares covered by a live stop-loss/take-profit are released before a
    market sell and any remainder is protected again. A limit sell of them is
    rejected: it might never fill, and would leave the shares without a stop.

    Returns {"status": "submitted", "order": ...} or {"status": "rejected",
    "reason": ...} if the position doesn't cover the requested qty. Raises
    if the broker call itself fails once submitted.
    """
    broker = broker or AlpacaBroker()
    idempotency_key = _idempotency_key(signal)
    if signal.get("idempotency_key"):
        replay = _replay_if_known(session, idempotency_key)
        if replay is not None:
            return replay
    symbol = signal["symbol"].upper()
    qty = int(signal["qty"])
    order_type = signal.get("order_type", "market")

    if order_type == "limit" and not (signal.get("limit_price") and float(signal["limit_price"]) > 0):
        return {"status": "rejected", "reason": "limit orders require a positive limit_price"}

    # Lock before reading either side of the check; the lock is released when
    # _persist_submission_intent commits (or on the rollback below).
    _lock_symbol_sells(session, symbol)
    held = next((p["qty"] for p in broker.get_positions() if p["symbol"] == symbol), 0)
    available = held - _outstanding_sell_qty(session, symbol, broker.paper)
    if qty > available:
        session.rollback()
        if held <= 0:
            reason = f"You don't own any shares of {symbol}."
        elif available < held:
            reason = (f"Only {max(available, 0):g} of your {held:g} share(s) of {symbol} are "
                      f"free — the rest are covered by open sell orders (requested {qty}).")
        else:
            reason = f"You only hold {held:g} share(s) of {symbol} (requested {qty})."
        return {"status": "rejected", "reason": reason}

    exits = live_exits(session, broker, symbol)
    if qty <= available - sum(e["qty"] for e in exits):
        exits = []  # enough unprotected shares; leave the stops alone
    if exits:
        if order_type == "limit":
            session.rollback()
            return {"status": "rejected",
                    "reason": f"Your {symbol} shares are covered by a stop-loss/take-profit order. "
                              f"Sell at market, or cancel that order at the broker first."}
        try:
            release_exits(session, broker, symbol, exits)
        except ExitsNotReleased as exc:
            session.rollback()
            return {"status": "rejected", "reason": str(exc)}
        # A leg may have filled while it was being canceled.
        try:
            still_held = next((p["qty"] for p in broker.get_positions() if p["symbol"] == symbol), 0)
        except Exception:
            rearm_exits(session, broker, symbol, exits, available)
            raise
        available -= held
        held = still_held
        available += held
        if qty > available:
            rearm_exits(session, broker, symbol, exits, available)
            session.rollback()
            return {"status": "rejected",
                    "reason": f"A protective order on {symbol} filled first; {held:g} share(s) left."}

    intent = {"symbol": symbol, "side": "sell", "order_type": order_type,
              "strategy": signal.get("strategy"),
              "source": signal.get("source", "manual"),
              "limit_price": signal.get("limit_price"), "take_profit": None, "stop_loss": None}
    row = _persist_submission_intent(session, intent, qty, broker.paper, idempotency_key)
    if row is None:
        rearm_exits(session, broker, symbol, exits, available)
        return _replay_after_key_race(session, idempotency_key)

    def _submit() -> dict:
        if order_type == "limit":
            return broker.submit_limit(symbol, qty, "sell", float(signal["limit_price"]),
                                       client_order_id=row.client_order_id)
        return broker.submit_market(symbol, qty, "sell", client_order_id=row.client_order_id)

    try:
        summary = _submit_durably(session, row, symbol, idempotency_key, _submit)
    except Exception as exc:
        # Ambiguous failures may have sold the shares, so only a definite
        # rejection puts protection back; the unprotected-position check
        # covers the rest.
        if _is_definite_rejection(exc):
            rearm_exits(session, broker, symbol, exits, available)
        raise
    rearm_exits(session, broker, symbol, exits, available - qty)
    _schedule_immediate_sync(summary["broker_order_id"])
    return {"status": "submitted", "order": {**summary, "id": row.id},
            "idempotency_key": idempotency_key}
